"""총구 화염·섬광·연기·바닥 조명·발사 파티클의 상태와 SDL 표시. 발사 판정과 총구 좌표 계산은 소유하지 않는다."""

from ctypes import c_int
from dataclasses import dataclass
from math import isfinite
from random import Random

import numpy as np

from ferrial_drive.combat.geometry import Vec2
from .muzzle_particles import MuzzleParticleRenderer, MuzzleParticles

VARIANTS = 4
TILE_WIDTH, TILE_HEIGHT = 128, 96
MUZZLE_U = .07  # 화염 타일에서 총구가 놓이는 가로 위치(폭 비율)
SOFT_SIZE = 64
MAX_SMOKE = 64
# 화염 수명을 셋으로 나눈 단계: (길이, 폭, 외곽 알파, 심지 알파, 주변광 알파) 배율
PHASES = ((1.12, 1.0, 1.0, 1.0, 1.0), (.98, .72, .82, .7, .65), (1.06, .42, .42, 0.0, .32))
SMOKE_RGB = (204, 208, 216)

DEFAULTS = {
    "smg": {"length_pixels": 98, "width_pixels": 66, "lifetime_seconds": .05, "size_scale_range": (.85, 1.18),
            "glow_radius_pixels": 116, "glow_opacity": .55, "bloom_opacity": .7,
            "ground_light_radius_pixels": 210, "ground_light_reach_pixels": 55, "ground_light_strength": .85,
            "body_light_radius_m": 3.2, "body_light_strength": 4.5,
            "spark_count": 5, "spark_speed_pixels": 980, "spark_spread_degrees": 24, "spark_lifetime_seconds": 0.24,
            "spark_width_pixels": 1.8, "mote_count": 0.8, "mote_lifetime_seconds": 0.65, "dust_count": 2,
            "dust_radius_pixels": 21, "dust_speed_pixels": 80, "dust_opacity": 0.6, "dust_lifetime_seconds": 0.38,
            "dust_reach_pixels": 90, "ring_radius_pixels": 0,
            "smoke_count": 1, "smoke_every": 2, "smoke_radius_pixels": 9, "smoke_opacity": .32,
            "smoke_lifetime_seconds": .3, "smoke_speed_pixels": 90},
    "shotgun": {"length_pixels": 132, "width_pixels": 118, "lifetime_seconds": .065, "size_scale_range": (.92, 1.12),
                "glow_radius_pixels": 195, "glow_opacity": .62, "bloom_opacity": .6,
                "ground_light_radius_pixels": 330, "ground_light_reach_pixels": 85, "ground_light_strength": 1.0,
                "body_light_radius_m": 4.5, "body_light_strength": 7.0,
                "spark_count": 26, "spark_speed_pixels": 1250, "spark_spread_degrees": 38, "spark_lifetime_seconds": 0.34,
                "spark_width_pixels": 2.3, "mote_count": 8, "mote_lifetime_seconds": 0.85, "dust_count": 15,
                "dust_radius_pixels": 30, "dust_speed_pixels": 290, "dust_opacity": 0.58, "dust_lifetime_seconds": 0.55,
                "dust_reach_pixels": 110, "ring_radius_pixels": 165,
                "smoke_count": 3, "smoke_every": 1, "smoke_radius_pixels": 22, "smoke_opacity": .55,
                "smoke_lifetime_seconds": .5, "smoke_speed_pixels": 150},
}


PARTICLE_KEYS = tuple(key for key in DEFAULTS["smg"] if key.split("_")[0] in ("spark", "mote", "dust", "ring"))


