"""연기 제어점을 Compute Shader에서 표시용 띠 단면으로 변환한다."""

from array import array
from contextlib import contextmanager
import ctypes as ct
from math import ceil, floor, hypot

from ferrial_drive.diagnostics.gpu_profile import bind_gl
from .gl_pass import SdlOpenGLPass
from .gl_program import COMPUTE_STAGE, ShaderProgram


SSBO = 0x90D2
SSBO_BINDING = 0x90D3
SSBO_START = 0x90D4
SSBO_SIZE = 0x90D5
SSBO_BARRIER = 0x2000
SEGMENT_BYTES = 48

SEGMENT_LAYOUT = b"""
struct Segment {
    vec4 start_edges;
    vec4 end_edges;
    vec4 uv_opacity;
};
"""

# 궤적별로 법선 부호를 이어 받아 띠의 방향을 유지한다. 남는 슬롯은 퇴화 삼각형으로 채운다.
COMPUTE_SHADER = b"""#version 430
""" + SEGMENT_LAYOUT + b"""
layout(local_size_x=1) in;
layout(std430, binding=0) readonly buffer Points { vec4 points[]; };
layout(std430, binding=1) readonly buffer Trails { uvec4 trails[]; };
layout(std430, binding=2) writeonly buffer Segments { Segment segments[]; };
uniform vec2 camera_offset;
uniform float camera_zoom;
uniform float lifetime_seconds;
uniform float repeat_pixels;

float age_fraction(vec4 point) {
    return clamp(point.z / lifetime_seconds, 0.0, 1.0);
}

vec2 center_at(uint index) {
    vec4 point = points[index];
    return point.xy - vec2(0.0, 12.0 * age_fraction(point));
}

vec4 section_at(uint index, uint first, uint last, inout vec2 normal) {
    uint previous = index == first ? first : index - 1u;
    vec2 tangent = center_at(min(index + 1u, last)) - center_at(previous);
    float magnitude = length(tangent);
    if (magnitude * camera_zoom > 1e-9) {
        vec2 candidate = vec2(-tangent.y, tangent.x) / magnitude;
        normal = dot(normal, candidate) < 0.0 && index != first ? -candidate : candidate;
    }
    vec2 center = center_at(index) * camera_zoom + camera_offset;
    vec2 edge = normal * ((4.0 + 32.0 * pow(age_fraction(points[index]), 0.62)) * camera_zoom);
    return vec4(center - edge, center + edge);
}

float mirrored_u(float phase) {
    return 1.0 - abs(mod(phase, 2.0) - 1.0);
}

float opacity_at(uint index) {
    vec4 point = points[index];
    return 0.92 * pow(1.0 - age_fraction(point), 1.45) * smoothstep(0.0, 48.0, point.w);
}

void main() {
    uvec4 trail = trails[gl_WorkGroupID.x];
    uint first = trail.x;
    uint last = first + trail.y - 1u;
    uint out_index = trail.z;
    uint out_end = trail.z + trail.w;
    vec2 normal = vec2(0.0, 1.0);
    vec4 before = section_at(first, first, last, normal);
    float phase_before = points[first].w / repeat_pixels;
    float opacity_before = opacity_at(first);
    for (uint index = first + 1u; index <= last; ++index) {
        vec4 after = section_at(index, first, last, normal);
        float phase_after = points[index].w / repeat_pixels;
        float opacity_after = opacity_at(index);
        vec4 edge = before;
        float u = mirrored_u(phase_before);
        float opacity = opacity_before;
        for (int turn = int(floor(phase_before)) + 1; turn < int(ceil(phase_after)); ++turn) {
            float t = (float(turn) - phase_before) / (phase_after - phase_before);
            vec4 split = mix(before, after, t);
            float split_u = float(turn & 1);
            float split_opacity = mix(opacity_before, opacity_after, t);
            segments[out_index++] = Segment(edge, split, vec4(u, split_u, opacity, split_opacity));
            edge = split;
            u = split_u;
            opacity = split_opacity;
        }
        segments[out_index++] = Segment(edge, after, vec4(u, mirrored_u(phase_after), opacity, opacity_after));
        before = after;
        phase_before = phase_after;
        opacity_before = opacity_after;
    }
    for (; out_index < out_end; ++out_index) {
        segments[out_index] = Segment(vec4(0.0), vec4(0.0), vec4(0.0));
    }
}
"""

