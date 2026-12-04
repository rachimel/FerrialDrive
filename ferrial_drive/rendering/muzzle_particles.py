"""발사 파티클(총구 불똥, 잔류 에너지 입자, 바닥 먼지·충격파)의 상태와 SDL 표시."""

import ctypes as ct
from math import atan2, radians

import numpy as np

from .index_buffers import quad_index_array

PARTICLE = np.dtype([("position", "f4", 2), ("velocity", "f4", 2), ("age", "f4"), ("life", "f4"),
                     ("size", "f4"), ("opacity", "f4"), ("phase", "f4"), ("color", "f4", 3)])
CAPACITY = {"sparks": 240, "motes": 96, "dust": 64, "rings": 8}
# 속도 감쇠(1/s)와 화면 아래 방향 가속(투영 픽셀/s^2)
MOTION = {"sparks": (5.5, 420.), "motes": (2.2, -45.), "dust": (5.5, -12.), "rings": (0., 0.)}
SPARK_STREAK_SECONDS = .045
DUST_RGB = (150., 146., 140.)
RING_SECONDS = .24

VERTEX = np.dtype([("position", "f4", 2), ("color", "u1", 4), ("uv", "f4", 2)])
UNIT_CORNERS = np.array(((-1, -1), (1, -1), (1, 1), (-1, 1)), np.float32)
UNIT_UVS = (UNIT_CORNERS + 1) / 2


class MuzzleParticles:
    """난수·수명·이동만 소유한다. 좌표는 투영 월드 픽셀, 시간은 초다."""

    def __init__(self, seed=523):
        self.seed = seed
        self.reset()

    def reset(self):
        self.random = np.random.default_rng(self.seed)
        self.pools = {name: np.zeros(0, PARTICLE) for name in CAPACITY}
        self.y_scale = 1.

    @property
    def count(self):
        return sum(len(pool) for pool in self.pools.values())

    def _rounded(self, value):
        """소수 개수는 확률로 한 개를 더한다."""
        return int(value + self.random.random())

    def _append(self, name, rows):
        self.pools[name] = np.concatenate((self.pools[name], rows))[-CAPACITY[name]:]

    def _rows(self, count, life, color=(0., 0., 0.)):
        rows = np.zeros(count, PARTICLE)
        rows["life"] = life * self.random.uniform(.65, 1.2, count)
        rows["phase"] = self.random.uniform(0, 6.283, count)
        rows["opacity"] = 1
        rows["color"] = color
        return rows

    def emit_air(self, style, origin, direction, density=1):
        """origin은 화면의 총구다. 불똥과 잔류 입자를 낸다. density는 사용자 설정의 먼지 비율이다."""
        if density <= 0:
            return
        random = self.random
        forward = np.array((direction.x, direction.y), np.float32)
        side = np.array((-direction.y, direction.x), np.float32)
        muzzle = np.array((origin.x, origin.y), np.float32)

        count = self._rounded(style["spark_count"] * density)
        sparks = self._rows(count, style["spark_lifetime_seconds"])
        angle = atan2(direction.y, direction.x) + radians(style["spark_spread_degrees"]) * random.uniform(-1, 1, count)
        speed = style["spark_speed_pixels"] * random.uniform(.35, 1.15, count)
        sparks["velocity"] = np.stack((np.cos(angle), np.sin(angle)), 1) * speed[:, None]
        sparks["position"] = muzzle + forward * random.uniform(4, 22, count)[:, None]
        sparks["size"] = style["spark_width_pixels"] * random.uniform(.7, 1.3, count)
        self._append("sparks", sparks)

        count = self._rounded(style["mote_count"] * density)
        motes = self._rows(count, style["mote_lifetime_seconds"])
        motes["position"] = (muzzle + forward * random.uniform(0, 70, count)[:, None]
                             + side * random.uniform(-22, 22, count)[:, None])
        motes["velocity"] = (forward * random.uniform(15, 85, count)[:, None]
                             + np.stack((random.uniform(-30, 30, count), random.uniform(-62, -12, count)), 1))
        motes["size"] = random.uniform(3.2, 6.4, count)
        self._append("motes", motes)

    def emit_ground(self, style, ground, direction, *, y_scale=1., density=1, dust_rgb=None):
        """ground는 총구 앞쪽의 바닥 지점이다. 먼지와 충격파를 낸다."""
        if density <= 0:
            return
        random = self.random
        forward = np.array((direction.x, direction.y), np.float32)
        self.y_scale = y_scale
        floor = np.array((ground.x, ground.y), np.float32)
        base = np.asarray(DUST_RGB if dust_rgb is None else dust_rgb, np.float32) * .45 + np.array((236, 234, 230)) * .42
        count = self._rounded(style["dust_count"] * density)
        dust = self._rows(count, style["dust_lifetime_seconds"], base)
        around = random.uniform(0, 6.283, count)
        speed = style["dust_speed_pixels"] * random.uniform(.45, 1.1, count)
        radial = np.stack((np.cos(around), np.sin(around) * y_scale), 1)
        flat = forward * (1, y_scale)
        dust["velocity"] = radial * speed[:, None] + flat * (speed * .9)[:, None]
        dust["position"] = floor + radial * (style["dust_radius_pixels"] * random.uniform(.6, 2.4, count))[:, None]
        dust["size"] = style["dust_radius_pixels"] * random.uniform(.75, 1.25, count)
        dust["opacity"] = style["dust_opacity"]
        self._append("dust", dust)
        if style["ring_radius_pixels"] > 0:
            ring = self._rows(1, RING_SECONDS)
            ring["life"] = RING_SECONDS
            ring["position"] = floor
            ring["size"] = style["ring_radius_pixels"]
            ring["opacity"] = min(1., density)
            self._append("rings", ring)

    def update(self, delta_seconds):
        for name, pool in self.pools.items():
            if not len(pool):
                continue
            drag, gravity = MOTION[name]
            pool["age"] += delta_seconds
            pool["position"] += pool["velocity"] * delta_seconds
            pool["velocity"] *= np.exp(-drag * delta_seconds)
            pool["velocity"][:, 1] += gravity * delta_seconds
            self.pools[name] = pool[pool["age"] < pool["life"]]


