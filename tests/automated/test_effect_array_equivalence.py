"""에너지 오브·금속 파편·충격파 인덱스의 배열 구현이 기존 Python 구현과 같은 결과를 내는지 확인한다."""

from math import atan2, cos, pi, sin, tau
from random import Random
from struct import Struct
import unittest

import numpy as np

from ferrial_drive.combat.hit_shockwaves import (
    ENERGY_PARTICLE_DELAY_SECONDS, ENERGY_PARTICLE_LIFETIME_SECONDS, ENERGY_PARTICLE_RADIUS_SCALE,
    MAX_ENERGY_PARTICLES, SWORD_ENERGY_PARTICLES, EnergyParticle, HitShockwaves)
from ferrial_drive.combat.metal_debris import (
    DEBRIS_CORNERS, DEBRIS_START_HEIGHT_PIXELS, DebrisPiece, MetalDebris)
from ferrial_drive.rendering.index_buffers import quad_index_array, quad_index_values
from ferrial_drive.rendering.pico_energy_particles import ORB_BATCH_SIZE, pack_orb_rows
from ferrial_drive.rendering.pico_hit_shockwaves import SOFT_MESH, wave_index_buffer
from ferrial_drive.rendering.pico_metal_debris import (
    PIECE_INDICES, PIECE_VERTICES, ROW_VALUES, VERTEX_DTYPE, _fill_debris, build_index_buffer, live_rows)


# --- 기존 구현(참조) ---------------------------------------------------------------------

def reference_emit(particles, rng, now, origin, color, *, sword, collect=False, reach_pixels=None,
                   radius_multiplier=1):
    """리스트 기반 emit_energy_particles. 흡수 오브를 돌려주고 나머지는 particles에 붙인다."""
    count = SWORD_ENERGY_PARTICLES if sword else 24
    reach = (180 if sword else 124.5) if reach_pixels is None else reach_pixels
    rgb = tuple(int(color[i:i+2], 16) / 255 for i in (1, 3, 5))
    phase = rng.random() * tau
    chosen = set(rng.sample(range(count), 4 if sword else 2)) if collect else set()
    carriers = []
    start = len(particles)
    for i in range(count):
        angle = phase + (i + rng.uniform(-.32, .32)) * tau / count
        distance = reach * rng.uniform(.12, 1.) ** .68
        radius = (2.4 + 6.8 * rng.random() ** 2) * (1 if sword else .85) * radius_multiplier
        carried = i in chosen
        birth = now
        if not carried:
            birth += ENERGY_PARTICLE_DELAY_SECONDS
            radius *= ENERGY_PARTICLE_RADIUS_SCALE
        (carriers if carried else particles).append(EnergyParticle(
            origin, (cos(angle)*distance, sin(angle)*distance), radius, birth,
            rng.uniform(*ENERGY_PARTICLE_LIFETIME_SECONDS), color, rgb))
    if sword:
        particles[start:] = particles[start::2]
    if len(particles) > MAX_ENERGY_PARTICLES:
        del particles[:-MAX_ENERGY_PARTICLES]
    return tuple(carriers)


def reference_orb_batches(particles, now, origin, zoom, width, height, batch_size=ORB_BATCH_SIZE):
    """기존 _pack_batches. struct 12f 행을 배치마다 바이트로 내준다."""
    row = Struct("=12f")
    buffer = bytearray(row.size * batch_size)
    count = 0
    dx, dy = origin
    right, bottom = width + 1, height + 1
    for orb in particles:
        t = (now - orb.birth) / orb.lifetime
        if t < 0:
            continue
        x, y = dx + orb.origin[0] * zoom, dy + orb.origin[1] * zoom
        travel_x, travel_y = orb.travel[0] * zoom, orb.travel[1] * zoom
        radius = orb.radius * zoom
        spread = 1 - (1 - t) ** 2
        cx, cy = x + travel_x * spread, y + travel_y * spread
        extent = radius * (1 - .25 * t)
        if cx + extent < -1 or cx - extent > right or cy + extent < -1 or cy - extent > bottom:
            continue
        row.pack_into(buffer, count * row.size, x, y, radius, t, travel_x, travel_y, 0, 0, *orb.rgb, 1)
        count += 1
        if count == batch_size:
            yield bytes(buffer[:count * row.size])
            count = 0
    if count:
        yield bytes(buffer[:count * row.size])


