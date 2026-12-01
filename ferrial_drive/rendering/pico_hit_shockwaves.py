"""피격 충격파를 방향성 메시와 총탄용 원형 마스크로 일괄 표시한다."""

from ctypes import memmove, c_float, c_int, byref
from math import atan2, cos, hypot, sin, sqrt

from .canvas import renderer_name
from .energy_tones import energy_tones
from .gl_pass import SdlOpenGLPass
from .hud_batch import QUAD as QUAD_VERTICES
from .pico_energy_particles import PicoEnergyParticles
from .pico_metal_debris import PicoMetalDebris
from .primitive_batch import PrimitiveInstances


GUN_RING_TILE = 128
GUN_RING_COLUMNS = 4
GUN_RING_LAST_FRAME = GUN_RING_COLUMNS ** 2 - 1
GUN_RING_TEXTURE_SIZE = GUN_RING_COLUMNS * GUN_RING_TILE
GUN_RING_UV = tuple((x / GUN_RING_COLUMNS, (x + 1) / GUN_RING_COLUMNS,
                     y / GUN_RING_COLUMNS, (y + 1) / GUN_RING_COLUMNS)
                    for y in range(GUN_RING_COLUMNS) for x in range(GUN_RING_COLUMNS))
GUN_RING_TEXTURE_RADIUS = GUN_RING_TILE / 2 - 2
GUN_RING_MAX_WIDTH = .85
SDL_WAVE_BATCH_SIZE = 64


def gun_ring_pixels():
    """밝은 바깥 파면과 안쪽으로 감쇠하는 방사형 잔광을 두께별로 굽는다."""
    size = GUN_RING_TEXTURE_SIZE
    pixels = bytearray(b"\xff\xff\xff\x00" * (size * size))
    axis = [i + .5 - GUN_RING_TILE / 2 for i in range(GUN_RING_TILE)]
    samples = []
    for row, y in enumerate(axis):
        for column, x in enumerate(axis):
            distance = GUN_RING_TEXTURE_RADIUS - hypot(x, y)
            if distance <= 0:
                continue
            angle = atan2(y, x)
            ripple = 15 * angle + sin(4 * angle) + .35 * cos(7 * angle)
            ray = (.5 + .5 * cos(ripple)) ** 4 * (.78 + .22 * cos(7 * angle + .3))
            inset = .22 * (1 - ray)
            samples.append(((row * size + column) * 4, distance, ray, inset, 1 - inset, .85 + 2.65 * ray))
    for frame in range(GUN_RING_LAST_FRAME + 1):
        width = max(1.5, GUN_RING_TEXTURE_RADIUS * GUN_RING_MAX_WIDTH * (frame / GUN_RING_LAST_FRAME) ** 2)
        tile_y, tile_x = divmod(frame, GUN_RING_COLUMNS)
        tail_limit = .90 * GUN_RING_TEXTURE_RADIUS / width
        start = (tile_y * size + tile_x) * GUN_RING_TILE * 4 + 3
        for offset, distance, ray, inset, front_length, base_tail in samples:
            depth = distance / width - inset
            if depth <= 0:
                continue
            tail_length = min(base_tail, tail_limit - inset)
            front = trail = 0.
            # 파면과 잔광의 유효 영역에서만 감쇠를 계산한다.
            if depth < front_length:
                t = depth / front_length
                front = min(1., t / .22) * (1 - t) ** 1.6
            if depth < tail_length:
                trail = min(1., depth / .22) * (1 - depth / tail_length) ** 1.8
            if front or trail:
                alpha = min(1., 1.35 * front + .76 * ray * trail)
                pixels[start + offset] = round(255 * alpha)
    return bytes(pixels)