def load_styles(settings):
    unknown = set(settings) - set(DEFAULTS)
    if unknown:
        raise ValueError("알 수 없는 총구 화염 종류다: " + ", ".join(sorted(unknown)))
    styles = {}
    for kind, defaults in DEFAULTS.items():
        row = {**defaults, **settings.get(kind, {})}
        if set(row) != set(defaults):
            raise ValueError(f"총구 화염 {kind}의 설정 항목이 다르다.")
        if any(not isfinite(row[key]) or row[key] < 0 for key in PARTICLE_KEYS):
            raise ValueError(f"총구 화염 {kind}의 파티클 항목은 0 이상의 유한값이어야 한다.")
        sizes = tuple(row["size_scale_range"])
        if any(not isfinite(row[key]) or not 0 <= row[key] <= 1 for key in ("glow_opacity", "bloom_opacity", "ground_light_strength")):
            raise ValueError(f"총구 화염 {kind}의 빛 번짐 불투명도와 바닥 조명 세기는 0~1이어야 한다.")
        if not isfinite(row["body_light_strength"]) or row["body_light_strength"] < 0:
            raise ValueError(f"총구 화염 {kind}의 기체 조명 세기는 0 이상의 유한값이어야 한다.")
        positive = ("length_pixels", "width_pixels", "lifetime_seconds", "glow_radius_pixels",
                    "smoke_radius_pixels", "smoke_lifetime_seconds",
                    "ground_light_radius_pixels", "body_light_radius_m",
                    "spark_lifetime_seconds", "mote_lifetime_seconds", "dust_lifetime_seconds")
        if any(not isfinite(row[key]) or row[key] <= 0 for key in positive):
            raise ValueError(f"총구 화염 {kind}의 길이·폭·반경·시간은 양수 유한값이어야 한다.")
        if len(sizes) != 2 or any(not isfinite(v) or v <= 0 for v in sizes) or sizes[0] > sizes[1]:
            raise ValueError("총구 화염 크기 변주는 양수 최소·최대 배율이어야 한다.")
        styles[kind] = {**row, "size_scale_range": sizes}
    return styles


@dataclass(eq=False)
class MuzzleFlash:
    kind: str
    origin: Vec2          # 발사 순간의 총구(투영 월드 픽셀)
    direction: Vec2
    lifetime_seconds: float
    variant: int
    scale: float
    mirrored: bool
    smoking: bool
    age_seconds: float = 0.0
    anchor: str = None    # 쏜 총신의 이름. 표시 쪽이 위치를 읽는다.
    position: Vec2 = None # 마지막으로 표시한 위치
    spark_density: float = 0.0  # 처음 표시할 때 낼 불똥·입자의 비율

    @property
    def phase(self):
        return min(len(PHASES) - 1, int(self.age_seconds / self.lifetime_seconds * len(PHASES) + 1e-6))


@dataclass(eq=False)
class SmokePuff:
    position: Vec2
    velocity: Vec2
    radius_pixels: float
    opacity: float
    lifetime_seconds: float
    age_seconds: float = 0.0


