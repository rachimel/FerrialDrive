"""피격 충격파를 방향성 메시와 총탄용 원형 마스크로 일괄 표시한다."""

from ctypes import memmove, c_float, c_int, byref
from math import atan2, cos, hypot, sin, sqrt

from .canvas import renderer_name
from .gl_pass import SdlOpenGLPass
from .hud_batch import QUAD as QUAD_VERTICES
from .pico_energy_particles import PicoEnergyParticles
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

# 검은 독립된 같은 파편을 반복한다. 좌우 끝과 솟은 능선, 얇은 뒷면을 가진 단면 하나.
BLADE_MAIN_COUNT = 13
BLADE_COPIES = BLADE_MAIN_COUNT + 7
BLADE_FRONT_SPAN = .42
BLADE_FRONT_ADVANCE = .35
# 길이 방향 단면마다 폭을 정하고, 양쪽 얇은 가장자리에서만 알파를 낮춘다.
# 단면을 따라 명도가 한 번만 정점을 지나게 해 능선 양쪽을 연속적으로 잇는다.
BLADE_RAILS = ((-1., .18, 0.), (-.90, .26, .10), (-.79, .43, .42),
               (-.67, .66, .80), (-.45, .86, .97), (-.20, .98, 1.),
               (.04, .96, 1.), (.27, .78, .97), (.50, .55, .89),
               (.72, .35, .65), (.86, .24, .30), (1., .16, 0.))