class _GunWaveBatch:
    def __init__(self, renderer):
        self.renderer = renderer
        self.capacity = 0
        self.vertices = self.indices = None
        size = GUN_RING_TEXTURE_SIZE
        p = renderer.pico
        self.texture = p.SDL_CreateTexture(p.renderer, p.SDL_PIXELFORMAT_RGBA32, p.SDL_TEXTUREACCESS_STATIC,
                                           size, size)
        if not self.texture:
            raise RuntimeError("총탄 충격파 텍스처 생성 실패")
        try:
            if (p.SDL_UpdateTexture(self.texture, None, gun_ring_pixels(), size * 4)
                    or p.SDL_SetTextureBlendMode(self.texture, p.SDL_BLENDMODE_ADD)
                    or p.SDL_SetTextureScaleMode(self.texture, p.SDL_ScaleModeLinear)):
                raise RuntimeError("총탄 충격파 텍스처 초기화 실패")
        except BaseException:
            self.close()
            raise

    def draw(self, camera, waves, time_seconds):
        p = self.renderer.pico
        viewport = p.SDL_Rect()
        p.SDL_RenderGetViewport(p.renderer, byref(viewport))
        count, resized = 0, False
        zoom = camera.zoom
        limit_x, limit_y = viewport.w + 1, viewport.h + 1
        pack = QUAD_VERTICES.pack_into
        for wave in waves:
            remaining = 1 - (time_seconds - wave.created_seconds) / wave.lifetime_seconds
            radius = wave.radius_pixels * (1 - .72 * remaining ** 2)
            cx, cy = camera.world_to_screen(wave.origin)
            extent = radius * zoom * (GUN_RING_TILE / 2) / GUN_RING_TEXTURE_RADIUS
            if cx + extent < -1 or cx - extent > limit_x or cy + extent < -1 or cy - extent > limit_y:
                continue
            if count == self.capacity:
                self._reserve(p, len(waves), count)
                resized = True
            width = wave.thickness_pixels * (.20 + .80 * remaining)
            frame = round(GUN_RING_LAST_FRAME * sqrt(min(1., width / (radius * GUN_RING_MAX_WIDTH))))
            opacity = round(255 * wave.opacity * remaining ** 1.3) & 255
            rgba = (*self.renderer.rgba(wave.color)[:3], opacity)
            left, right, top, bottom = cx - extent, cx + extent, cy - extent, cy + extent
            u0, u1, v0, v1 = GUN_RING_UV[frame]
            pack(self.vertices, count * QUAD_VERTICES.size,
                 left, top, *rgba, u0, v0, right, top, *rgba, u1, v0,
                 right, bottom, *rgba, u1, v1, left, bottom, *rgba, u0, v1)
            count += 1
        self.submitted = count
        if not count:
            return False
        self.renderer.flush_batch()
        if p.SDL_RenderGeometry(p.renderer, self.texture, self.vertices, count * 4, self.indices, count * 6):
            raise RuntimeError("총탄 충격파 표시 실패")
        return resized

    def _reserve(self, pico, requested, used):
        capacity = max(requested, 16, self.capacity * 2)
        vertices = (pico.SDL_Vertex * (capacity * 4))()
        if used:
            memmove(vertices, self.vertices, used * QUAD_VERTICES.size)
        self.indices = (c_int * (capacity * 6))(*(
            index * 4 + corner for index in range(capacity) for corner in (0, 1, 2, 0, 2, 3)))
        self.capacity, self.vertices = capacity, vertices

    def close(self):
        if self.texture:
            self.renderer.pico.SDL_DestroyTexture(self.texture)
            self.texture = None
        self.vertices = self.indices = None
        self.capacity = 0


# 펼침축의 위치, 진행축 굴곡, 국소 반폭, 중심선 광량. 양끝으로 갈수록 가늘어진다.
PROFILE = (
    (-1.00, 0.42, 0.00, 0.00), (-0.80, 0.22, 0.28, 0.22),
    (-0.59, 0.24, 0.48, 0.43), (-0.37, 0.06, 0.82, 0.73),
    (-0.14, 0.02, 1.42, 0.97), (0.00, 0.00, 1.78, 1.00),
    (0.18, 0.03, 1.30, 0.91), (0.41, 0.10, 0.70, 0.65),
    (0.64, 0.27, 0.38, 0.38), (0.82, 0.24, 0.22, 0.17), (1.00, 0.48, 0.00, 0.00),
)
SOFT_MESH = tuple((along, bend * .25, (edge - 1) * width, intensity if edge == 1 else 0.)
                  for along, bend, width, intensity in PROFILE for edge in range(3))

