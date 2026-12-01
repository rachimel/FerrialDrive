"""에너지 오브·금속 파편·충격파 인덱스의 배열 구현이 기존 Python 구현과 같은 결과를 내는지 확인한다."""

from math import cos, sin, tau
from random import Random
from struct import Struct
import unittest

from ferrial_drive.combat.hit_shockwaves import (
    ENERGY_PARTICLE_DELAY_SECONDS, ENERGY_PARTICLE_LIFETIME_SECONDS, ENERGY_PARTICLE_RADIUS_SCALE,
    MAX_ENERGY_PARTICLES, SWORD_ENERGY_PARTICLES, EnergyParticle, HitShockwaves)
from ferrial_drive.rendering.pico_energy_particles import ORB_BATCH_SIZE, pack_orb_rows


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
        plans = [(.001, (index, -index), "#50B8F2", dict(sword=True, collect=index % 2 == 0))
                 for index in range(100)]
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