BLADE_GLINT_RAIL = 8
# 뒤쪽 윤곽은 긴 꼬리와 짧은 갈래 사이를 깊게 파낸다.
BLADE_TAIL = (.03, -.17, -.45, -.58, -.39, -.20, .02, -.06, -.34, -.12, -.01, .08)
BLADE_MESH = tuple(
    (offset + rail * half_width, coverage * end_alpha, depth + tail * taper, tone)
    for depth, offset, half_width, end_alpha, taper in (
        (-.12, .17, .38, .06, 1.), (-.06, .14, .40, .85, .70),
        (.05, .045, .43, 1., .25), (.17, -.075, .36, 1., 0.),
        (.30, -.10, .21, .99, 0.), (.42, -.20, .23, .99, 0.),
        (.64, -.26, .15, .97, 0.), (.86, -.27, .07, .88, 0.),
        (1.05, -.22, 0., .32, 0.))
    for (rail, tone, coverage), tail in zip(BLADE_RAILS, BLADE_TAIL)
)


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
    float ease = 1.0 - pow(1.0 - t, 3.0);
    float spread = geometry.z * (blade ? mix(.48, 1.0, ease) : mix(.15, 1.0, ease));
    float width = appearance.y * (blade ? (1.0 - .42*t) : (1.0 - .6*t));
    vec2 attack = vec2(geometry.w, appearance.w);
    vec2 lateral = vec2(-attack.y, attack.x);
    float depth = color.w * ease + spread * samplePoint.y + width * samplePoint.z;
    float across = spread * samplePoint.x;
    float shadeLoss = 0.0;
    if (blade) {
        int piece = gl_InstanceID % copies;
        bool front = piece >= __MAIN_COUNT__;
        int rowIndex = front ? piece - __MAIN_COUNT__ : piece;
        int rowCount = front ? copies - __MAIN_COUNT__ : __MAIN_COUNT__;
        float rowSpread = spread * (front ? __FRONT_SPAN__ : 1.0);
        float side = 2.0 * float(rowIndex) / float(rowCount - 1) - 1.0;
        float wing = max(0.0, (abs(side) - .45) / .55);
        float pitch = 2.0 * rowSpread / float(rowCount);
        float variation = float((piece * 7 + 1) % 5) * .08;
        float height = width * (.85 + variation - .25 * abs(side));
        float rise = samplePoint.z * height;
        float lean = side * (.55 + .55 * ease);
        across = side * (rowSpread - pitch * .5) + samplePoint.x * pitch * (.83 - .16 * ease) + lean * rise;
        depth = color.w * ease + rowSpread * .10 * wing * wing * (2.0 - wing) + rise;
        if (front) depth += width * __FRONT_ADVANCE__;
        shadeLoss = .27 * t + .10 * abs(side) * ease;
        if (edge == __GLINT_RAIL__) {
            float center = -.81 + 2.75*t - .05*float((piece * 3) % 4);
            float glint = max(0.0, 1.0 - abs(samplePoint.z - center) / .38);
            shadeLoss -= .23 * glint;
        }
    }
    vec2 point = geometry.xy + lateral * across + attack * depth;
    vec2 screen = cameraTransform.xy + point * cameraTransform.z;
    screen = transform.xy + screen * transform.zw;
    vec2 ndc = screen / outputSize;
    gl_Position = vec4(ndc.x * 2.0 - 1.0, (1.0 - ndc.y * 2.0) * targetFlip, 0.0, 1.0);
    float white = blade ? min(1.0, samplePoint.w - shadeLoss) : (1.0 - t) * .35;
    float alpha = blade ? samplePoint.y * (1.0 - smoothstep(.32, 1.0, t)) : samplePoint.w * pow(1.0-t, 1.5);
    vec3 shade = white < 0.0 ? color.rgb * (1.0 + white) : mix(color.rgb, vec3(1.0), white);
    ink = vec4(shade, appearance.z * alpha);
}
'''


def mesh_shader(mesh, blade):
    rows = ", ".join("vec4(" + ", ".join(f"{v:.6f}" for v in row) + ")" for row in mesh)
    return VERTEX_SHADER.replace(b"__MAIN_COUNT__", str(BLADE_MAIN_COUNT).encode("ascii")).replace(
        b"__FRONT_SPAN__", str(BLADE_FRONT_SPAN).encode("ascii")).replace(
        b"__FRONT_ADVANCE__", str(BLADE_FRONT_ADVANCE).encode("ascii")).replace(b"__GLINT_RAIL__", str(BLADE_GLINT_RAIL).encode("ascii")).replace(
        b"__RAILS__", str(len(BLADE_RAILS) if blade else 3).encode("ascii")).replace(
        b"__COPIES__", str(BLADE_COPIES if blade else 1).encode("ascii")).replace(
        b"__PROFILE__", rows.encode("ascii")).replace(
        b"__BLADE__", b"true" if blade else b"false")


FRAGMENT_SHADER = b'''#version 330 core
in vec4 ink;
out vec4 result;
void main() { result = ink; }
'''


class ShockwaveInstances(PrimitiveInstances):
    def __init__(self, pico, mesh, blade):
        rails = len(BLADE_RAILS) if blade else 3
        self.vertex_count = (len(mesh) // rails - 1) * (rails - 1) * 6
        self.blade = blade
        self.texture = self.capacity = 0
        SdlOpenGLPass.__init__(self, pico, vertex_shader=mesh_shader(mesh, blade), fragment_shader=FRAGMENT_SHADER,
                               extra_uniforms=("instances", "transform", "cameraTransform"))

    def draw(self, camera, data, count, capacity):
        with self.batch():
            self.glUniform4f(self.uniforms["cameraTransform"], *camera.world_to_screen((0, 0)), camera.zoom, 0)
            self.glBlendFuncSeparate(0x0302, 0x0303 if self.blade else 1, 0, 1)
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
                        instances_per_row=BLADE_COPIES if self.blade else 1)


class _WaveBatch:
    def __init__(self, renderer, blade=False):
        self.blade = blade
        self.mesh = BLADE_MESH if blade else SOFT_MESH
        self.rails = len(BLADE_RAILS) if blade else 3
        self.segments = len(self.mesh) // self.rails - 1
        self.index_count = self.segments * (self.rails - 1) * 6
        self.copies = BLADE_COPIES if blade else 1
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
            ease = 1 - (1 - t) ** 3
            travel = wave.forward_travel_pixels * ease
            start = .48 if self.blade else .15
            radius = wave.radius_pixels * (start + (1 - start) * ease)
            thickness = wave.thickness_pixels * (1 - (.42 if self.blade else .6) * t)
            fade = max(0., (t - .32) / .68)
            opacity = wave.opacity * (1 - fade * fade * (3 - 2 * fade) if self.blade else (1 - t) ** 1.5)
            rgb = self.renderer.rgba(wave.color)[:3]
            dx, dy = wave.direction
            for piece in range(self.copies):
                center, base_depth, span, height, lean = 0., travel, radius, thickness, 0.
                tones = ((1 - t) * .35,)
                if self.blade:
                    front = piece >= BLADE_MAIN_COUNT
                    row_index = piece - BLADE_MAIN_COUNT if front else piece
                    row_count = self.copies - BLADE_MAIN_COUNT if front else BLADE_MAIN_COUNT
                    row_radius = radius * BLADE_FRONT_SPAN if front else radius
                    side = 2 * row_index / (row_count - 1) - 1
                    wing = max(0., (abs(side) - .45) / .55)
                    pitch = 2 * row_radius / row_count
                    center = side * (row_radius - pitch * .5)
                    base_depth += row_radius * .10 * wing * wing * (2 - wing)
                    if front:
                        base_depth += thickness * BLADE_FRONT_ADVANCE
                    span = pitch * (.83 - .16 * ease)
                    height *= .85 + ((piece * 7 + 1) % 5) * .08 - .25 * abs(side)
                    lean = side * (.55 + .55 * ease)
                    tones = tuple(tone - .27 * t - .10 * abs(side) * ease for _, tone, _ in BLADE_RAILS)
                    glint_center = -.81 + 2.75 * t - .05 * ((piece * 3) % 4)
                palette = [tuple(round(c * (1 + tone) if tone < 0 else c + (255 - c) * tone) for c in rgb)
                           for tone in tones]
                start_index = (index * self.copies + piece) * len(self.mesh)
                for vertex, (along, bend_or_coverage, width, intensity) in enumerate(self.mesh):
                    position, color = self.views[start_index + vertex]
                    rise = height * width
                    depth = base_depth + rise if self.blade else base_depth + radius * bend_or_coverage + rise
                    lateral = center + span * along + lean * rise
                    position.x = (wave.origin[0] - dy * lateral + dx * depth) * zoom + screen[0]
                    position.y = (wave.origin[1] + dx * lateral + dy * depth) * zoom + screen[1]
                    edge = vertex % self.rails if self.blade else 0
                    shade = palette[edge]
                    if self.blade and edge == BLADE_GLINT_RAIL:
                        glint = max(0., 1. - abs(width - glint_center) / .38)
                        white = min(1., tones[edge] + .23 * glint)
                        shade = tuple(round(c + (255 - c) * white) for c in rgb)
                    color.r, color.g, color.b = shade
                    color.a = round(255 * opacity * (bend_or_coverage if self.blade else intensity))
        previous = c_int()
        p.SDL_GetRenderDrawBlendMode(p.renderer, byref(previous))
        p.SDL_SetRenderDrawBlendMode(p.renderer, p.SDL_BLENDMODE_BLEND if self.blade else p.SDL_BLENDMODE_ADD)
        try:
            if p.SDL_RenderGeometry(p.renderer, None, self.vertices, len(waves) * self.copies * len(self.mesh),
                                     self.indices, len(waves) * self.copies * self.index_count):
                raise RuntimeError("피격 충격파 표시 실패")
        finally:
            p.SDL_SetRenderDrawBlendMode(p.renderer, previous.value)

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
        self.energy_particles = self.sword = self.gun = None
        try:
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

    def close(self):
        for resource in (self.gun, self.sword, self.energy_particles):
            if resource is not None:
                resource.close()
        super().close()