# 검은 베는 방향으로 불룩한 초승달 파면 하나다. 앞 가장자리는 날카롭고 뒤는 부드럽게 사라진다.
CRESCENT_SEGMENTS = 48
# 단면의 (앞뒤 위치, 색, 알파). 양수 위치는 파면 앞의 픽셀, 음수는 국소 두께의 배수다.
# 색 번호는 0 옅은 색, 1 흰색, 2 본체색, 3 외곽색이다.
CRESCENT_RAILS = ((2.2, 0, 0.), (0., 1, 1.), (-.18, 0, .95), (-.5, 2, .66), (-1.25, 3, .24), (-2.5, 3, 0.))
CRESCENT_BRIGHT_RAIL = 2
# 두 번째 복제는 폭을 줄인 흰 중심이며 가산 합성한다.
CRESCENT_COPIES = 2
CRESCENT_CORE_WIDTH = .38
CRESCENT_MESH = tuple((index / CRESCENT_SEGMENTS * 2 - 1, offset, float(tone), alpha)
                      for index in range(CRESCENT_SEGMENTS + 1) for offset, tone, alpha in CRESCENT_RAILS)


VERTEX_SHADER = b'''#version 330 core
uniform vec2 outputSize;
uniform float targetFlip;
uniform sampler2D instances;
uniform vec4 transform;
uniform vec4 cameraTransform;
out vec4 ink;
const int QUAD[6] = int[6](0, 1, 2, 0, 2, 3);
const bool blade = __BLADE__;
const int copies = __COPIES__;
const int rails = __RAILS__;
const vec4 shape[] = vec4[](__PROFILE__);
void main() {
    vec4 geometry = texelFetch(instances, ivec2(0, gl_InstanceID / copies), 0);
    vec4 appearance = texelFetch(instances, ivec2(1, gl_InstanceID / copies), 0);
    vec4 color = texelFetch(instances, ivec2(2, gl_InstanceID / copies), 0);
    float t = appearance.x;
    int part = gl_VertexID / 6, corner = QUAD[gl_VertexID % 6];
    int segment = part / (rails - 1);
    int edge = part % (rails - 1) + (corner == 1 || corner == 2 ? 1 : 0);
    int next = corner >= 2 ? 1 : 0;
    vec4 samplePoint = shape[(segment + next) * rails + edge];
    vec2 attack = vec2(geometry.w, appearance.w);
    vec2 lateral = vec2(-attack.y, attack.x);
    float across, depth;
    if (blade) {
        bool core = gl_InstanceID % copies == 1;
        float ease = 1.0 - pow(1.0 - t, 4.0);
        float side = samplePoint.x;
        float body = max(0.0, 1.0 - side * side);
        float width = appearance.y * (2.5 - 1.9 * t) * pow(body, 0.8) * (core ? __CORE_WIDTH__ : 1.0);
        across = geometry.z * (0.42 + 0.68 * ease) * side;
        depth = color.w * ease + geometry.z * (0.08 + 0.56 * ease - (0.26 + 0.34 * ease) * side * side);
        depth += samplePoint.y > 0.0 ? samplePoint.y : samplePoint.y * width;
        float high = max(color.r, max(color.g, color.b));
        float chroma = high - min(color.r, min(color.g, color.b));
        float grey = chroma < 0.02 ? 0.0 : 1.0;
        vec3 pure = (color.rgb - vec3(high - chroma)) / max(chroma, 0.0001);
        float saturation = chroma / max(high, 0.0001);
        int tone = int(samplePoint.z);
        if (core && edge == __BRIGHT_RAIL__) tone = 1;
        float amount = tone == 0 ? 0.22 : tone == 2 ? max(0.55, saturation) : max(0.78, saturation);
        vec3 shade = tone == 1 ? vec3(1.0)
            : (tone == 3 ? 0.95 : 1.0) * (vec3(1.0) - amount * grey * (vec3(1.0) - pure));
        float fade = 1.0 - smoothstep(0.28, 1.0, t);
        float alpha = appearance.z * samplePoint.w * fade * pow(body, 0.35);
        // premultiplied blending: the white core outputs zero alpha and adds in the same draw.
        ink = vec4(shade * alpha, core ? 0.0 : alpha);
    } else {
        float ease = 1.0 - pow(1.0 - t, 3.0);
        float spread = geometry.z * mix(.15, 1.0, ease);
        float width = appearance.y * (1.0 - .6*t);
        depth = color.w * ease + spread * samplePoint.y + width * samplePoint.z;
        across = spread * samplePoint.x;
        vec3 shade = mix(color.rgb, vec3(1.0), (1.0 - t) * .35);
        ink = vec4(shade, appearance.z * samplePoint.w * pow(1.0-t, 1.5));
    }
    vec2 point = geometry.xy + lateral * across + attack * depth;
    vec2 screen = cameraTransform.xy + point * cameraTransform.z;
    screen = transform.xy + screen * transform.zw;
    vec2 ndc = screen / outputSize;
    gl_Position = vec4(ndc.x * 2.0 - 1.0, (1.0 - ndc.y * 2.0) * targetFlip, 0.0, 1.0);
}
'''


