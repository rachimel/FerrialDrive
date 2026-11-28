"""검 필살기용 베임선과 적 피격 섬광의 공유 텍스처."""

from ctypes import c_int
from dataclasses import dataclass
from math import atan2, cos, exp, hypot, sin, tau
from random import Random

from ferrial_drive.animation import exponential_out, smooth_step
from ferrial_drive.combat.geometry import Vec2
from .canvas import renderer_name
from .flash_quad_instances import FlashQuadInstances


ATLAS_WIDTH, ATLAS_HEIGHT = 640, 256
CUT_HEIGHT = 112
HIT_SIZE = 128
CUT_TILE = (0, 0, ATLAS_WIDTH, CUT_HEIGHT)
THIN_TILE = (0, CUT_HEIGHT // 2, ATLAS_WIDTH, 1)
HIT_TILE = (0, 120, HIT_SIZE, HIT_SIZE)
HIT_UV = ((HIT_TILE[0] + .5) / ATLAS_WIDTH, (HIT_TILE[1] + .5) / ATLAS_HEIGHT,
          (HIT_TILE[0] + HIT_SIZE - .5) / ATLAS_WIDTH, (HIT_TILE[1] + HIT_SIZE - .5) / ATLAS_HEIGHT)
CUT_EXPAND_SECONDS = .065
CUT_FADE_SECONDS = .42
CUT_MAX_THICKNESS_PIXELS = 215
HIT_LIFETIME_SECONDS = .23


def ultimate_texture_pixels():
    """가닥이 갈라진 검광과 가운데가 열린 비대칭 파열을 한 장에 굽는다."""
    pixels = bytearray(ATLAS_WIDTH * ATLAS_HEIGHT * 4)
    rng = Random(81)
    strands = [(.08 + .87 * rng.random(), rng.uniform(-.82, .82), rng.uniform(.008, .038),
                rng.uniform(.24, .92), rng.uniform(.10, .62)) for _ in range(18)]
    for x in range(1, ATLAS_WIDTH - 1):
        along = x / (ATLAS_WIDTH - 1)
        edge = min(1, along / .08, (1 - along) / .038)
        tip = exp(-((along - .865) / .107) ** 2)
        width = .035 + .22 * along ** 1.2 + .11 * tip
        center = .043 * sin(tau * along - .25)
        fibers = [(center + lane * width * 2, span, gain * sin((along - start) / (end - start) * tau / 2))
                  for start, lane, span, end, gain in strands if start < along < end]
        base = 135 + 75 * along
        for y in range(1, CUT_HEIGHT - 1):
            v = 2 * (y + .5) / CUT_HEIGHT - 1 - center
            filament = exp(-2 * (v / (width * .47)) ** 2)
            glow = exp(-1.8 * (v / (width * 1.4)) ** 2)
            detail = sum(intensity * exp(-((v + center - lane) / span) ** 2)
                         for lane, span, intensity in fibers)
            energy = filament * (.56 + .42 * tip) + glow * (.23 + .29 * tip) + detail
            white = min(1, filament * (.20 + .80 * tip) + detail * .18)
            light = round(base + (255 - base) * white)
            offset = (y * ATLAS_WIDTH + x) * 4
            pixels[offset:offset + 4] = bytes((light, light, light, round(255 * min(1, edge * energy))))

    tile_x, tile_y, _, _ = HIT_TILE
    for row in range(1, HIT_SIZE - 1):
        for column in range(1, HIT_SIZE - 1):
            x = (2 * (column + .5) / HIT_SIZE - 1) / 1.08
            y = (2 * (row + .5) / HIT_SIZE - 1) / .86
            angle, radius = atan2(y, x), hypot(x, y)
            lobe = .50 + .50 * cos(angle * 2 - .55)
            plume = (.5 + .5 * cos(9 * angle + .65 * sin(angle * 4))) ** 4
            hairs = (.5 + .5 * cos(27 * angle + 1.1 * sin(7 * angle) + 2.8 * radius)) ** 6
            outer = .53 + .050 * sin(5 * angle + .4) + (.06 + .24 * lobe) * plume
            inner = .26 + .045 * sin(4 * angle - .3) + .10 * plume
            rim = smooth_step((radius - inner) / .12) * smooth_step((outer - radius) / .135)
            front = exp(-((radius - outer + .07) / .083) ** 2)
            halo = .18 * exp(-((radius - outer + .015) / .16) ** 2)
            fibers = .27 * hairs * front * (.38 + .62 * lobe)
            pulse = (.72 + .28 * sin(angle * 17 - radius * 14) ** 2) * (.65 + .35 * lobe)
            glow = min(1, pulse * rim + halo + fibers)
            if glow > 0:
                light = round(145 + 110 * rim)
                offset = ((tile_y + row) * ATLAS_WIDTH + tile_x + column) * 4
                pixels[offset:offset + 4] = bytes((light, light, light, round(glow * 255)))
    return bytes(pixels)


@dataclass(slots=True)
class UltimateHitFlash:
    position: Vec2
    angle: float
    color: tuple[int, int, int]
    intensity: float
    age_seconds: float = 0


class PicoUltimateEffects:
    def __init__(self, renderer):
        self.renderer = renderer
        self.hits = []
        self.capacity = 0
        self.flash_instances = None
        p = renderer.pico
        self.texture = p.SDL_CreateTexture(p.renderer, p.SDL_PIXELFORMAT_RGBA32, p.SDL_TEXTUREACCESS_STATIC,
                                           ATLAS_WIDTH, ATLAS_HEIGHT)
        if not self.texture:
            raise RuntimeError("필살기 텍스처 생성 실패")
        try:
            if (p.SDL_UpdateTexture(self.texture, None, ultimate_texture_pixels(), ATLAS_WIDTH * 4)
                    or p.SDL_SetTextureBlendMode(self.texture, p.SDL_BLENDMODE_ADD)
                    or p.SDL_SetTextureScaleMode(self.texture, p.SDL_ScaleModeLinear)):
                raise RuntimeError("필살기 텍스처 준비 실패")
            if renderer_name(p) == "opengl":
                try:
                    self.flash_instances = FlashQuadInstances(p)
                except RuntimeError:
                    # 인스턴싱을 지원하지 않는 컨텍스트에서는 SDL 정점 배치를 사용한다.
                    pass
        except BaseException:
            self.close()
            raise

    def reset(self):
        self.hits.clear()

    def update(self, seconds):
        if self.hits:
            for hit in self.hits:
                hit.age_seconds += seconds
            self.hits[:] = [hit for hit in self.hits if hit.age_seconds < HIT_LIFETIME_SECONDS]

    def emit_hit(self, position, angle, color, intensity, *, delay_seconds=0):
        self.hits.append(UltimateHitFlash(position, angle, color, intensity, age_seconds=-delay_seconds))
        return delay_seconds + HIT_LIFETIME_SECONDS

    def _reserve(self, capacity):
        if self.capacity >= capacity:
            return
        self.capacity = max(16, capacity, self.capacity * 2)
        p = self.renderer.pico
        self.vertices = (p.SDL_Vertex * (self.capacity * 4))()
        self.indices = (c_int * (self.capacity * 6))(*(
            index * 4 + corner for index in range(self.capacity) for corner in (0, 1, 2, 0, 2, 3)))

    def _quad(self, index, tile, start, end, thickness, opacity, color=(255, 255, 255)):
        heading = (end - start).normalized(Vec2(1, 0))
        side = Vec2(-heading.y, heading.x) * (thickness / 2)
        x, y, width, height = tile
        uv_x = ((x + .5) / ATLAS_WIDTH, (x + width - .5) / ATLAS_WIDTH)
        uv_y = ((y + .5) / ATLAS_HEIGHT, (y + height - .5) / ATLAS_HEIGHT)
        points = (start - side, end - side, end + side, start + side)
        for corner, (u, v) in enumerate(((0, 0), (1, 0), (1, 1), (0, 1))):
            vertex = self.vertices[index * 4 + corner]
            vertex.position.x, vertex.position.y = points[corner].x, points[corner].y
            vertex.tex_coord.x, vertex.tex_coord.y = uv_x[u], uv_y[v]
            vertex.color.r, vertex.color.g, vertex.color.b, vertex.color.a = *color, round(255 * opacity)

    def draw(self, camera, *, cut=None, spark=None):
        count = (cut is not None) + (spark is not None)
        if not self.hits and not count:
            return
        self._reserve(count if self.flash_instances else count + len(self.hits))
        zoom = camera.zoom
        used = 0
        if cut is not None:
            start, end, elapsed, delay, impact_window, color = cut
            release = elapsed - delay
            a, b = (Vec2(*camera.world_to_screen((p.x, p.y))) for p in (start, end))
            if release < 0:
                self._quad(used, THIN_TILE, a, b, 1, .94, color)
            else:
                grow = .65 + .35 * exponential_out(release / CUT_EXPAND_SECONDS)
                fade = max(0., release - impact_window)
                opacity = max(0., 1 - fade / CUT_FADE_SECONDS) ** .85 * (1 - .34 * min(1., release / impact_window))
                thickness = 1 + CUT_MAX_THICKNESS_PIXELS * zoom * grow
                self._quad(used, CUT_TILE, a, b, thickness, opacity, color)
            used += 1
        if spark is not None:
            position, angle, opacity, color = spark
            center = Vec2(*camera.world_to_screen((position.x, position.y)))
            side = Vec2(cos(angle), sin(angle)) * (19 * zoom)
            self._quad(used, HIT_TILE, center - side, center + side, 38 * zoom, opacity, color)
            used += 1
        if self.flash_instances is None:
            used = self._write_hit_quads(camera, used)
        if used:
            self._submit(used)
        if self.flash_instances is not None and self.hits:
            self.renderer.flush_batch()
            self.flash_instances.draw(camera, self.texture, HIT_UV, self.hits,
                                      lifetime=HIT_LIFETIME_SECONDS, radii=(32, 123))

    def _write_hit_quads(self, camera, used):
        zoom = camera.zoom
        for hit in self.hits:
            if hit.age_seconds < -1e-9:
                continue
            progress = max(0., hit.age_seconds) / HIT_LIFETIME_SECONDS
            radius = (32 + 91 * (1 - (1 - progress) ** 3)) * zoom
            center = Vec2(*camera.world_to_screen((hit.position.x, hit.position.y)))
            side = Vec2(cos(hit.angle), sin(hit.angle)) * radius
            opacity = min(1., .68 + progress * 8) * (1 - progress) ** 1.8 * hit.intensity
            self._quad(used, HIT_TILE, center - side, center + side, radius * 2, opacity, hit.color)
            used += 1
        return used

    def _submit(self, used):
        self.renderer.flush_batch()
        p = self.renderer.pico
        if p.SDL_RenderGeometry(p.renderer, self.texture, self.vertices, used * 4, self.indices, used * 6):
            raise RuntimeError("필살기 텍스처 표시 실패")

    def close(self):
        if self.flash_instances is not None:
            self.flash_instances.close()
            self.flash_instances = None
        if self.texture:
            self.renderer.pico.SDL_DestroyTexture(self.texture)
            self.texture = None