VERTEX_SHADER = b"""#version 430
""" + SEGMENT_LAYOUT + b"""
layout(std430, binding=2) readonly buffer Segments { Segment segments[]; };
uniform vec2 outputSize;
uniform float targetFlip;
uniform vec2 render_scale;
out vec2 uv;
out float opacity;

const float across[5] = float[5](0.0, 0.23, 0.5, 0.77, 1.0);
const float coverage[5] = float[5](0.0, 0.63, 1.0, 0.63, 0.0);
const int rows[6] = int[6](0, 0, 1, 0, 1, 1);
const int columns[6] = int[6](0, 1, 1, 0, 1, 0);

void main() {
    Segment segment = segments[gl_InstanceID];
    int corner = gl_VertexID % 6;
    int column = gl_VertexID / 6 + columns[corner];
    int row = rows[corner];
    vec4 edges = row == 0 ? segment.start_edges : segment.end_edges;
    vec2 point = mix(edges.xy, edges.zw, across[column]) * render_scale / outputSize;
    gl_Position = vec4(point.x * 2.0 - 1.0, (1.0 - point.y * 2.0) * targetFlip, 0.0, 1.0);
    uv = vec2(segment.uv_opacity[row], across[column]);
    opacity = roundEven(coverage[column] * segment.uv_opacity[row + 2] * 255.0) / 255.0;
}
"""

FRAGMENT_SHADER = b"""#version 430
uniform sampler2D artwork;
uniform vec2 texture_scale;
uniform bool textured;
in vec2 uv;
in float opacity;
out vec4 result;
void main() {
    vec4 ink = vec4(vec3(239.0, 237.0, 232.0) / 255.0, opacity);
    result = textured ? ink * texture(artwork, uv * texture_scale) : ink;
}
"""


def smoke_inputs(trails, heads, repeat_pixels):
    """원본 점과 각 궤적이 쓸 출력 범위만 전송한다."""
    points, ranges = array("f"), array("I")
    segment_count = 0
    for trail_id, trail in trails.items():
        if not trail:
            continue
        head = heads.get(trail_id)
        last = trail[-1]
        head_distance = (hypot(head.x - last.position.x, head.y - last.position.y)
                         if head is not None else 0.0)
        has_head = head_distance > .1
        count = len(trail) + has_head
        if count < 2:
            continue
        start = len(points) // 4
        for point in trail:
            points.extend((point.position.x, point.position.y, point.age_seconds, point.distance_pixels))
        if has_head:
            points.extend((head.x, head.y, 0.0, last.distance_pixels + head_distance))
        first_phase = points[start * 4 + 3] / repeat_pixels
        last_phase = points[-1] / repeat_pixels
        # 양 끝의 GPU 나눗셈 반올림을 포함해 내부 UV 반전점의 상한을 예약한다.
        slots = count - 1 + ceil(last_phase) - floor(first_phase) + 1
        ranges.extend((start, count, segment_count, slots))
        segment_count += slots
    return points, ranges, segment_count