def mesh_shader(mesh, blade):
    rows = ", ".join("vec4(" + ", ".join(f"{v:.6f}" for v in row) + ")" for row in mesh)
    return VERTEX_SHADER.replace(b"__CORE_WIDTH__", str(CRESCENT_CORE_WIDTH).encode("ascii")).replace(
        b"__BRIGHT_RAIL__", str(CRESCENT_BRIGHT_RAIL).encode("ascii")).replace(
        b"__RAILS__", str(len(CRESCENT_RAILS) if blade else 3).encode("ascii")).replace(
        b"__COPIES__", str(CRESCENT_COPIES if blade else 1).encode("ascii")).replace(
        b"__PROFILE__", rows.encode("ascii")).replace(
        b"__BLADE__", b"true" if blade else b"false")


FRAGMENT_SHADER = b'''#version 330 core
in vec4 ink;
out vec4 result;
void main() { result = ink; }
'''


def crescent_points(wave, t, rgb, *, core):
    """SDL 호환 경로의 초승달 정점. 정점 셰이더와 같은 식을 쓴다. (월드 x, y, RGB, 알파)"""
    ease = 1 - (1 - t) ** 4
    tones = energy_tones("#%02X%02X%02X" % tuple(rgb))
    palette = (tones["pale"], tones["core"], tones["body"], tones["glow"])
    dx, dy = wave.direction
    span = wave.radius_pixels * (.42 + .68 * ease)
    center = wave.forward_travel_pixels * ease + wave.radius_pixels * (.08 + .56 * ease)
    bend = wave.radius_pixels * (.26 + .34 * ease)
    thickness = wave.thickness_pixels * (2.5 - 1.9 * t) * (CRESCENT_CORE_WIDTH if core else 1)
    fade = max(0., min(1., (t - .28) / .72))
    opacity = wave.opacity * (1 - fade * fade * (3 - 2 * fade))
    for index, (side, offset, tone, alpha) in enumerate(CRESCENT_MESH):
        body = max(0., 1 - side * side)
        depth = center - bend * side * side + (offset if offset > 0 else offset * thickness * body ** .8)
        lateral = span * side
        if core and index % len(CRESCENT_RAILS) == CRESCENT_BRIGHT_RAIL:
            tone = 1
        yield (wave.origin[0] - dy * lateral + dx * depth, wave.origin[1] + dx * lateral + dy * depth,
               palette[int(tone)], round(255 * opacity * alpha * body ** .35))