def new_orb_batches(store, now, origin, zoom, width, height):
    packed = pack_orb_rows(store.rows, now, origin, zoom, width, height)
    for start in range(0, len(packed), ORB_BATCH_SIZE):
        yield packed[start:start + ORB_BATCH_SIZE].tobytes()


def reference_spawn(pieces, rng, settings, origin, direction, source, now_seconds, overdrive=False, hits=None):
    """리스트 기반 MetalDebris.spawn. settings는 (sword_count, plate_count, gun_range, lifetime_range, max, stride).

    hits는 Overdrive 총 명중 수를 담는 1칸 리스트다.
    """
    sword_count, plate_count, gun_range, lifetime_range, max_count, stride = settings
    if overdrive and source == "gun":
        hits[0] += 1
        if hits[0] % stride:
            return
    sword = source == "sword"
    count = sword_count if sword else rng.randint(*gun_range)
    base = atan2(direction[1], direction[0]) + (0 if sword else pi)
    for index in range(count):
        plate = sword and index < plate_count
        spread = rng.uniform(-1., 1.) if not sword or index % 2 else rng.uniform(-pi, pi)
        angle = base + spread
        speed = rng.uniform(430, 1050) if sword else rng.uniform(220, 520)
        if plate:
            speed *= .62
            size = rng.uniform(17, 24)
        else:
            size = rng.uniform(7, 15) if sword else rng.uniform(5, 10)
        corners = []
        for corner in range(DEBRIS_CORNERS):
            corner_angle = tau * corner / DEBRIS_CORNERS + rng.uniform(-.3, .3)
            radius = size * (rng.uniform(.9, 1.3) if corner % 3 == 0 else rng.uniform(.38, .9))
            corners.append((cos(corner_angle) * radius, sin(corner_angle) * radius * rng.uniform(.42, .7)))
        pieces.append(DebrisPiece(
            ground=(origin[0], origin[1] + DEBRIS_START_HEIGHT_PIXELS),
            velocity=(cos(angle) * speed, sin(angle) * speed * .55),
            height_pixels=DEBRIS_START_HEIGHT_PIXELS,
            rise_pixels_per_second=rng.uniform(150, 560),
            spin_radians_per_second=rng.uniform(-24, 24), phase_radians=rng.uniform(0, tau),
            corners=tuple(corners), tone=rng.uniform(.8, 1.15), birth=now_seconds,
            lifetime=rng.uniform(*lifetime_range)))
    if len(pieces) > max_count:
        del pieces[:-max_count]


def reference_draw_rows(pieces, now_seconds):
    """기존 PicoMetalDebris.draw의 살아 있는 파편 선별과 행 작성."""
    alive = [piece for piece in pieces if 0 <= now_seconds - piece.birth < piece.lifetime]
    rows = np.empty((max(len(alive), 1), ROW_VALUES))
    for index, piece in enumerate(alive):
        rows[index] = (*piece.ground, *piece.velocity, piece.height_pixels, piece.rise_pixels_per_second,
                       piece.spin_radians_per_second, piece.phase_radians, piece.tone,
                       now_seconds - piece.birth, piece.lifetime,
                       *(value for corner in piece.corners for value in corner))
    return rows, len(alive)


def reference_indices(capacity):
    return [piece * PIECE_VERTICES + index for piece in range(capacity) for index in PIECE_INDICES]


