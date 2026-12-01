"""검 판정 면과 같은 Trail·현재 기체와 분리된 공격 잔상의 Pico2D 표현."""

from math import exp, hypot, isfinite
from contextlib import nullcontext
import ctypes as ct
from struct import Struct

from ferrial_drive.rendering.motion_vectors import target_phase
from ferrial_drive.assets.pico_opacity import texture_tint
from .sword_trail_geometry import curved_trail_sections, ribbon_edges, sweep_runs
from ferrial_drive.combat.geometry import Vec2
from .energy_tones import energy_tones

try:
    import numpy as np
    from numba import config, njit
except ModuleNotFoundError as error:
    if error.name not in {"numpy", "numba"}:
        raise
    np = njit = None


def body_wind_tint(settings, ground_color=None):
    color = settings.get("color", "#B8B8B8")
    gray = tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))
    if ground_color is None:
        return gray
    blend = settings.get("ground_color_blend", 0.45)
    if not isfinite(blend) or not 0 <= blend <= 1:
        raise ValueError("검풍의 바닥 색 합성 비율은 0~1이어야 한다.")
    ground = tuple(int(ground_color[i:i + 2], 16) for i in (1, 3, 5))
    return tuple(round(a * (1 - blend) + b * blend) for a, b in zip(gray, ground))


# 베임선 단면의 위치(-1~1)와 알파 비율. 같은 단면을 층마다 다시 쓴다.
CONTACT_BANDS = (-1., -.52, 0., .52, 1.)
CONTACT_BAND_ALPHA = (0., 1., 1., 1., 0.)
# 층별 반폭(기준 폭 9px에서의 px)·불투명도. 앞의 두 층은 일반 합성, 흰 중심은 가산 합성이다.
SLASH_LAYERS = ((25., .34), (11.5, .96), (4.6, 1.))
SLASH_BLEND_LAYERS = 2
# 진행 방향 앞쪽의 이 지점이 가장 굵다.
SLASH_PEAK_ALONG = .62
QUAD_INDICES = (0, 1, 2, 0, 2, 3)
CONTACT_VERTEX_FIELDS = Struct("=ff4B")
if np is not None:
    CONTACT_VERTEX_DTYPE = np.dtype({
        "names": ("x", "y", "red", "green", "blue", "alpha", "u", "v"),
        "formats": ("<f4", "<f4", "u1", "u1", "u1", "u1", "<f4", "<f4"),
        "offsets": (0, 4, 8, 9, 10, 11, 12, 16), "itemsize": 20,
    })


def _fill_slash_strokes(vertices, marks, palettes, layers, bands, band_alpha, segments, camera_x, camera_y,
                        screen_x, screen_y, shake_x, shake_y, zoom):
    """베임선마다 층 수만큼 리본을 채운다. 일반 합성 층을 모두 앞에 두고 가산 층을 뒤에 둔다."""
    columns = len(bands)
    count = len(marks)
    ribbon = (segments + 1) * columns
    for mark_index in range(count):
        start_x, start_y = marks[mark_index, 0], marks[mark_index, 1]
        axis_x, axis_y = marks[mark_index, 2], marks[mark_index, 3]
        erase, width_scale = marks[mark_index, 4], marks[mark_index, 5]
        length = hypot(axis_x, axis_y)
        inverse = 1 / length if length > 1e-9 else 0.
        normal_x, normal_y = -axis_y * inverse, axis_x * inverse
        for layer in range(len(layers)):
            if layer < SLASH_BLEND_LAYERS:
                slot = mark_index * SLASH_BLEND_LAYERS + layer
            else:
                slot = (count * SLASH_BLEND_LAYERS + mark_index * (len(layers) - SLASH_BLEND_LAYERS)
                        + layer - SLASH_BLEND_LAYERS)
            for row in range(segments + 1):
                along = row / segments
                position = erase + (1 - erase) * along
                center_x, center_y = start_x + axis_x * position, start_y + axis_y * position
                if along < SLASH_PEAK_ALONG:
                    remapped = along / SLASH_PEAK_ALONG * .5
                else:
                    remapped = .5 + (along - SLASH_PEAK_ALONG) / (1 - SLASH_PEAK_ALONG) * .5
                taper = max(0., 4 * remapped * (1 - remapped)) ** .85
                side = layers[layer, 0] * width_scale * taper
                for column in range(columns):
                    band = bands[column]
                    vertex = vertices[slot * ribbon + row * columns + column]
                    vertex["x"] = (center_x + normal_x * side * band - camera_x) * zoom + screen_x + shake_x
                    vertex["y"] = (center_y + normal_y * side * band - camera_y) * zoom + screen_y + shake_y
                    vertex["red"] = palettes[layer, 0]
                    vertex["green"] = palettes[layer, 1]
                    vertex["blue"] = palettes[layer, 2]
                    vertex["alpha"] = round(255 * layers[layer, 1] * band_alpha[column])