class ShockwaveInstances(PrimitiveInstances):
    def __init__(self, pico, mesh, blade):
        rails = len(CRESCENT_RAILS) if blade else 3
        self.vertex_count = (len(mesh) // rails - 1) * (rails - 1) * 6
        self.blade = blade
        self.texture = self.capacity = 0
        SdlOpenGLPass.__init__(self, pico, vertex_shader=mesh_shader(mesh, blade), fragment_shader=FRAGMENT_SHADER,
                               extra_uniforms=("instances", "transform", "cameraTransform"))

    def draw(self, camera, data, count, capacity):
        with self.batch():
            self.glUniform4f(self.uniforms["cameraTransform"], *camera.world_to_screen((0, 0)), camera.zoom, 0)
            self.glBlendFuncSeparate(1 if self.blade else 0x0302, 0x0303 if self.blade else 1, 0, 1)
            # 공통 배치가 GL/SDL viewport 상태를 확정하며 클립도 현재 타깃을 따른다.
            sx, sy = c_float(), c_float()
            self.pico.SDL_RenderGetScale(self.pico.renderer, byref(sx), byref(sy))
            vx, vy, vw, vh = self.viewport
            clip = self.pico.SDL_Rect(vx, vy, vw, vh)
            if self.pico.SDL_RenderIsClipEnabled(self.pico.renderer):
                self.pico.SDL_RenderGetClipRect(self.pico.renderer, byref(clip))
                clip = self.pico.SDL_Rect(vx + int(clip.x * sx.value), vy + int(clip.y * sy.value),
                                          int(clip.w * sx.value), int(clip.h * sy.value))
            self.glEnable(0x0C11)
            cy = self.output_size[1] - clip.y - clip.h if self.target_flip > 0 else clip.y
            self.glScissor(clip.x, cy, clip.w, clip.h)
            self.render(data, count, capacity, vertices=self.vertex_count, primitive=0x0004,
                        instances_per_row=CRESCENT_COPIES if self.blade else 1)


class _WaveBatch:
    def __init__(self, renderer, blade=False):
        self.blade = blade
        self.mesh = CRESCENT_MESH if blade else SOFT_MESH
        self.rails = len(CRESCENT_RAILS) if blade else 3
        self.segments = len(self.mesh) // self.rails - 1
        self.index_count = self.segments * (self.rails - 1) * 6
        self.copies = CRESCENT_COPIES if blade else 1
        self.renderer = renderer
        self.native = ShockwaveInstances(renderer.pico, self.mesh, blade) if renderer_name(renderer.pico) == "opengl" else None
        self.capacity = 0
        self.data = self.vertices = self.indices = None
        self.views = []
        self.stats = {}

    def draw_waves(self, camera, waves, time_seconds):
        self.stats = dict(backend="instanced" if self.native else "sdl", effects=len(waves),
                          submits=0, upload_bytes=0, buffer_allocations=0)
        if not waves:
            return
        count = len(waves)
        reserve = count if self.native else min(count, SDL_WAVE_BATCH_SIZE)
        if reserve > self.capacity:
            self.capacity = max(reserve, SDL_WAVE_BATCH_SIZE, self.capacity * 2)
            self.data = (c_float * (self.capacity * 12))()
            if not self.native:
                p = self.renderer.pico
                self.vertices = (p.SDL_Vertex * (self.capacity * self.copies * len(self.mesh)))()
                self.views = [(vertex.position, vertex.color) for vertex in self.vertices]
                self.indices = (c_int * (self.capacity * self.copies * self.index_count))(*(
                    wave * len(self.mesh) + (segment + along) * self.rails + edge + radial
                    for wave in range(self.capacity * self.copies) for segment in range(self.segments) for edge in range(self.rails - 1)
                    for along, radial in ((0, 0), (0, 1), (1, 1), (0, 0), (1, 1), (1, 0))))
            self.stats["buffer_allocations"] = 1
        self.renderer.flush_batch()
        if self.native:
            for index, wave in enumerate(waves):
                progress = (time_seconds - wave.created_seconds) / wave.lifetime_seconds
                rgb = self.renderer.rgba(wave.color)[:3]
                offset = index * 12
                self.data[offset:offset + 12] = (*wave.origin, wave.radius_pixels, wave.direction[0],
                    progress, wave.thickness_pixels, wave.opacity, wave.direction[1], *(channel / 255 for channel in rgb), wave.forward_travel_pixels)
            self.native.draw(camera, self.data, count, self.capacity)
            self.stats["upload_bytes"] = count * 48
            self.stats["submits"] = 1
        else:
            for offset in range(0, count, SDL_WAVE_BATCH_SIZE):
                self._draw_sdl(camera, waves[offset:offset + SDL_WAVE_BATCH_SIZE], time_seconds)
                self.stats["submits"] += 1

    def _draw_sdl(self, camera, waves, time_seconds):
        p = self.renderer.pico
        zoom, screen = camera.zoom, camera.world_to_screen((0, 0))
        for index, wave in enumerate(waves):
            t = (time_seconds - wave.created_seconds) / wave.lifetime_seconds
            for piece in range(self.copies):
                if self.blade:
                    # 일반 합성 복제를 모두 앞에 두고 가산 중심을 뒤에 모은다.
                    start_index = (piece * len(waves) + index) * len(self.mesh)
                    points = crescent_points(wave, t, self.renderer.rgba(wave.color)[:3], core=piece == 1)
                else:
                    start_index = index * len(self.mesh)
                    points = self._soft_points(wave, t)
                for vertex, (x, y, shade, alpha) in enumerate(points):
                    position, color = self.views[start_index + vertex]
                    position.x, position.y = x * zoom + screen[0], y * zoom + screen[1]
                    color.r, color.g, color.b = shade
                    color.a = alpha
        total = len(waves) * self.copies * self.index_count
        passes = (((p.SDL_BLENDMODE_BLEND, 0, total // 2), (p.SDL_BLENDMODE_ADD, total // 2, total // 2))
                  if self.blade else ((p.SDL_BLENDMODE_ADD, 0, total),))
        previous = c_int()
        p.SDL_GetRenderDrawBlendMode(p.renderer, byref(previous))
        try:
            for mode, first, count in passes:
                p.SDL_SetRenderDrawBlendMode(p.renderer, mode)
                indices = (c_int * count).from_buffer(self.indices, first * 4)
                if p.SDL_RenderGeometry(p.renderer, None, self.vertices, len(waves) * self.copies * len(self.mesh),
                                         indices, count):
                    raise RuntimeError("피격 충격파 표시 실패")
        finally:
            p.SDL_SetRenderDrawBlendMode(p.renderer, previous.value)

    def _soft_points(self, wave, t):
        ease = 1 - (1 - t) ** 3
        travel = wave.forward_travel_pixels * ease
        radius = wave.radius_pixels * (.15 + .85 * ease)
        thickness = wave.thickness_pixels * (1 - .6 * t)
        opacity = wave.opacity * (1 - t) ** 1.5
        white = (1 - t) * .35
        shade = tuple(round(c + (255 - c) * white) for c in self.renderer.rgba(wave.color)[:3])
        dx, dy = wave.direction
        for along, bend, width, intensity in self.mesh:
            depth = travel + radius * bend + thickness * width
            lateral = radius * along
            yield (wave.origin[0] - dy * lateral + dx * depth, wave.origin[1] + dx * lateral + dy * depth,
                   shade, round(255 * opacity * intensity))

    def close(self):
        if self.native:
            self.native.close()
            self.native = None
        self.data = self.vertices = self.indices = None
        self.views.clear()
        self.capacity = 0


class PicoHitShockwaves(_WaveBatch):
    def __init__(self, renderer):
        super().__init__(renderer)
        self.energy_particles = self.sword = self.gun = self.debris = None
        try:
            self.debris = PicoMetalDebris(renderer)
            self.energy_particles = PicoEnergyParticles(renderer)
            self.sword = _WaveBatch(renderer, blade=True)
            self.gun = _GunWaveBatch(renderer)
        except BaseException:
            self.close()
            raise

    def draw(self, camera, effects):
        soft, blades, rings = [], [], []
        for wave in effects.waves:
            if 0 <= effects.time_seconds - wave.created_seconds < wave.lifetime_seconds:
                if wave.source == "gun" and not effects.gun_ring_visible:
                    continue
                if wave.source in ("gun", "sword_ultimate"):
                    rings.append(wave)
                elif wave.source == "sword":
                    blades.append(wave)
                else:
                    soft.append(wave)
        self.draw_waves(camera, soft, effects.time_seconds)
        if blades:
            self.sword.draw_waves(camera, blades, effects.time_seconds)
            for key in ("effects", "submits", "upload_bytes", "buffer_allocations"):
                self.stats[key] += self.sword.stats[key]
        if rings:
            self.stats["buffer_allocations"] += self.gun.draw(camera, rings, effects.time_seconds)
            self.stats["effects"] += self.gun.submitted
            self.stats["submits"] += bool(self.gun.submitted)

        self.energy_particles.draw(camera, effects)

    def draw_debris(self, camera, effects):
        """총기 명중 섬광 위, 검 베임선 아래에 그리도록 호출 시점은 실행부가 정한다."""
        return self.debris.draw(camera, effects.debris, effects.time_seconds)

    def close(self):
        for resource in (self.gun, self.sword, self.energy_particles, self.debris):
            if resource is not None:
                resource.close()
        super().close()