class MetalDebrisEquivalenceTests(unittest.TestCase):
    @staticmethod
    def settings_of(debris):
        return (debris.sword_count, debris.sword_plate_count, tuple(debris.gun_count_range),
                tuple(debris.lifetime_range_seconds), debris.max_count, debris.gun_overdrive_stride)

    def run_sequence(self, seed, steps):
        """같은 시드로 새 MetalDebris와 참조 리스트를 같은 호출 순서로 돌린다. step 끝에 overdrive를 붙일 수 있다."""
        debris = MetalDebris(seed=seed)
        settings = self.settings_of(debris)
        reference, rng, now, hits = [], Random(seed), 0., [0]
        for advance, source, origin, direction, *rest in steps:
            overdrive = bool(rest and rest[0])
            if advance:
                now += advance
                debris.prune(now)
                reference[:] = [p for p in reference if now - p.birth < p.lifetime]
            debris.spawn(origin, direction, source, now, overdrive=overdrive)
            reference_spawn(reference, rng, settings, origin, direction, source, now, overdrive, hits)
        return debris, reference, rng, now

    def test_overdrive_gun_stride_matches(self):
        steps = [(.01, "gun", (index, 0), (1, 0), True) for index in range(10)]
        steps += [(.01, "sword", (0, 0), (0, 1), True), (.01, "gun", (1, 1), (1, 0), False)]
        debris, reference, rng, _ = self.run_sequence(11, steps)
        self.assertGreater(len(reference), 0)
        self.assertEqual(list(debris.pieces), reference)
        self.assertEqual(debris.random.getstate(), rng.getstate())
        self.assertEqual(debris.gun_overdrive_hits, 10)

    def test_spawned_pieces_and_random_stream_match(self):
        steps = [(0, "sword", (10, 20), (1, 0)), (.05, "gun", (3.5, -8), (0, -1)),
                 (.1, "sword", (0, 0), (-1, 1)), (.2, "gun", (9, 9), (1, 1)), (.3, "sword", (5, 5), (0, 1))]
        debris, reference, rng, _ = self.run_sequence(7, steps)
        self.assertEqual(list(debris.pieces), reference)
        self.assertEqual(debris.random.getstate(), rng.getstate())

    def test_limit_drops_oldest_and_prune_keeps_order(self):
        steps = [(.01, "sword", (index, index * 2), (1, 0)) for index in range(30)]
        debris, reference, _, now = self.run_sequence(3, steps)
        self.assertEqual(len(reference), 160)
        self.assertEqual(list(debris.pieces), reference)
        for advance in (.3, .2, .3):
            now += advance
            debris.prune(now)
            reference[:] = [p for p in reference if now - p.birth < p.lifetime]
            self.assertEqual(list(debris.pieces), reference)

    def test_draw_rows_and_vertex_bytes_match(self):
        steps = [(.02, "sword" if index % 3 else "gun", (index * 11, 50), (1, -.5)) for index in range(12)]
        debris, reference, _, now = self.run_sequence(5, steps)
        out = np.empty((160, ROW_VALUES))
        for probe in (now - .5, now, now + .1, now + .3, now + .6, now + 2, now - 10):
            expected_rows, expected_count = reference_draw_rows(reference, probe)
            count = live_rows(debris.pieces.rows, probe, out)
            self.assertEqual(count, expected_count)
            self.assertEqual(out[:count].tobytes(), expected_rows[:count].tobytes())
            if not count:
                continue
            for zoom, screen in ((1., (0., 0.)), (1.5, (37.25, -12.5))):
                old = np.zeros(count * PIECE_VERTICES, dtype=VERTEX_DTYPE)
                new = np.zeros(count * PIECE_VERTICES, dtype=VERTEX_DTYPE)
                _fill_debris(old, expected_rows[:count], 0., 0., screen[0], screen[1], zoom)
                _fill_debris(new, out[:count], 0., 0., screen[0], screen[1], zoom)
                self.assertEqual(new.tobytes(), old.tobytes())

    def test_index_buffer_matches_the_python_generator(self):
        for capacity in (1, 2, 32, 160, 321):
            self.assertEqual(build_index_buffer(capacity).tolist(), reference_indices(capacity))
        self.assertEqual(build_index_buffer(160).dtype, np.int32)


