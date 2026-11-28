"""미사일 연기 리본과 중심부터 걷히는 원형 폭발."""

from ctypes import byref, c_char_p, c_int, c_uint, c_void_p
from dataclasses import dataclass
from math import ceil, cos, floor, sin, tau

from ferrial_drive.animation import exponential_out, linear, smooth_step
from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.diagnostics.gpu_profile import bind_gl
from .canvas import renderer_name
from .combat_action_effects import MISSILE_BLAST_LIFETIME_SECONDS, MISSILE_SMOKE_LIFETIME_SECONDS
from .sword_trail_geometry import ribbon_edges


SMOKE_REPEAT_PIXELS = 115
SMOKE_ROWS = ((0., 0.), (.23, .63), (.5, 1.), (.77, .63), (1., 0.))
BLAST_SLICES = 40
BLAST_DIRECTIONS = tuple((cos(tau * i / BLAST_SLICES), sin(tau * i / BLAST_SLICES))
                         for i in range(BLAST_SLICES))


@dataclass(frozen=True)
class BlastLayer:
    lifetime_seconds: float
    expand_seconds: float
    hold_seconds: float
    max_scale: float
    opacity: float

    def sample(self, age_seconds):
        scale = self.max_scale * (.22 + .78 * exponential_out(age_seconds / self.expand_seconds))
        clearing = linear((age_seconds - self.hold_seconds) / (self.lifetime_seconds - self.hold_seconds))
        hole = smooth_step(clearing) if clearing else 0.
        opacity = max(0., 1 - clearing) ** 1.1 * self.opacity
        return scale, hole, opacity


DUST = BlastLayer(MISSILE_BLAST_LIFETIME_SECONDS, .24, .067, 1.08, .95)
FIRE = BlastLayer(.29, .12, .034, .61, 1.)


def _supports_compute_smoke(pico):
    if renderer_name(pico) != "opengl":
        return False
    version = bind_gl(pico, "glGetString", c_char_p, [c_uint])(0x1F02)
    if not version or tuple(map(int, version.split()[0].split(b".")[:2])) < (4, 3):
        return False
    vertex_blocks = c_int()
    bind_gl(pico, "glGetIntegerv", None, [c_uint, c_void_p])(0x90D6, byref(vertex_blocks))
    return vertex_blocks.value > 0


def smoke_sections(points, camera):
    ages = [linear(p.age_seconds / MISSILE_SMOKE_LIFETIME_SECONDS) for p in points]
    centers = [Vec2(*camera.world_to_screen((p.position.x, p.position.y - 12 * age)))
               for p, age in zip(points, ages)]
    widths = [(4 + 32 * age ** .62) * camera.zoom for age in ages]
    sections = [(*edge, point.distance_pixels / SMOKE_REPEAT_PIXELS,
                 .92 * (1 - age) ** 1.45 * smooth_step(point.distance_pixels / 48))
                for edge, point, age in zip(ribbon_edges(centers, widths), points, ages)]
    # UV 반전점에 단면을 추가해 Clamp 경계에서 줄이 생기지 않게 한다.
    for previous, current in zip(sections, sections[1:]):
        yield previous
        left, right, phase, opacity = previous
        for turn in range(floor(phase) + 1, ceil(current[2])):
            t = (turn - phase) / (current[2] - phase)
            yield (left + (current[0] - left) * t, right + (current[1] - right) * t,
                   turn, opacity + (current[3] - opacity) * t)
    yield sections[-1]