_compiled_contact_ribbons = (njit(cache=True)(_fill_slash_strokes)
                             if njit is not None and not config.DISABLE_JIT else None)


def _fill_metal_sparks(vertices, rows, vertex_start, time_seconds, camera_x, camera_y,
                       screen_x, screen_y, shake_x, shake_y, zoom):
    for index in range(len(rows)):
        origin_x, origin_y, vx, vy, created, lifetime, base_width, size_scale = rows[index]
        age = time_seconds - created
        progress = age / lifetime
        decay = exp(-5 * age)
        travel = (1 - decay) / 5
        cx = origin_x + vx * travel
        cy = origin_y + vy * travel + 70 * age * age
        tx, ty = vx * decay, vy * decay + 140 * age
        length = hypot(tx, ty)
        if length > 1e-9:
            inverse = 1 / length
            tx, ty = tx * inverse, ty * inverse
        else:
            tx, ty = 1., 0.
        width = base_width * (1 - progress * .6)
        extent = (3 + 13 * (1 - progress)) * size_scale
        red, green, blue = (255, 222, 156) if progress < .4 else (247, 145, 58)
        alpha = round(255 * (1 - progress) ** 1.4)
        points = ((cx - tx * extent, cy - ty * extent),
                  (cx - ty * width, cy + tx * width),
                  (cx + tx * extent * .4, cy + ty * extent * .4),
                  (cx + ty * width, cy - tx * width))
        for corner in range(4):
            vertex = vertices[vertex_start + index * 4 + corner]
            x, y = points[corner]
            vertex["x"] = (x - camera_x) * zoom + screen_x + shake_x
            vertex["y"] = (y - camera_y) * zoom + screen_y + shake_y
            vertex["red"] = red
            vertex["green"] = green
            vertex["blue"] = blue
            vertex["alpha"] = alpha


_compiled_metal_sparks = (njit(cache=True)(_fill_metal_sparks)
                          if njit is not None and not config.DISABLE_JIT else None)


def _fill_contact_indices_numpy(indices, segments, columns, slash_count, spark_count):
    """베임 리본과 불똥 사각형 인덱스를 numpy로 한 번에 채운다."""
    view = np.frombuffer(indices, dtype=np.int32)
    ribbon_vertices = (segments + 1) * columns
    cursor = 0
    if slash_count:
        row = np.arange(segments, dtype=np.int32)[:, None] * columns + np.arange(columns - 1, dtype=np.int32)
        ribbon = (row.reshape(-1, 1) + np.array((0, 1, columns + 1, 0, columns + 1, columns), dtype=np.int32)).ravel()
        bases = np.arange(slash_count, dtype=np.int32)[:, None] * ribbon_vertices
        filled = slash_count * ribbon.size
        view[:filled] = (bases + ribbon).ravel()
        cursor = filled
    if spark_count:
        bases = slash_count * ribbon_vertices + np.arange(spark_count, dtype=np.int32)[:, None] * 4
        view[cursor:cursor + spark_count * len(QUAD_INDICES)] = (
            bases + np.array(QUAD_INDICES, dtype=np.int32)).ravel()