class MuzzleFlashes:
    def __init__(self, settings=None, seed=311):
        self.styles = load_styles(settings or {})
        self.seed = seed
        self.particles = MuzzleParticles()
        self.reset()

    def reset(self):
        self.random = Random(self.seed)
        self.flashes, self.smoke = [], []
        self.particles.reset()
        self.counts = dict.fromkeys(self.styles, 0)

    def emit(self, kind, origin, direction, *, shooter=None, y_scale=1., density=1, dust_rgb=None, anchor=None):
        """shooter는 사수의 발밑이다. 주면 총구 앞쪽 바닥에 먼지·충격파를 낸다."""
        style = self.styles[kind]
        forward = direction.normalized(Vec2(1, 0))
        if shooter is not None:
            ground = shooter + Vec2(forward.x, forward.y * y_scale) * style["dust_reach_pixels"]
            self.particles.emit_ground(style, ground, forward, y_scale=y_scale, density=density,
                                       dust_rgb=dust_rgb)
        self.counts[kind] += 1
        previous = self.flashes[-1].variant if self.flashes else -1
        # 연달아 같은 모양이 나오지 않게 직전 변주를 뺀다.
        variant = self.random.choice([i for i in range(VARIANTS) if i != previous])
        self.flashes.append(MuzzleFlash(
            kind, origin, direction.normalized(Vec2(1, 0)), style["lifetime_seconds"], variant,
            self.random.uniform(*style["size_scale_range"]), self.random.random() < .5,
            self.counts[kind] % style["smoke_every"] == 0, anchor=anchor, spark_density=density))

    def update(self, delta_seconds):
        self.particles.update(delta_seconds)
        for flash in self.flashes:
            flash.age_seconds += delta_seconds
        self.flashes = [f for f in self.flashes if f.age_seconds < f.lifetime_seconds - 1e-6]
        for puff in self.smoke:
            puff.age_seconds += delta_seconds
            puff.position += puff.velocity * delta_seconds
            puff.velocity *= max(0., 1 - 5 * delta_seconds)
        self.smoke = [p for p in self.smoke if p.age_seconds < p.lifetime_seconds]

    def light_level(self, flash):
        """수명 단계에 따른 조명 배율(0~1)이다. 바닥과 기체 조명이 함께 쓴다."""
        return PHASES[flash.phase][4]

    def strongest(self):
        """기체를 비출 화염 하나를 고른다. 없으면 None이다."""
        return max(self.flashes, default=None,
                   key=lambda f: self.styles[f.kind]["body_light_strength"] * self.light_level(f))

    def release_sparks(self, flash, position):
        """화염이 처음 표시된 총구에서 불똥과 잔류 입자를 한 번 낸다."""
        if flash.spark_density > 0:
            self.particles.emit_air(self.styles[flash.kind], position, flash.direction, flash.spark_density)
            flash.spark_density = 0

    def release_smoke(self, flash, position, density=1):
        """화염이 처음 표시된 총구에서 연기를 한 번 남긴다. density는 사용자 설정의 먼지 비율이다."""
        if not flash.smoking:
            return
        flash.smoking = False
        style = self.styles[flash.kind]
        count = round(style["smoke_count"] * density) if style["smoke_count"] > 1 else int(density > 0)
        side = Vec2(-flash.direction.y, flash.direction.x)
        for index in range(count):
            speed = style["smoke_speed_pixels"] * self.random.uniform(.5, 1.1)
            drift = side * (self.random.uniform(-.45, .45) * speed)
            self.smoke.append(SmokePuff(
                position + flash.direction * (style["smoke_radius_pixels"] * (1 + index * .9)),
                flash.direction * (speed * (1 - index * .22)) + drift + Vec2(0, -18),
                style["smoke_radius_pixels"] * self.random.uniform(.85, 1.2), style["smoke_opacity"],
                style["smoke_lifetime_seconds"] * self.random.uniform(.8, 1.15)))
        del self.smoke[:-MAX_SMOKE]


def _rgba(alpha, brightness=None):
    pixels = np.full((*alpha.shape, 4), 255, np.uint8)
    if brightness is not None:
        pixels[..., :3] = np.clip(brightness * 255, 0, 255).astype(np.uint8)[..., None]
    pixels[..., 3] = np.clip(alpha * 255 + .5, 0, 255).astype(np.uint8)
    return pixels