class PicoMissileEffects:
    def __init__(self, renderer, paths, *, smoke_backend="compute"):
        if smoke_backend not in ("compute", "cpu"):
            raise ValueError("미사일 연기 렌더러는 compute 또는 cpu여야 한다.")
        self.renderer = renderer
        self.compute_smoke = None
        self.textures = {}
        self.vertex_capacity = self.index_capacity = 0
        self.vertices = self.indices = None
        p = renderer.pico
        try:
            for kind, path in paths.items():
                if not path or not path.is_file():
                    continue
                texture = p.IMG_LoadTexture(p.renderer, str(path).encode("utf-8"))
                if not texture:
                    raise OSError(f"미사일 이펙트 텍스처 로딩 실패: {path}")
                self.textures[kind] = texture
                blend = p.SDL_BLENDMODE_ADD if kind == "fire" else p.SDL_BLENDMODE_BLEND
                if p.SDL_SetTextureBlendMode(texture, blend) or p.SDL_SetTextureScaleMode(texture, p.SDL_ScaleModeLinear):
                    raise RuntimeError(f"미사일 이펙트 텍스처 준비 실패: {path}")
            if smoke_backend == "compute" and _supports_compute_smoke(p):
                from .compute_missile_smoke import ComputeMissileSmoke

                self.compute_smoke = ComputeMissileSmoke(
                    p, lifetime_seconds=MISSILE_SMOKE_LIFETIME_SECONDS, repeat_pixels=SMOKE_REPEAT_PIXELS,
                )
                self.compute_smoke.prepare(self.textures.get("smoke"))
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.compute_smoke is not None:
            self.compute_smoke.close()
            self.compute_smoke = None
        for texture in self.textures.values():
            self.renderer.pico.SDL_DestroyTexture(texture)
        self.textures.clear()

    def reserve(self, vertices, indices):
        if vertices > self.vertex_capacity:
            self.vertex_capacity = max(vertices, 256, 2 * self.vertex_capacity)
            self.vertices = (self.renderer.pico.SDL_Vertex * self.vertex_capacity)()
        if indices > self.index_capacity:
            self.index_capacity = max(indices, 512, 2 * self.index_capacity)
            self.indices = (c_int * self.index_capacity)()

    def vertex(self, index, x, y, u, v, color, opacity):
        vertex = self.vertices[index]
        vertex.position.x, vertex.position.y = x, y
        vertex.tex_coord.x, vertex.tex_coord.y = u, v
        vertex.color.r, vertex.color.g, vertex.color.b, vertex.color.a = *color, round(opacity * 255)

    def submit(self, kind, vertex_count, index_count):
        self.renderer.flush_batch()
        p = self.renderer.pico
        texture = self.textures.get(kind)
        previous = c_int()
        if not texture:
            p.SDL_GetRenderDrawBlendMode(p.renderer, byref(previous))
            p.SDL_SetRenderDrawBlendMode(p.renderer, p.SDL_BLENDMODE_ADD if kind == "fire" else p.SDL_BLENDMODE_BLEND)
        try:
            if p.SDL_RenderGeometry(p.renderer, texture, self.vertices, vertex_count, self.indices, index_count):
                raise RuntimeError(f"미사일 이펙트 표시 실패: {kind}")
        finally:
            if not texture:
                p.SDL_SetRenderDrawBlendMode(p.renderer, previous.value)

    def draw_smoke(self, trails, heads, camera):
        if not trails:
            return
        if self.compute_smoke is not None:
            self.compute_smoke.render(trails, heads, camera, self.textures.get("smoke"), self.renderer)
            return
        rows = []
        for trail_id, trail in trails.items():
            head = heads.get(trail_id)
            points = trail
            if head is not None and (head - trail[-1].position).length > .1:
                points = [*trail, trail[-1].next_point(head, 0.)]
            if len(points) > 1:
                rows.append(list(smoke_sections(points, camera)))
        if not rows:
            return
        columns = len(SMOKE_ROWS)
        count = sum(map(len, rows))
        self.reserve(count * columns, (count - len(rows)) * (columns - 1) * 6)
        vertex_count = index_count = 0
        color = (239, 237, 232)
        for trace in rows:
            for row, (left, right, phase, opacity) in enumerate(trace):
                u = 1 - abs(phase % 2 - 1)
                for v, coverage in SMOKE_ROWS:
                    point = left + (right - left) * v
                    self.vertex(vertex_count, point.x, point.y, u, v, color, coverage * opacity)
                    vertex_count += 1
                if row:
                    for column in range(columns - 1):
                        first = vertex_count - 2 * columns + column
                        second = first + columns
                        self.indices[index_count:index_count + 6] = (first, first + 1, second + 1, first, second + 1, second)
                        index_count += 6
        self.submit("smoke", vertex_count, index_count)

    def draw_blasts(self, blasts, camera):
        if not blasts:
            return
        for kind, layer in (("dust", DUST), ("fire", FIRE)):
            active = [blast for blast in blasts if blast.age_seconds < layer.lifetime_seconds]
            if not active:
                continue
            slices = BLAST_SLICES
            ring_count = 4
            self.reserve(len(active) * slices * ring_count, len(active) * slices * (ring_count - 1) * 6)
            vertex_count = index_count = 0
            textured = kind in self.textures
            color = (255, 255, 255) if textured else ((235, 231, 225) if kind == "dust" else (255, 160, 60))
            for blast in active:
                center_x, center_y = camera.world_to_screen((blast.position.x, blast.position.y))
                scale, hole, opacity = layer.sample(blast.age_seconds)
                radius = blast.radius_pixels * scale * camera.zoom
                feather = min(.19, 1 - hole)
                # 중심에서 시작한 빈 원의 경계만 부드럽게 가려 바깥 질감이 유지된다.
                rings = ((hole, 0. if hole else 1.), (hole + feather, 1.),
                         (max(.82, hole + feather), 1. if textured else .35), (1., 1. if textured else 0.))
                start = vertex_count
                for distance, weight in rings:
                    for dx, dy in BLAST_DIRECTIONS:
                        u, v = dx * distance, dy * distance
                        self.vertex(vertex_count, center_x + u * radius, center_y + v * radius,
                                    .5 + u * .5, .5 + v * .5, color, opacity * weight)
                        vertex_count += 1
                for ring in range(ring_count - 1):
                    for side in range(slices):
                        offset = start + ring * slices
                        first, next_side = offset + side, offset + (side + 1) % slices
                        self.indices[index_count:index_count + 6] = (first, next_side, next_side + slices,
                                                                     first, next_side + slices, first + slices)
                        index_count += 6
            self.submit(kind, vertex_count, index_count)