def _fill_contact_indices_python(indices, segments, columns, slash_count, spark_count):
    """numpy 없이 같은 인덱스를 채우는 기준 구현이다."""
    ribbon_vertices = (segments + 1) * columns
    ribbon_indices = segments * (columns - 1) * 6
    slash_vertices = slash_count * ribbon_vertices
    vertex_count = slash_vertices + spark_count * 4
    cursor = 0
    if slash_count:
        ribbon = []
        for row in range(segments):
            for column in range(columns - 1):
                a = row * columns + column
                ribbon.extend((a, a + 1, a + columns + 1, a, a + columns + 1, a + columns))
        for slot in range(slash_count):
            base = slot * ribbon_vertices
            indices[cursor:cursor + ribbon_indices] = [base + i for i in ribbon]
            cursor += ribbon_indices
    for base in range(slash_vertices, vertex_count, 4):
        indices[cursor:cursor + 6] = [base + i for i in QUAD_INDICES]
        cursor += 6


class _SwordContactBuffers:
    def __init__(self):
        self.vertices = self.indices = None
        self.topology = None

    def prepare(self, pico, segments, slash_count, spark_count):
        columns = len(CONTACT_BANDS)
        ribbon_vertices = (segments + 1) * columns
        ribbon_indices = segments * (columns - 1) * 6
        slash_vertices = slash_count * ribbon_vertices
        vertex_count = slash_vertices + spark_count * 4
        index_count = slash_count * ribbon_indices + spark_count * len(QUAD_INDICES)
        if not vertex_count:
            return 0, 0

        capacity = len(self.vertices) if self.vertices is not None else 0
        if vertex_count > capacity:
            self.vertices = (pico.SDL_Vertex * max(vertex_count, 2 * capacity))()
        capacity = len(self.indices) if self.indices is not None else 0
        if index_count > capacity:
            self.indices = (ct.c_int * max(index_count, 2 * capacity))()
        topology = segments, slash_count, spark_count
        if topology != self.topology:
            if np is not None:
                _fill_contact_indices_numpy(self.indices, segments, columns, slash_count, spark_count)
            else:
                _fill_contact_indices_python(self.indices, segments, columns, slash_count, spark_count)
            self.topology = topology
        return vertex_count, index_count