def _noise(random, shape, cell):
    grid = random.random((shape[0] // cell + 2, shape[1] // cell + 2))
    y, x = np.arange(shape[0]) / cell, np.arange(shape[1]) / cell
    iy, ix = y.astype(int), x.astype(int)
    fy, fx = (y - iy)[:, None], (x - ix)[None, :]
    top = grid[iy][:, ix] * (1 - fx) + grid[iy][:, ix + 1] * fx
    bottom = grid[iy + 1][:, ix] * (1 - fx) + grid[iy + 1][:, ix + 1] * fx
    return top * (1 - fy) + bottom * fy


def flame_atlas(seed=17):
    """윗줄은 에너지색을 입힐 외곽 화염, 아랫줄은 흰 심지다. 열마다 갈래 모양이 다르다."""
    random = np.random.default_rng(seed)
    x = (np.arange(TILE_WIDTH) + .5) / TILE_WIDTH - MUZZLE_U
    y = (np.arange(TILE_HEIGHT) + .5) / TILE_HEIGHT * 2 - 1
    x, y = np.meshgrid(x, y)
    atlas = np.zeros((TILE_HEIGHT * 2, TILE_WIDTH * VARIANTS, 4), np.uint8)
    for column in range(VARIANTS):
        # (길이, 중심선 기울기, 반폭): 곧은 주 화염, 총구 제퇴기 좌우 갈래, 잔가시
        tongues = [(random.uniform(.76, .9), random.uniform(-.05, .05), random.uniform(.24, .34))]
        for sign in (1, -1):
            tongues.append((random.uniform(.3, .46), sign * random.uniform(1.15, 1.75), random.uniform(.13, .2)))
            tongues.append((random.uniform(.5, .72), sign * random.uniform(.34, .62), random.uniform(.07, .12)))
        ragged = _noise(random, x.shape, 5) * .6 + _noise(random, x.shape, 11) * .4
        body = np.zeros_like(x)
        for length, slope, radius in tongues:
            t = x / length
            inside = (t > 0) & (t < 1)
            span = radius * np.sin(np.pi * np.clip(t, 0, 1) ** .62) + 1e-4
            edge = np.clip(1 - ((y - slope * x) / (span * (.7 + .6 * ragged))) ** 2, 0, 1)
            body = np.maximum(body, np.where(inside, edge * np.clip(t * 14, 0, 1) * np.clip(1 - t, 0, 1) ** .3, 0))
        ball = np.exp(-(((x - .06) / .1) ** 2 + (y / .3) ** 2))
        body = np.clip(np.maximum(body ** .85, ball), 0, 1)
        core = np.clip(np.exp(-(((x - .13) / (.2 + .05 * column % 3)) ** 2 + (y / (.13 + .05 * ragged)) ** 2)) * 1.35
                       + body ** 4 * .35, 0, 1)
        # 타일 왼쪽에 닿기 전에 둥글게 사라져야 총구 뒤가 직선으로 잘려 보이지 않는다.
        rear = np.clip((x + MUZZLE_U - 1.5 / TILE_WIDTH - .45 * y ** 2) / .11, 0, 1)
        rear = rear * rear * (3 - 2 * rear)
        body, core = body * rear, core * rear
        # 선형 보간이 이웃 타일을 섞지 않게 가장자리 한 텍셀을 비운다.
        for row, alpha in enumerate((body, core)):
            alpha[[0, -1], :] = alpha[:, [0, -1]] = 0
            atlas[row * TILE_HEIGHT:(row + 1) * TILE_HEIGHT,
                  column * TILE_WIDTH:(column + 1) * TILE_WIDTH] = _rgba(alpha)
    return atlas


def soft_pixels(kind, seed=29):
    """총구 주변광("glow"), 바닥 조명("ground"), 흩어지는 연기("smoke")의 원형 텍스처다."""
    axis = (np.arange(SOFT_SIZE) + .5) / SOFT_SIZE * 2 - 1
    x, y = np.meshgrid(axis, axis)
    radius = np.hypot(x, y)
    if kind == "glow":
        return _rgba(np.clip(1 - radius, 0, 1) ** 2.2)
    if kind == "spark":
        return _rgba(np.clip(1 - radius, 0, 1) ** .8)
    if kind == "ring":
        return _rgba(np.exp(-((radius - .74) / .17) ** 2) * np.clip((1 - radius) * 8, 0, 1))
    if kind == "ground":
        # 바닥색에 곱하는 조명이라 감쇠를 알파가 아닌 RGB에 담는다.
        falloff = np.clip(1 - radius ** 2, 0, 1) ** 2
        return _rgba(np.ones_like(falloff), falloff)
    random = np.random.default_rng(seed)
    cloud = _noise(random, x.shape, 9) * .65 + _noise(random, x.shape, 4) * .35
    alpha = np.clip(1 - radius / (.62 + .38 * cloud), 0, 1) ** .8 * (.45 + .75 * cloud)
    return _rgba(np.clip(alpha, 0, 1), .8 + .2 * cloud)


class MuzzleFlashRenderer:
    """로딩에서 만든 텍스처로 화염·심지·주변광·연기·바닥 조명을 그린다."""

    def __init__(self, renderer):
        self.renderer = renderer
        p = renderer.pico
        self.vertices = (p.SDL_Vertex * 4)()
        self.indices = (c_int * 6)(0, 1, 2, 0, 2, 3)
        self.flame = self.glow = self.smoke = self.ground = self.spark = self.ring = None
        self.particles = MuzzleParticleRenderer(renderer)
        try:
            self.flame = self._texture(flame_atlas(), p.SDL_BLENDMODE_ADD)
            self.glow = self._texture(soft_pixels("glow"), p.SDL_BLENDMODE_ADD)
            self.smoke = self._texture(soft_pixels("smoke"), p.SDL_BLENDMODE_BLEND)
            self.spark = self._texture(soft_pixels("spark"), p.SDL_BLENDMODE_ADD)
            self.ring = self._texture(soft_pixels("ring"), p.SDL_BLENDMODE_ADD)
            # 결과 = 바닥 + 바닥 x 빛. 어두운 틈과 무늬를 남긴 채 밝아진다.
            lit = p.SDL_ComposeCustomBlendMode(
                p.SDL_BLENDFACTOR_DST_COLOR, p.SDL_BLENDFACTOR_ONE, p.SDL_BLENDOPERATION_ADD,
                p.SDL_BLENDFACTOR_ZERO, p.SDL_BLENDFACTOR_ONE, p.SDL_BLENDOPERATION_ADD)
            try:
                self.ground = self._texture(soft_pixels("ground"), lit)
            except RuntimeError:
                self.ground = None  # 커스텀 블렌드가 없는 SDL 렌더러는 바닥 조명만 생략한다.
        except BaseException:
            self.close()
            raise

    def _texture(self, pixels, blend):
        p = self.renderer.pico
        height, width = pixels.shape[:2]
        texture = p.SDL_CreateTexture(p.renderer, p.SDL_PIXELFORMAT_RGBA32, p.SDL_TEXTUREACCESS_STATIC, width, height)
        if not texture:
            raise RuntimeError("총구 화염 텍스처 생성 실패")
        if (p.SDL_UpdateTexture(texture, None, pixels.tobytes(), width * 4)
                or p.SDL_SetTextureBlendMode(texture, blend)
                or p.SDL_SetTextureScaleMode(texture, p.SDL_ScaleModeLinear)):
            p.SDL_DestroyTexture(texture)
            raise RuntimeError("총구 화염 텍스처 준비 실패")
        return texture

    def close(self):
        for name in ("flame", "glow", "smoke", "ground", "spark", "ring"):
            texture = getattr(self, name, None)
            if texture:
                self.renderer.pico.SDL_DestroyTexture(texture)
                setattr(self, name, None)

    def draw_ground(self, camera, flashes, rgb, origin, y_scale):
        """바닥을 그린 직후, 기체·적보다 먼저 부른다. origin은 사수의 발밑(투영 월드 픽셀)이다."""
        if not flashes.flashes and not flashes.particles.count:
            return
        self.renderer.flush_batch()
        for flash in flashes.flashes if self.ground else ():
            style = flashes.styles[flash.kind]
            reach = flash.direction * style["ground_light_reach_pixels"]
            center = origin + Vec2(reach.x, reach.y * y_scale)
            wide = style["ground_light_radius_pixels"] * flash.scale
            corners = tuple(center + Vec2(x * wide, y * wide * y_scale)
                            for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1)))
            strength = style["ground_light_strength"] * flashes.light_level(flash)
            self._quad(camera, self.ground, corners, ((0, 0), (1, 0), (1, 1), (0, 1)),
                       tuple(round(channel * strength) for channel in rgb), 1)
        self.particles.draw_ground(camera, flashes.particles, rgb, self.smoke, self.ring)

    def draw(self, camera, flashes, rgb, anchor=None, density=1):
        """anchor(flash)는 지금 그린 자세의 총구를 돌려준다. 수명 동안 총구를 따라가며,

        읽을 수 없으면 마지막 위치(처음이면 발사 순간의 위치)를 쓴다."""
        if not flashes.flashes and not flashes.smoke and not flashes.particles.count:
            return
        self.renderer.flush_batch()
        placed = []
        for flash in flashes.flashes:
            flash.position = (anchor(flash) if anchor else None) or flash.position or flash.origin
            flashes.release_smoke(flash, flash.position, density)
            flashes.release_sparks(flash, flash.position)
            placed.append((flash, flash.position))
        for puff in flashes.smoke:
            t = puff.age_seconds / puff.lifetime_seconds
            fade = min(1., puff.age_seconds / .05 + .35) * (1 - t) ** 1.4
            self._square(camera, self.smoke, puff.position, puff.radius_pixels * (1 + 1.9 * t),
                         SMOKE_RGB, puff.opacity * fade)
        core_rgb = tuple((channel + 255 * 7) // 8 for channel in rgb)
        hot_rgb = tuple((channel + 255) // 2 for channel in rgb)
        for flash, position in placed:
            style = flashes.styles[flash.kind]
            length, width, outer, core, glow = PHASES[flash.phase]
            self._square(camera, self.glow, position + flash.direction * (style["length_pixels"] * .2),
                         style["glow_radius_pixels"] * flash.scale, rgb, style["glow_opacity"] * glow)
            variant = (flash.variant + flash.phase) % VARIANTS
            long = style["length_pixels"] * flash.scale * length
            wide = style["width_pixels"] * flash.scale * width
            bloom = style["bloom_opacity"] * glow
            self._soft_beam(camera, position + flash.direction * (long * .38), flash.direction,
                            long * .95, wide * .85, rgb, bloom)
            self._flame(camera, flash, position, variant, 0, long, wide, rgb, outer)
            if core > 0:
                self._flame(camera, flash, position, variant, 1, long * .9, wide * .86, core_rgb, core)
            # 화염 위에 덧씌워 심지 둘레가 타 들어가듯 번지게 한다.
            self._square(camera, self.glow, position + flash.direction * (long * .16), wide * .55, hot_rgb, bloom)
        self.particles.draw_air(camera, flashes.particles, rgb, self.spark, self.glow)

    def _flame(self, camera, flash, position, variant, row, length, width, rgb, alpha):
        direction = flash.direction
        side = Vec2(-direction.y, direction.x) * (width / 2 * (-1 if flash.mirrored else 1))
        start, end = position - direction * (length * MUZZLE_U), position + direction * (length * (1 - MUZZLE_U))
        u0, u1 = variant / VARIANTS, (variant + 1) / VARIANTS
        v0, v1 = row / 2, (row + 1) / 2
        self._quad(camera, self.flame, (start - side, end - side, end + side, start + side),
                   ((u0, v0), (u1, v0), (u1, v1), (u0, v1)), rgb, alpha)

    def _soft_beam(self, camera, center, direction, half_length, half_width, rgb, alpha):
        along, side = direction * half_length, Vec2(-direction.y, direction.x) * half_width
        corners = (center - along - side, center + along - side, center + along + side, center - along + side)
        self._quad(camera, self.glow, corners, ((0, 0), (1, 0), (1, 1), (0, 1)), rgb, alpha)

    def _square(self, camera, texture, center, radius, rgb, alpha):
        corners = tuple(center + Vec2(x * radius, y * radius) for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1)))
        self._quad(camera, texture, corners, ((0, 0), (1, 0), (1, 1), (0, 1)), rgb, alpha)

    def _quad(self, camera, texture, corners, uvs, rgb, alpha):
        opacity = round(255 * min(1., max(0., alpha)))
        if not opacity:
            return
        for vertex, point, uv in zip(self.vertices, corners, uvs):
            vertex.position.x, vertex.position.y = camera.world_to_screen((point.x, point.y))
            vertex.tex_coord.x, vertex.tex_coord.y = uv
            vertex.color.r, vertex.color.g, vertex.color.b, vertex.color.a = *rgb, opacity
        p = self.renderer.pico
        if p.SDL_RenderGeometry(p.renderer, texture, self.vertices, 4, self.indices, 6) != 0:
            raise RuntimeError("총구 화염 표시 실패")