def _quads(centers, along, side):
    """중심과 두 반축(n,2)에서 사각형 꼭짓점(n,4,2)을 만든다."""
    return (centers[:, None] + along[:, None] * UNIT_CORNERS[None, :, :1]
            + side[:, None] * UNIT_CORNERS[None, :, 1:])


def _upright(centers, wide, tall):
    zero = np.zeros_like(wide)
    return _quads(centers, np.stack((wide, zero), 1), np.stack((zero, tall), 1))


class MuzzleParticleRenderer:
    """풀마다 사각형을 한 번에 제출한다. 텍스처는 화염 표시가 소유하고 넘긴다."""

    def __init__(self, renderer):
        self.renderer = renderer
        capacity = max(CAPACITY.values())
        if VERTEX.itemsize != ct.sizeof(renderer.pico.SDL_Vertex):
            raise RuntimeError("SDL_Vertex 배치가 다르다.")
        self.vertices = np.zeros((capacity, 4), VERTEX)
        self.vertices["uv"] = UNIT_UVS
        self.indices = quad_index_array(capacity)
        # 길이를 가진 ctypes 배열로 같은 메모리를 넘긴다.
        self.array = (renderer.pico.SDL_Vertex * (capacity * 4)).from_buffer(self.vertices.view(np.uint8))

    def _submit(self, camera, texture, corners, colors, alpha):
        count = len(corners)
        origin = np.asarray(camera.world_to_screen((0., 0.)), np.float32)
        rows = self.vertices[:count]
        rows["position"] = origin + corners * camera.zoom
        rows["color"][..., :3] = np.clip(colors, 0, 255)[:, None]
        rows["color"][..., 3] = np.clip(alpha * 255 + .5, 0, 255)[:, None]
        p = self.renderer.pico
        if p.SDL_RenderGeometry(p.renderer, texture, self.array, count * 4, self.indices, count * 6) != 0:
            raise RuntimeError("발사 파티클 표시 실패")

    def draw_ground(self, camera, particles, rgb, dust_texture, ring_texture):
        """기체·적보다 먼저 바닥에 놓는 먼지와 충격파다."""
        dust, rings = particles.pools["dust"], particles.pools["rings"]
        if len(dust):
            t = dust["age"] / dust["life"]
            wide = dust["size"] * (1 + 2.1 * t)
            alpha = dust["opacity"] * np.minimum(1, dust["age"] / .05 + .3) * (1 - t) ** 1.5
            self._submit(camera, dust_texture, _upright(dust["position"], wide, wide * .66), dust["color"], alpha)
        if len(rings):
            t = rings["age"] / rings["life"]
            wide = rings["size"] * (.15 + .85 * (1 - (1 - t) ** 3))
            colors = np.tile((np.asarray(rgb, np.float32) + 255) / 2, (len(rings), 1))
            self._submit(camera, ring_texture, _upright(rings["position"], wide, wide * particles.y_scale),
                         colors, rings["opacity"] * .34 * (1 - t) ** 1.7)

    def draw_air(self, camera, particles, rgb, spark_texture, mote_texture):
        """총구 화염 위에 가산 합성하는 불똥과 잔류 입자다."""
        energy = np.asarray(rgb, np.float32)
        sparks, motes = particles.pools["sparks"], particles.pools["motes"]
        if len(sparks):
            t = sparks["age"] / sparks["life"]
            velocity = sparks["velocity"]
            speed = np.maximum(np.hypot(velocity[:, 0], velocity[:, 1]), 1e-3)
            unit = velocity / speed[:, None]
            # 꼬리는 지나온 거리를 넘지 않아야 총구 뒤로 뻗지 않는다.
            half = np.minimum(np.clip(speed * SPARK_STREAK_SECONDS, 4, 52), speed * sparks["age"] + 4) / 2
            normal = np.stack((-unit[:, 1], unit[:, 0]), 1)
            corners = _quads(sparks["position"] - unit * half[:, None], unit * half[:, None],
                             normal * (sparks["size"] * (1 - .4 * t))[:, None])
            hot = np.clip(1 - t * 1.6, 0, 1)[:, None]
            self._submit(camera, spark_texture, corners, energy + (255 - energy) * hot, (1 - t) ** .7)
        if len(motes):
            t = motes["age"] / motes["life"]
            radius = motes["size"] * (1 - .45 * t)
            flicker = .75 + .25 * np.sin(motes["age"] * 34 + motes["phase"])
            colors = np.tile(energy + (255 - energy) * .35, (len(motes), 1))
            self._submit(camera, mote_texture, _upright(motes["position"], radius, radius), colors,
                         np.minimum(1, t * 7) * (1 - t) ** 1.2 * flicker)