class PicoSwordEffects:
    def __init__(self, renderer, *, trail_backend="cpu", flow_directory=None, generate_missing_flow=False):
        if trail_backend not in ("cpu", "compute"):
            raise ValueError("Trail 백엔드는 cpu 또는 compute다.")
        self.renderer = renderer
        self.flow_texture = None
        self.flow_key = None
        self.flow_directory = flow_directory
        self.generate_missing_flow = generate_missing_flow
        self.trail_backend = trail_backend
        self.last_trail_backend = None
        self.compute_trail = None
        self.compute_unavailable = None
        self.prepared = False
        self.contact_buffers = _SwordContactBuffers()
        self._contact_kernel = _compiled_contact_ribbons
        self._spark_kernel = _compiled_metal_sparks
        self._spark_rows = None

    def prepare_flow(self, settings):
        from ferrial_drive.assets.trail_flow import load_flow_texture

        key = (settings.get("flow_strands", 18), settings.get("flow_softness", 0.018))
        if self.flow_key == key:
            return
        p = self.renderer.pico
        recipe, pixels = load_flow_texture(settings, self.flow_directory,
                                           generate_if_missing=self.generate_missing_flow)
        width,height = recipe['width'],recipe['height']
        texture = p.SDL_CreateTexture(p.renderer, p.SDL_PIXELFORMAT_RGBA32, p.SDL_TEXTUREACCESS_STATIC, width, height)
        if not texture:
            raise RuntimeError("검 Trail 결 텍스처 생성 실패")
        try:
            if p.SDL_UpdateTexture(texture, None, pixels, width * 4) != 0:
                raise RuntimeError("검 Trail 결 텍스처 전송 실패")
            p.SDL_SetTextureBlendMode(texture, p.SDL_BLENDMODE_BLEND)
            p.SDL_SetTextureScaleMode(texture, p.SDL_ScaleModeLinear)
        except BaseException:
            p.SDL_DestroyTexture(texture)
            raise
        self.close()
        self.flow_texture, self.flow_key = texture, key

    def close(self):
        self.prepared = False
        if self.compute_trail is not None:
            self.compute_trail.close()
            self.compute_trail = None
        if self.flow_texture:
            self.renderer.pico.SDL_DestroyTexture(self.flow_texture)
        self.flow_texture = self.flow_key = None
        self.contact_buffers = _SwordContactBuffers()

    def prepare(self,settings):
        """미리 만든 결과 셰이더·버퍼·첫 실제 실행을 로딩에서 준비한다."""
        self.prepare_flow(settings)
        if self.prepared:
            return
        if self._contact_kernel is not None:
            pico = self.renderer.pico
            if (ct.sizeof(pico.SDL_Vertex) != CONTACT_VERTEX_DTYPE.itemsize
                    or pico.SDL_Vertex.position.offset != 0 or pico.SDL_Vertex.color.offset != 8
                    or pico.SDL_Vertex.tex_coord.offset != 12):
                self._contact_kernel = None
                self._spark_kernel = None
            else:
                empty = np.ndarray((0,), dtype=CONTACT_VERTEX_DTYPE, buffer=(pico.SDL_Vertex * 0)())
                self._contact_kernel(empty, np.empty((0, 6)), np.zeros((len(SLASH_LAYERS), 3), dtype=np.uint8),
                                     np.array(SLASH_LAYERS), np.array(CONTACT_BANDS), np.array(CONTACT_BAND_ALPHA),
                                     24, 0., 0., 0., 0., 0., 0., 1.)
                self._spark_kernel(empty, np.empty((0, 8)), 0, 0., 0., 0., 0., 0., 0., 0., 1.)
        if self.trail_backend == "compute" and self.compute_unavailable is None:
            from ferrial_drive.rendering.canvas import renderer_name
            from ferrial_drive.diagnostics.gpu_profile import bind_gl
            pico = self.renderer.pico
            if self.compute_trail is None:
                if renderer_name(pico) != "opengl":
                    self.compute_unavailable = "OpenGL 렌더러가 아니다."
                else:
                    query = bind_gl(pico,"glGetString",ct.c_char_p,[ct.c_uint])
                    version = query(0x1F02).decode().split()[0].split(".")
                    if tuple(map(int,version[:2])) < (4,3):
                        self.compute_unavailable = "OpenGL 4.3 미지원"
            if self.compute_unavailable is None:
                if self.compute_trail is None:
                    from .compute_sword_trail import ComputeSwordTrail
                    self.compute_trail = ComputeSwordTrail(pico)
                try:
                    self.compute_trail.prepare(settings,self.flow_texture)
                except BaseException:
                    self.compute_trail.close()
                    self.compute_trail = None
                    raise
        self.prepared = True

    def draw_trail(self, effects, camera, color):
        if not effects.sections:
            return
        self.prepare(effects.settings)
        if self.trail_backend == "compute" and self.compute_unavailable is None:
            self.compute_trail.render(effects,camera,self.renderer,self.flow_texture,color)
            self.last_trail_backend = "compute"
            return
        self.last_trail_backend = "cpu"
        self.draw_trail_cpu(effects,camera,color)

    def draw_trail_cpu(self, effects, camera, color):
        r = self.renderer
        p = r.pico
        if not effects.sections:
            return
        self.prepare_flow(effects.settings)
        vertices, indices = [], []
        core_vertices, core_indices = [], []
        drawn_thrusts = set()
        sample_seconds = effects.settings.get("sample_seconds", 1 / 240)
        subdivisions = effects.settings.get("trail_render_subdivisions", 3)
        runs = [curved_trail_sections(run, sample_seconds, subdivisions) for run in
                sweep_runs(effects.sections, effects.settings.get("trail_min_sweep_ratio", 0.12))]
        sections = [section for run in runs for section in run]
        starts, ranges = {}, {}
        for run in runs:
            low, high = run[0].created_seconds - sample_seconds, run[-1].created_seconds
            previous = low
            for section in run:
                starts[id(section)] = previous
                ranges[id(section)] = low, high
                previous = section.created_seconds
        for section in reversed(sections):
            profile = effects.profiles[section.energy_level - 1]
            opacity = effects.opacity(section) ** 2
            section_color = getattr(section, "color", None) or profile.get("color", color)
            rgb = tuple(int(section_color[i:i + 2], 16) for i in (1, 3, 5))
            if section.chevron:
                if section.strike_id in drawn_thrusts:
                    continue
                drawn_thrusts.add(section.strike_id)
                next_start = min((row.created_seconds for row in effects.sections
                                  if row.strike_id > section.strike_id), default=None)
                if next_start is not None:
                    opacity *= max(0, 1 - (effects.time_seconds - next_start) /
                                   effects.settings.get("thrust_transition_fade_seconds", 0.08))
                if opacity <= 0:
                    continue
                left, tip, right = section.chevron
                visual_scale = effects.settings.get("thrust_visual_scale", 1)
                left = tip + (left - tip) * visual_scale
                right = tip + (right - tip) * visual_scale
                level_scale = profile["reach_scale"] / effects.profiles[0]["reach_scale"]
                layers = ((vertices, indices, effects.settings.get("thrust_outer_half_width_pixels", 2.5), 0.9),
                          (core_vertices, core_indices, effects.settings.get("thrust_core_half_width_pixels", 0.8), 1))
                for mesh, faces, half_width, alpha_scale in layers:
                    edges = ribbon_edges((left, tip, right), (half_width * level_scale * visual_scale,) * 3)
                    for index in range(2):
                        offset = len(mesh)
                        tail = effects.settings.get("thrust_tail_opacity", 0.8)
                        ua, ub = index / 2, (index + 1) / 2
                        for point, strength, uv in ((edges[index][0], tail if index == 0 else 1, (ua, 0)),
                                                    (edges[index][1], tail if index == 0 else 1, (ua, 1)),
                                                    (edges[index + 1][1], tail if index == 1 else 1, (ub, 1)),
                                                    (edges[index + 1][0], tail if index == 1 else 1, (ub, 0))):
                            x, y = camera.world_to_screen((point.x, point.y))
                            alpha = round(255 * opacity * strength * alpha_scale * profile.get("trail_opacity", 0.3))
                            mesh.append(p.SDL_Vertex(p.SDL_FPoint(x, y), p.SDL_Color(*rgb, alpha), p.SDL_FPoint(*uv)))
                        faces.extend(offset + index for index in (0, 1, 2, 0, 2, 3))
                continue
            offset = len(vertices)
            low, high = ranges[id(section)]
            duration = max(1e-9, high - low)
            ua = max(0, min(1, (starts[id(section)] - low) / duration))
            ub = max(0, min(1, (section.created_seconds - low) / duration))
            inner = effects.settings.get("trail_inner_ratio", 0.62)
            inner_a = section.root_a + (section.tip_a - section.root_a) * inner
            inner_b = section.root_b + (section.tip_b - section.root_b) * inner
            for point, strength, uv in ((inner_a, 1, (ua, 0)), (section.tip_a, 1, (ua, 1)),
                                        (section.tip_b, 1, (ub, 1)), (inner_b, 1, (ub, 0))):
                x, y = camera.world_to_screen((point.x, point.y))
                alpha = round(255 * opacity * profile.get("trail_opacity", 0.3) * strength)
                vertices.append(p.SDL_Vertex(p.SDL_FPoint(x, y), p.SDL_Color(*rgb, alpha), p.SDL_FPoint(*uv)))
            indices.extend(offset + index for index in (0, 1, 2, 0, 2, 3))
        for mesh, faces in ((vertices, indices), (core_vertices, core_indices)):
            if not mesh:
                continue
            points = (p.SDL_Vertex * len(mesh))(*mesh)
            triangles = (ct.c_int * len(faces))(*faces)
            if p.SDL_RenderGeometry(p.renderer, self.flow_texture, points, len(points), triangles, len(triangles)):
                raise RuntimeError("검 Trail 그리기 실패")

    def draw_contacts(self, effects, camera, color="#9DDFEA"):
        """3층 베임선과 속도축을 향한 화면 평면 입자를 일반 합성·가산 합성 두 번으로 그린다."""
        contact = effects.contact_effects
        if contact is None or not (contact.slashes or contact.sparks):
            return
        p = self.renderer.pico
        settings = contact.settings
        segments = settings.get("slash_segments", 24)
        slashes = [mark for mark in contact.slashes if len(mark.points) >= 2]
        buffers = self.contact_buffers
        vertex_count, index_count = buffers.prepare(p, segments, len(slashes) * len(SLASH_LAYERS),
                                                    len(contact.sparks))
        if not vertex_count:
            return
        vertices = buffers.vertices
        vertex_stride = ct.sizeof(p.SDL_Vertex)
        vertex_offset = 0
        camera_x, camera_y = camera.position
        screen_x, screen_y = camera.screen_center
        shake_x, shake_y = camera.feedback_offset_pixels
        zoom = camera.zoom

        def vertex(x, y, red, green, blue, alpha):
            nonlocal vertex_offset
            sx = (x - camera_x) * zoom + screen_x + shake_x
            sy = (y - camera_y) * zoom + screen_y + shake_y
            # SDL_Vertex의 위치와 색상만 갱신한다. 텍스처 좌표는 초기값 0을 사용한다.
            CONTACT_VERTEX_FIELDS.pack_into(vertices, vertex_offset, sx, sy, red, green, blue, alpha)
            vertex_offset += vertex_stride

        if slashes:
            count = len(slashes)
            marks = np.empty((count, 6), dtype=np.float64)
            for index, mark in enumerate(slashes):
                start, end, erase, width_scale = contact.slash_stroke(mark)
                marks[index] = (start.x, start.y, end.x - start.x, end.y - start.y, erase,
                                width_scale * settings["slash_width_pixels"] / 9)
            tones = energy_tones(color)
            palettes = np.array((tones["glow"], tones["body"], tones["core"]), dtype=np.uint8)
            packed = np.ndarray((vertex_count,), dtype=CONTACT_VERTEX_DTYPE, buffer=vertices)
            # 컴파일할 수 없는 환경에서는 같은 함수를 그대로 실행한다.
            fill = self._contact_kernel or _fill_slash_strokes
            fill(packed, marks, palettes, np.array(SLASH_LAYERS), np.array(CONTACT_BANDS),
                 np.array(CONTACT_BAND_ALPHA), segments, camera_x, camera_y,
                 screen_x, screen_y, shake_x, shake_y, zoom)
            vertex_offset = count * len(SLASH_LAYERS) * (segments + 1) * len(CONTACT_BANDS) * vertex_stride
        if self._spark_kernel is not None and contact.sparks:
            count = len(contact.sparks)
            if self._spark_rows is None or len(self._spark_rows) < count:
                capacity = max(count, 2 * len(self._spark_rows) if self._spark_rows is not None else 0)
                self._spark_rows = np.empty((capacity, 8), dtype=np.float64)
            for index, spark in enumerate(contact.sparks):
                self._spark_rows[index] = (spark.origin.x, spark.origin.y, spark.velocity.x, spark.velocity.y,
                                           spark.created_seconds, spark.lifetime_seconds,
                                           spark.width_pixels, spark.size_scale)
            packed = np.ndarray((vertex_count,), dtype=CONTACT_VERTEX_DTYPE, buffer=vertices)
            self._spark_kernel(packed, self._spark_rows[:count], vertex_offset // vertex_stride,
                               contact.time_seconds, camera_x, camera_y,
                               screen_x, screen_y, shake_x, shake_y, zoom)
        else:
            for spark in contact.sparks:
                age = contact.time_seconds - spark.created_seconds
                progress = age / spark.lifetime_seconds
                drag = 5
                # 지수 감속의 적분으로 프레임률과 무관한 이동을 계산한다.
                decay = exp(-drag * age)
                travel = (1 - decay) / drag
                vx, vy = spark.velocity.x, spark.velocity.y
                cx = spark.origin.x + vx * travel
                cy = spark.origin.y + vy * travel + 70 * age * age
                tx, ty = vx * decay, vy * decay + 140 * age
                length = hypot(tx, ty)
                if length > 1e-9:
                    inverse = 1 / length
                    tx, ty = tx * inverse, ty * inverse
                else:
                    tx, ty = 1., 0.
                width = spark.width_pixels * (1 - progress * 0.6)
                extent = (3 + 13 * (1 - progress)) * spark.size_scale
                rgb = (255, 222, 156) if progress < 0.4 else (247, 145, 58)
                alpha = round(255 * (1 - progress) ** 1.4)
                vertex(cx - tx * extent, cy - ty * extent, *rgb, alpha)
                vertex(cx - ty * width, cy + tx * width, *rgb, alpha)
                vertex(cx + tx * extent * .4, cy + ty * extent * .4, *rgb, alpha)
                vertex(cx + ty * width, cy - tx * width, *rgb, alpha)
        blended = len(slashes) * SLASH_BLEND_LAYERS * segments * (len(CONTACT_BANDS) - 1) * 6
        previous = ct.c_int()
        p.SDL_GetRenderDrawBlendMode(p.renderer, ct.byref(previous))
        try:
            for mode, first, count in ((p.SDL_BLENDMODE_BLEND, 0, blended),
                                       (p.SDL_BLENDMODE_ADD, blended, index_count - blended)):
                if not count:
                    continue
                p.SDL_SetRenderDrawBlendMode(p.renderer, mode)
                indices = (ct.c_int * count).from_buffer(buffers.indices, first * ct.sizeof(ct.c_int))
                if p.SDL_RenderGeometry(p.renderer, None, vertices, vertex_count, indices, count):
                    raise RuntimeError("검 베임선·금속 입자 그리기 실패")
        finally:
            p.SDL_SetRenderDrawBlendMode(p.renderer, previous.value)

    def draw_echoes(self, effects, camera, projection, sprite, resources, *, scale, interpolate, easing, pose_sprite=None):
        echoes = effects.echoes
        batch = (pose_sprite.parts.batch_cached((echo.pose_clip_name for echo in echoes), pose_sprite.quality)
                 if len(echoes) > 1 and pose_sprite is not None and pose_sprite.parts_only else nullcontext())
        pending = []
        draw_batch = getattr(pose_sprite, "draw_echo_batch", None)

        def draw_pending():
            if pending and (draw_batch is None or not draw_batch(pending, scale=scale, easing=easing)):
                for name, seconds, x, y, opacity, tint, mix, brightness in pending:
                    pose_sprite.draw_echo(name, seconds, x, y, scale=scale, easing=easing,
                                          opacity=opacity, tint=tint, tint_mix=mix, brightness=brightness)
            pending.clear()

        with batch:
            for echo in echoes:
                remaining = effects.opacity(echo)
                opacity = echo.opacity * remaining ** 1.1
                brightness = 0.16 + 0.84 * remaining
                if not isfinite(opacity) or opacity <= 0:
                    continue
                x, y = camera.world_to_screen(projection.project(echo.position_m))
                if pose_sprite is not None and echo.pose_clip_name is not None:
                    pending.append((echo.pose_clip_name, echo.elapsed_seconds, x, y, opacity,
                                    echo.tint, echo.tint_mix, brightness))
                    continue
                draw_pending()
                resource = resources[echo.clip_name]
                if sprite is not None and interpolate:
                    sprite.draw(echo.clip_name, echo.elapsed_seconds, x, y, scale=scale,
                                opacity=opacity, easing=easing, blur=False, tint=echo.tint, tint_mix=echo.tint_mix, brightness=brightness)
                else:
                    clip = resource.clips[echo.clip_name]
                    duration = clip.duration_ms / 1000
                    phase = target_phase(min(1, echo.elapsed_seconds / duration), easing=easing)
                    frame = min(int(phase * len(clip.frames)), len(clip.frames) - 1)
                    if sprite is not None and hasattr(sprite, "draw_frame"):
                        sprite.draw_frame(echo.clip_name, frame, x, y, scale=scale, opacity=opacity,
                                          tint=echo.tint, tint_mix=echo.tint_mix, brightness=brightness)
                    else:
                        with resource.opacity(opacity), texture_tint(self.renderer.pico, resource.textures.values(),
                                                                   echo.tint, echo.tint_mix, brightness):
                            resource.draw(echo.clip_name, frame, x, self.renderer.pico.get_canvas_height() - y,
                                          scale=scale, part_visibility={"shadow": False})
            draw_pending()

    def draw_body_wind(self, effects, camera, *, ground_color=None):
        """몸을 감아 도는 고정 반경의 짧은 궤적. 방사형 채움이나 팽창은 사용하지 않는다."""
        if not effects.body_winds:
            return
        self.prepare_flow(effects.settings)
        p = self.renderer.pico
        vertices, indices = [], []
        settings = effects.settings.get("body_wind", {})
        for wind in effects.body_winds:
            alpha = settings.get("opacity", 0.28)
            width = wind.band_width_pixels / wind.radius_pixels
            # 판정의 내부를 채우지 않고 같은 외주를 따라 힘이 감겨 흐르는 얇은 띠만 그린다.
            for index, (first, second) in enumerate(zip(wind.arc, wind.arc[1:])):
                u1, u2 = index / (len(wind.arc) - 1), (index + 1) / (len(wind.arc) - 1)
                offset = len(vertices)
                for edge, fraction, u in ((first, 1 - width, u1), (first, 1, u1),
                                          (second, 1, u2), (second, 1 - width, u2)):
                    point = wind.center + (edge - wind.center) * fraction
                    sampled = ground_color((point.x, point.y)) if ground_color else None
                    rgb = body_wind_tint(settings, sampled)
                    x, y = camera.world_to_screen((point.x, point.y))
                    uv = (u, (fraction - (1 - width)) / width)
                    vertices.append(p.SDL_Vertex(p.SDL_FPoint(x, y), p.SDL_Color(*rgb, round(255 * alpha)), p.SDL_FPoint(*uv)))
                indices.extend(offset + i for i in (0, 1, 2, 0, 2, 3))
        if vertices:
            mesh = (p.SDL_Vertex * len(vertices))(*vertices)
            faces = (ct.c_int * len(indices))(*indices)
            if p.SDL_RenderGeometry(p.renderer, self.flow_texture, mesh, len(mesh), faces, len(faces)):
                raise RuntimeError("몸 주변 검풍 그리기 실패")