class WaveIndexEquivalenceTests(unittest.TestCase):
    def test_quad_indices_match_the_python_generators(self):
        for capacity in (1, 3, 16, 33, 64):
            # 총탄 충격파: 사각형 capacity개, 오브 SDL 경로: 사각형 2*capacity개
            old_gun = [index * 4 + corner for index in range(capacity) for corner in (0, 1, 2, 0, 2, 3)]
            old_orb = [4*q+i for q in range(2*capacity) for i in (0, 1, 2, 0, 2, 3)]
            self.assertEqual(quad_index_values(capacity).tolist(), old_gun)
            self.assertEqual(list(quad_index_array(2 * capacity)), old_orb)

    def test_soft_wave_indices_match_the_python_generator(self):
        mesh_length, rails = len(SOFT_MESH), 3
        segments = mesh_length // rails - 1
        for capacity in (1, 2, 64, 128):
            old = [wave * mesh_length + (segment + along) * rails + edge + radial
                   for wave in range(capacity) for segment in range(segments) for edge in range(rails - 1)
                   for along, radial in ((0, 0), (0, 1), (1, 1), (0, 0), (1, 1), (1, 0))]
            new = wave_index_buffer(capacity, mesh_length, rails)
            self.assertEqual(new.tolist(), old)
            self.assertEqual(new.dtype, np.int32)