class ComputeMissileSmoke(SdlOpenGLPass):
    def __init__(self, pico, *, lifetime_seconds, repeat_pixels):
        self.compute_shader = None
        self.buffers = (ct.c_uint * 3)()
        self.capacities = [0, 0, 0]
        self.lifetime_seconds = lifetime_seconds
        self.repeat_pixels = repeat_pixels
        super().__init__(pico, vertex_shader=VERTEX_SHADER, fragment_shader=FRAGMENT_SHADER,
                         extra_uniforms=("render_scale", "artwork", "texture_scale", "textured"))
        try:
            self.compute_shader = ShaderProgram(
                pico, ((COMPUTE_STAGE, COMPUTE_SHADER),),
                ("camera_offset", "camera_zoom", "lifetime_seconds", "repeat_pixels"),
            )
            self.glGenBuffers(len(self.buffers), self.buffers)
        except BaseException:
            self.close()
            raise

    def _bind_functions(self):
        super()._bind_functions()
        uint, integer, ptr = ct.c_uint, ct.c_int, ct.c_void_p
        size = ct.c_ssize_t
        signatures = {
            "glGenBuffers": [integer, ptr], "glDeleteBuffers": [integer, ptr],
            "glBindBuffer": [uint, uint], "glBindBufferBase": [uint, uint, uint],
            "glBindBufferRange": [uint, uint, uint, size, size],
            "glBufferData": [uint, size, ptr, uint], "glBufferSubData": [uint, size, size, ptr],
            "glGetIntegeri_v": [uint, uint, ptr], "glGetInteger64i_v": [uint, uint, ptr],
            "glDispatchCompute": [uint, uint, uint], "glMemoryBarrier": [uint],
            "glDrawArraysInstanced": [uint, integer, integer, integer],
        }
        for name, arguments in signatures.items():
            setattr(self, name, bind_gl(self.pico, name, None, arguments))

    @contextmanager
    def _buffer_state(self):
        generic = self.integer(SSBO_BINDING)
        previous = []
        name, offset, size = ct.c_int(), ct.c_int64(), ct.c_int64()
        for slot in range(len(self.buffers)):
            self.glGetIntegeri_v(SSBO_BINDING, slot, ct.byref(name))
            if name.value:
                self.glGetInteger64i_v(SSBO_START, slot, ct.byref(offset))
                self.glGetInteger64i_v(SSBO_SIZE, slot, ct.byref(size))
                previous.append((name.value, offset.value, size.value))
            else:
                previous.append((0, 0, 0))
        try:
            for slot, buffer in enumerate(self.buffers):
                self.glBindBufferBase(SSBO, slot, buffer)
            yield
        finally:
            for slot, (name, offset, size) in enumerate(previous):
                if name and size:
                    self.glBindBufferRange(SSBO, slot, name, offset, size)
                else:
                    self.glBindBufferBase(SSBO, slot, name)
            self.glBindBuffer(SSBO, generic)

    def _reserve(self, slot, size):
        self.glBindBuffer(SSBO, self.buffers[slot])
        if size > self.capacities[slot]:
            capacity = max(256, 1 << (size - 1).bit_length())
            self.glBufferData(SSBO, capacity, None, 0x88E8 if slot < 2 else 0x88EA)
            self.capacities[slot] = capacity

    def prepare(self, texture):
        """일반 6발 분량을 예약하고 로딩 중 실제 셰이더를 한 번 실행한다."""
        with self.batch(), self._buffer_state():
            for slot, size in enumerate((6 * 80 * 16, 6 * 16, 6 * 128 * SEGMENT_BYTES)):
                self._reserve(slot, size)
            points = array("f", (-32, -32, 0, 0, -32, -32, 0, 0))
            ranges = array("I", (0, 2, 0, 2))
            self._generate(points, ranges, 2, (0, 0), 1.0)
            self._draw_generated(2, texture)

    def render(self, trails, heads, camera, texture, renderer):
        points, ranges, segments = smoke_inputs(trails, heads, self.repeat_pixels)
        if not segments:
            return
        renderer.flush_batch()
        with self.batch(), self._buffer_state():
            self._generate(points, ranges, segments, camera.world_to_screen((0, 0)), camera.zoom)
            self._draw_generated(segments, texture)

    def _generate(self, points, ranges, segment_count, camera_offset, zoom):
        for slot, values in enumerate((points, ranges)):
            address, count = values.buffer_info()
            size = count * values.itemsize
            self._reserve(slot, size)
            self.glBufferSubData(SSBO, 0, size, ct.c_void_p(address))
        self._reserve(2, segment_count * SEGMENT_BYTES)
        program = self.compute_shader
        self.glUseProgram(program.handle)
        self.glUniform2f(program.uniforms["camera_offset"], *camera_offset)
        self.glUniform1f(program.uniforms["camera_zoom"], zoom)
        self.glUniform1f(program.uniforms["lifetime_seconds"], self.lifetime_seconds)
        self.glUniform1f(program.uniforms["repeat_pixels"], self.repeat_pixels)
        self.glDispatchCompute(len(ranges) // 4, 1, 1)
        self.glMemoryBarrier(SSBO_BARRIER)

    def _draw_generated(self, segment_count, texture):
        x, y, width, height = self.viewport
        if not width or not height:
            return
        p = self.pico
        sx, sy = ct.c_float(), ct.c_float()
        p.SDL_RenderGetScale(p.renderer, ct.byref(sx), ct.byref(sy))
        viewport_y = self.output_size[1] - y - height if self.target_flip > 0 else y
        self.glViewport(x, viewport_y, width, height)
        self.glUseProgram(self.program)
        self.glUniform2f(self.uniforms["outputSize"], width, height)
        self.glUniform2f(self.uniforms["render_scale"], sx.value, sy.value)
        self.glUniform1i(self.uniforms["artwork"], 0)
        self.glUniform1i(self.uniforms["textured"], bool(texture))
        tex_width, tex_height = ct.c_float(1.0), ct.c_float(1.0)
        legacy = getattr(self.pico, "fdrive_native_gl", None) is None
        texture_enabled = self.glIsEnabled(0x0DE1) if legacy else False
        bound = False
        try:
            if texture:
                if p.SDL_GL_BindTexture(texture, ct.byref(tex_width), ct.byref(tex_height)):
                    raise RuntimeError("미사일 연기 텍스처 OpenGL 연결 실패")
                bound = True
            self.glUniform2f(self.uniforms["texture_scale"], tex_width.value, tex_height.value)
            self.glDrawArraysInstanced(0x0004, 0, 24, segment_count)
            # 다음 프레임의 Compute 쓰기보다 이 그리기의 SSBO 읽기가 먼저 끝나야 한다.
            self.glMemoryBarrier(SSBO_BARRIER)
        finally:
            if bound:
                p.SDL_GL_UnbindTexture(texture)
            if texture and legacy:
                (self.glEnable if texture_enabled else self.glDisable)(0x0DE1)

    def close(self):
        if any(self.buffers):
            self.glDeleteBuffers(len(self.buffers), self.buffers)
            self.buffers[:] = (0,) * len(self.buffers)
        if self.compute_shader is not None:
            self.compute_shader.close()
            self.compute_shader = None
        super().close()