class EnergyOrbEquivalenceTests(unittest.TestCase):
    def emit_both(self, seed, plans):
        """같은 시드·같은 호출 순서로 두 구현을 돌려 (참조 리스트, 새 구현, 참조 흡수 오브, 새 흡수 오브)를 낸다."""
        fx = HitShockwaves()
        fx.particle_random.seed(seed)
        reference, rng, carriers_old, carriers_new = [], Random(seed), [], []
        for advance, origin, color, kwargs in plans:
            if advance:
                fx.update(advance)
                reference[:] = [p for p in reference if fx.time_seconds - p.birth < p.lifetime]
            carriers_new.append(fx.emit_energy_particles(origin, color, **kwargs))
            carriers_old.append(reference_emit(reference, rng, fx.time_seconds, origin, color, **kwargs))
        return reference, fx, carriers_old, carriers_new, rng

    def test_same_seed_gives_same_orbs_carriers_and_random_stream(self):
        plans = [(0, (10, 20), "#50B8F2", dict(sword=True, collect=True)),
                 (.05, (30.5, -4), "#FF8040", dict(sword=False, collect=True, reach_pixels=90, radius_multiplier=1.3)),
                 (.06, (0, 0), "#50B8F2", dict(sword=True)),
                 (.2, (5, 5), "#FFFFFF", dict(sword=False)),
                 (.3, (8, 9), "#50B8F2", dict(sword=True, collect=True))]
        reference, fx, carriers_old, carriers_new, rng = self.emit_both(17, plans)
        self.assertEqual(list(fx.particles), reference)
        self.assertEqual(carriers_new, carriers_old)
        # 난수 소비량·순서가 같으면 이후 상태도 같다.
        self.assertEqual(fx.particle_random.getstate(), rng.getstate())

    def test_over_capacity_drops_the_oldest_and_keeps_order(self):
        # 검은 흩어지는 오브를 절반만 남기므로 상한을 넘기도록 방출 횟수를 충분히 둔다.
        plans = [(.0005, (index, -index), "#50B8F2", dict(sword=True, collect=index % 2 == 0))
                 for index in range(220)]
        reference, fx, carriers_old, carriers_new, _ = self.emit_both(3, plans)
        self.assertEqual(len(reference), MAX_ENERGY_PARTICLES)
        self.assertEqual(len(fx.particles), MAX_ENERGY_PARTICLES)
        self.assertEqual(list(fx.particles), reference)
        self.assertEqual(carriers_new, carriers_old)

    def test_lifetime_filter_matches_for_every_step(self):
        fx = HitShockwaves()
        fx.particle_random.seed(11)
        reference, rng = [], Random(11)
        for step in range(30):
            if step % 3 == 0:
                fx.emit_energy_particles((step, 1), "#50B8F2", sword=step % 2 == 0)
                reference_emit(reference, rng, fx.time_seconds, (step, 1), "#50B8F2", sword=step % 2 == 0)
            fx.update(.04)
            reference[:] = [p for p in reference if fx.time_seconds - p.birth < p.lifetime]
            self.assertEqual(list(fx.particles), reference, step)
        fx.update(1)
        self.assertEqual(len(fx.particles), 0)

    def test_list_compatible_append_extend_clear(self):
        fx = HitShockwaves()
        orb = EnergyParticle((1.5, 2.5), (3., 4.), 5., .25, .5, "#112233", (.1, .2, .3))
        fx.particles.append(orb)
        fx.particles.extend([orb] * 5000)
        self.assertEqual(len(fx.particles), 5001)
        self.assertEqual(fx.particles[0], orb)
        self.assertTrue(fx.particles)
        fx.particles.clear()
        self.assertFalse(fx.particles)

    def test_packed_bytes_match_the_struct_packing(self):
        for case in range(40):
            local = Random(case)
            reference = []
            for _ in range([3, 20, 100, 1500][case % 4]):
                reference.append(EnergyParticle(
                    (local.uniform(-300, 1100), local.uniform(-300, 900)),
                    (local.uniform(-200, 200), local.uniform(-200, 200)),
                    local.uniform(1, 12), local.uniform(-.1, .3), local.uniform(.2, .5),
                    "#50B8F2", (local.random(), local.random(), local.random())))
            fx = HitShockwaves()
            fx.particles.extend(reference)
            now = local.uniform(0, .5)
            origin = (local.uniform(-50, 50), local.uniform(-50, 50))
            zoom = local.choice((1, .75, 1.37, 2.5))
            width, height = local.choice(((800, 600), (1280, 720), (64, 64)))
            expected = list(reference_orb_batches(reference, now, origin, zoom, width, height))
            actual = list(new_orb_batches(fx.particles, now, origin, zoom, width, height))
            self.assertEqual(actual, expected, case)

    def test_packed_bytes_with_more_than_one_batch_and_empty_result(self):
        reference = [EnergyParticle((300, 120), (7, -3), 4, 0, .5, "#FFFFFF", (1, .5, .25))] * 2500
        fx = HitShockwaves()
        fx.particles.extend(reference)
        expected = list(reference_orb_batches(reference, .2, (0, 0), 1, 800, 240))
        actual = list(new_orb_batches(fx.particles, .2, (0, 0), 1, 800, 240))
        self.assertEqual([len(batch) // 48 for batch in actual], [1024, 1024, 452])
        self.assertEqual(actual, expected)
        self.assertEqual(list(new_orb_batches(fx.particles, -1, (0, 0), 1, 800, 240)), [])
        self.assertEqual(list(reference_orb_batches(reference, -1, (0, 0), 1, 800, 240)), [])

    def test_packed_bytes_from_emitted_orbs_while_they_age(self):
        fx = HitShockwaves()
        fx.particle_random.seed(21)
        reference, rng = [], Random(21)
        for step in range(12):
            fx.emit_energy_particles((400, 300), "#50B8F2", sword=True)
            reference_emit(reference, rng, fx.time_seconds, (400, 300), "#50B8F2", sword=True)
            fx.update(.03)
            reference[:] = [p for p in reference if fx.time_seconds - p.birth < p.lifetime]
            self.assertEqual(list(new_orb_batches(fx.particles, fx.time_seconds, (0, 0), 1, 800, 600)),
                             list(reference_orb_batches(reference, fx.time_seconds, (0, 0), 1, 800, 600)), step)


if __name__ == "__main__":
    unittest.main()
