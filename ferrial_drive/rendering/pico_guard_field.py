"""자동 가드의 육각 구형 막과 관통 입자. 상태는 combat/guard_field.py가 소유한다."""

import ctypes as ct
from itertools import combinations

import numpy as np

from ferrial_drive.combat.guard_field import MAX_HOLES
from ferrial_drive.diagnostics.gpu_profile import bind_gl

from .canvas import renderer_name
from .gl_pass import SdlOpenGLPass

PATTERN_SIZE = 512
CELL_FREQUENCY = 4
# 구의 반지름 대비 그리는 사각형의 반폭. 지면 빛과 바깥 번짐이 들어간다.
QUAD_EXTENT = 1.9
# 입자 수: 약타, 강타, 돌파
PARTICLE_COUNTS = (46, 96, 260)
SCREEN_BLEND = 1, 0x0301, 0, 1  # 결과 = 원본 + 대상 × (1 - 원본)


def geodesic(frequency):
    """정이십면체를 나눈 구면 점. 이 점들의 보로노이 경계가 육각 칸이 된다."""
    g = (1 + 5 ** .5) / 2
    corners = []
    for a in (-1, 1):
        for b in (-g, g):
            corners += [(0, a, b), (a, b, 0), (b, 0, a)]
    corners = np.array(corners, float)
    shortest = min(np.linalg.norm(p - q) for p, q in combinations(corners, 2))
    points = {}
    for trio in combinations(range(12), 3):
        if any(np.linalg.norm(corners[i] - corners[j]) > shortest * 1.01 for i, j in combinations(trio, 2)):
            continue
        a, b, c = corners[list(trio)]
        for i in range(frequency + 1):
            for j in range(frequency + 1 - i):
                p = (a * (frequency - i - j) + b * i + c * j) / frequency
                p = p / np.linalg.norm(p)
                points[tuple(np.round(p, 5))] = p
    return np.array(list(points.values()))


def hex_pattern(size=PATTERN_SIZE):
    """팔면체 전개 좌표의 RGBA. R은 칸 경계, G는 칸마다 다른 점멸 위상이다."""
    axis = (np.arange(size) + .5) / size * 2 - 1
    x, y = np.meshgrid(axis, axis)
    z = 1 - np.abs(x) - np.abs(y)
    folded = z < 0
    x, y = (np.where(folded, (1 - np.abs(y)) * np.where(x >= 0, 1, -1), x),
            np.where(folded, (1 - np.abs(x)) * np.where(y >= 0, 1, -1), y))
    p = np.stack((x, y, z), axis=-1).reshape(-1, 3)
    p /= np.linalg.norm(p, axis=1, keepdims=True)
    # 칸의 극점이 정면 가운데에 오지 않게 기울인다.
    a, b = .42, .31
    tilt = np.array(((1, 0, 0), (0, np.cos(a), -np.sin(a)), (0, np.sin(a), np.cos(a)))) @ np.array(
        ((np.cos(b), -np.sin(b), 0), (np.sin(b), np.cos(b), 0), (0, 0, 1)))
    points = geodesic(CELL_FREQUENCY)
    line = np.empty(len(p))
    cell = np.empty(len(p), int)
    for start in range(0, len(p), 32768):
        dot = (p[start:start + 32768] @ tilt.T @ points.T).astype(np.float32)
        nearest = np.argpartition(-dot, 1, axis=1)[:, :2]
        angle = np.arccos(np.clip(np.take_along_axis(dot, nearest, axis=1), -1, 1))
        line[start:start + 32768] = np.exp(-(np.abs(angle[:, 0] - angle[:, 1]) / .017) ** 2)
        cell[start:start + 32768] = nearest[np.arange(len(angle)), np.argmin(angle, axis=1)]
    pixels = np.zeros((size, size, 4), np.uint8)
    pixels[..., 0] = np.round(line.reshape(size, size) * 255)
    pixels[..., 1] = np.mod(cell * 97 + 31, 256).reshape(size, size)
    pixels[..., 3] = 255
    return pixels


COMMON = """
uniform vec2 outputSize;
uniform float targetFlip;
uniform vec4 screenTransform;
uniform vec4 sphere;   // 중심 x, y, 반지름(캔버스 픽셀), 시간(초)
vec4 clipPosition(vec2 canvas) {
    vec2 ndc = (screenTransform.xy + canvas * screenTransform.zw) / outputSize;
    return vec4(2.*ndc.x-1., (1.-2.*ndc.y)*targetFlip, 0., 1.);
}
"""

FIELD_VERTEX = ("""#version 330 core
""" + COMMON + """
out vec2 unit;
void main() {
    vec2 corner = vec2(gl_VertexID & 1, gl_VertexID / 2) * 2. - 1.;
    unit = corner * EXTENT;
    gl_Position = clipPosition(sphere.xy + unit * sphere.z);
}
""").replace("EXTENT", str(QUAD_EXTENT)).encode("ascii", "ignore")

FIELD_FRAGMENT = ("""#version 330 core
uniform sampler2D pattern;
uniform vec4 sphere;
uniform vec4 aims[HOLES];    // 접점 방향 xyz, 구멍 반각
uniform vec4 states[HOLES];  // 나이(초), 세기, 눌림, 돌파 여부
uniform int holeCount;
uniform float visibility;
in vec2 unit;
out vec4 result;
const vec3 FILM = vec3(.157, .463, .769);
const vec3 RIM = vec3(.408, .816, 1.);
const vec3 LIP = vec3(.933, .992, 1.);
const vec3 HOT = vec3(1., .659, .361);
float sq(float v) { return v * v; }
float gauss(float v) { return exp(-v * v); }
float big(vec4 state) { return state.w > .5 ? 1.7 : mix(.7, 1.15, state.y); }
vec2 octahedral(vec3 p) {
    p /= abs(p.x) + abs(p.y) + abs(p.z);
    vec2 q = p.xy;
    if (p.z < 0.) q = (1. - abs(p.yx)) * vec2(p.x >= 0. ? 1. : -1., p.y >= 0. ? 1. : -1.);
    return q * .5 + .5;
}
void main() {
    float time = sphere.w;
    vec2 n = unit;
    for (int i = 0; i < holeCount; i++) {
        vec2 point = aims[i].xy;
        vec2 way = -normalize(point + vec2(1e-5, 0.));
        float hole = aims[i].w;
        vec2 away = unit - point + way * .0755;
        float reach = exp(-dot(away, away) / (2. * sq(.104 + .32 * hole)));
        n -= way * (.085 + .283 * min(hole, .5)) * states[i].z * reach;
    }
    float squared = dot(n, n);
    float radius = sqrt(squared);
    float depth = sqrt(max(0., 1. - squared));
    float cover = clamp((1. - radius) * sphere.z / 1.6, 0., 1.);
    vec3 total = vec3(0.);
    if (cover > 0.) for (int s = 0; s < 2; s++) {
        float side = s == 0 ? 1. : -1.;
        vec3 p = vec3(n, depth * side);
        p /= max(length(p), 1e-5);
        float near = 0., lit = 0., heat = 0., ripple = 0., solid = 1.;
        float theta[HOLES], phi[HOLES], beyond[HOLES], own[HOLES];
        for (int i = 0; i < holeCount; i++) {
            vec3 aim = aims[i].xyz;
            float hole = aims[i].w, age = states[i].x, size = big(states[i]);
            theta[i] = acos(clamp(dot(p, aim), -1., 1.));
            near = max(near, gauss(theta[i] / .9) * exp(-age / .22));
            lit += size * gauss(theta[i] / (.42 + .4 * size)) * exp(-age / .13);
            heat += size * gauss((theta[i] - hole - .09) / .16) * exp(-age / .1);
            if (age > .008) ripple += size * gauss((theta[i] - hole - .12 - age * 5.2) / .045) * exp(-age / .12);
            vec3 axis = normalize(cross(vec3(0., 1., 0.), aim));
            vec3 up = cross(aim, axis);
            phi[i] = atan(dot(p, up), dot(p, axis) + 1e-5);
            float wobble = sin(phi[i]*5.+1.3)*.09 + sin(phi[i]*9.-2.1)*.06 + sin(phi[i]*21.+age*40.)*.045;
            beyond[i] = theta[i] - hole * (1. + wobble);
            own[i] = hole > .005 ? smoothstep(0., 1., beyond[i] / .032 + .5) : 1.;
            solid *= own[i];
        }
        float fresnel = pow(1. - depth, 2.2);
        vec4 cell = texture(pattern, octahedral(p));
        float pulse = pow(clamp(sin(cell.g * 80. + time * 9.), 0., 1.), 12.);
        float grain = cell.r * 1.05 + pulse * .38;
        vec3 color = FILM * ((.012 + .07 * pow(near, 1.6) + .02 * grain) * 1.5);
        color += RIM * (fresnel * (.3 + .55 * near)
                        + grain * (.075 + .34 * pow(near, 1.4) + .55 * clamp(lit, 0., 1.) + .22 * fresnel));
        color += RIM * (clamp(lit, 0., 1.4) * (.16 + .3 * fresnel) + clamp(ripple, 0., 1.) * .62);
        color += HOT * (clamp(heat, 0., 1.2) * (.34 + .3 * grain));
        color *= solid;
        for (int i = 0; i < holeCount; i++) {
            float hole = aims[i].w;
            float others = clamp(solid / max(own[i], 1e-3), 0., 1.);
            if (hole > .005) {
                float positive = max(beyond[i], 0.);
                float wide = min(hole, .6);
                float lip = beyond[i] > -.03 ? gauss((beyond[i] - .018) / (.022 + .018 * wide)) : 0.;
                float halo = exp(-positive / .07) * own[i];
                float folds = pow(clamp(sin(phi[i]*17. + sin(phi[i]*6.)*2.2), 0., 1.), 3.) * exp(-positive / (.12 + .22 * wide));
                float beads = pow(clamp(sin(phi[i]*31. + time*55.), 0., 1.), 8.) * gauss((beyond[i] - .05) / .03);
                color += (LIP * (lip * 1.25 + beads * .9) + RIM * ((folds * .8 + halo * .65) * own[i])) * others;
            } else {
                color += LIP * (gauss(theta[i] / .15) * states[i].z * 1.2);
            }
        }
        total += color * (cover * (s == 0 ? 1. : .36));
    }
    // 바깥 번짐, 지면에 떨어지는 빛, 접점과 몸에 비치는 빛
    float edge = max(radius - 1., 0.);
    if (radius >= 1.) total += RIM * (exp(-edge * 22.) * .16);
    total += RIM * (gauss(length((unit - vec2(0., .87)) / vec2(1.04, .36))) * .16);
    total *= visibility;
    for (int i = 0; i < holeCount; i++) {
        float age = states[i].x, size = big(states[i]);
        float flash = exp(-age / .09) * size;
        vec2 point = aims[i].xy;
        total += RIM * (gauss(length((unit - point) / (vec2(.58, .51) * size))) * flash * .34);
        total += HOT * (gauss(length((unit - vec2(point.x, .9)) / vec2(.99 * size, .32))) * flash * .13);
        float after = age - .075;
        if (after >= 0.) total += HOT * (gauss(length((unit - point.xy * vec2(.21, .32)) / vec2(.4, .5))) * exp(-after / .08) * size * .34);
    }
    float fade = 1. - smoothstep(EXTENT - .35, EXTENT, max(abs(unit.x), abs(unit.y)));
    result = vec4(clamp(total * fade, 0., 1.), 1.);
}
""").replace("HOLES", str(MAX_HOLES)).replace("EXTENT", str(QUAD_EXTENT)).encode("ascii", "ignore")

PARTICLE_VERTEX = ("""#version 330 core
""" + COMMON + """
uniform vec4 aim;     // 접점 방향 xyz, 난수 씨앗
uniform vec4 timing;  // 나이, 버팀, 최대 반각, 돌파 여부
uniform vec4 motion;  // 통과 시간, 오므라드는 시간, 번지는 시간, 방출 구간
out vec3 ink;
float random(float key) { return fract(sin((float(gl_InstanceID) * 12.9898 + aim.w * 78.233 + key * 37.719)) * 43758.5453); }
float openness(float age) {
    float start = timing.y * .35;
    float opened = timing.z * smoothstep(0., 1., (age - start) / (timing.y - start + motion.x));
    if (timing.w > .5) return opened + (3.2987 - timing.z) * smoothstep(0., 1., (age - timing.y) / motion.z);
    return opened * (1. - smoothstep(0., 1., (age - timing.y - .07) / motion.y));
}
void main() {
    float birth = timing.y * .35 + pow(random(1.), 1.4) * motion.w;
    float life = mix(.12, .46, random(2.));
    float age = timing.x - birth;
    ink = vec3(0.);
    if (age < 0. || age >= life) { gl_Position = vec4(2., 2., 2., 1.); return; }
    float phi = random(3.) * 6.2831853;
    float speed = mix(.38, 2.55, random(4.));
    float hole = max(.02, openness(birth));
    vec3 axis = normalize(cross(vec3(0., 1., 0.), aim.xyz));
    vec3 up = cross(aim.xyz, axis);
    vec3 surface = aim.xyz * cos(hole) + (axis * cos(phi) + up * sin(phi)) * sin(hole);
    vec2 origin = surface.xy;
    vec2 velocity;
    vec3 color = vec3(.588, .886, 1.);
    float gravity = 1.04;
    if (random(5.) < .3) {
        // 공격에 딸려 안으로 들어가는 불티
        float angle = atan(-aim.y, -aim.x + 1e-5) + (random(6.) - .5);
        velocity = vec2(cos(angle), sin(angle)) * speed * 1.5;
        color = vec3(1., .737, .439);
        gravity = 3.4;
    } else {
        vec2 outward = normalize(origin - aim.xy + vec2(1e-5, 0.));
        float swirl = (random(7.) - .5) * 1.7;
        velocity = outward * speed + surface.xy * speed * .5 + vec2(-outward.y, outward.x) * swirl;
    }
    float tail = max(0., age - .028);
    vec2 head = origin + velocity * .13 * (1. - exp(-age / .13)) + vec2(0., gravity * age * age);
    vec2 back = origin + velocity * .13 * (1. - exp(-tail / .13)) + vec2(0., gravity * tail * tail);
    float fade = 1. - age / life;
    vec2 along = head - back;
    along = length(along) > 1e-5 ? normalize(along) : vec2(1., 0.);
    float width = mix(.0075, .0245, random(8.)) * (.35 + .65 * fade);
    float lengthwise = float(gl_VertexID / 2);
    float across = float(gl_VertexID & 1) - .5;
    vec2 point = mix(back - along * width * .5, head + along * width * .5, lengthwise) + vec2(-along.y, along.x) * across * width;
    ink = (fade > .72 ? vec3(.94, .99, 1.) : color) * pow(fade, .8);
    gl_Position = clipPosition(sphere.xy + point * sphere.z);
}
""").encode("ascii", "ignore")

PARTICLE_FRAGMENT = b"""#version 330 core
in vec3 ink;
out vec4 result;
void main() { result = vec4(ink, 1.); }
"""


class _GuardPass(SdlOpenGLPass):
    def _bind_functions(self):
        super()._bind_functions()
        self.upload = bind_gl(self.pico, "glUniform4fv", None, [ct.c_int, ct.c_int, ct.c_void_p])
        self.draw_arrays = bind_gl(self.pico, "glDrawArrays", None, [ct.c_uint, ct.c_int, ct.c_int])
        self.draw_instances = bind_gl(self.pico, "glDrawArraysInstanced", None,
                                      [ct.c_uint, ct.c_int, ct.c_int, ct.c_int])


class PicoGuardField:
    """셰이더와 무늬 텍스처를 로딩에서 준비하고 교전 중에는 uniform만 갱신한다.

    OpenGL이 아닌 SDL 렌더러에서는 막을 그리지 않는다.
    """

    def __init__(self, renderer):
        p = renderer.pico
        self.pico = p
        self.field = self.particles = self.texture = None
        self.aims = (ct.c_float * (4 * MAX_HOLES))()
        self.states = (ct.c_float * (4 * MAX_HOLES))()
        if renderer_name(p) != "opengl":
            return
        try:
            self.field = _GuardPass(p, vertex_shader=FIELD_VERTEX, fragment_shader=FIELD_FRAGMENT,
                                    extra_uniforms=("screenTransform", "sphere", "pattern", "aims[0]", "states[0]",
                                                    "holeCount", "visibility"))
            self.particles = _GuardPass(p, vertex_shader=PARTICLE_VERTEX, fragment_shader=PARTICLE_FRAGMENT,
                                        extra_uniforms=("screenTransform", "sphere", "aim", "timing", "motion"))
            pixels = hex_pattern()
            self.texture = p.SDL_CreateTexture(p.renderer, p.SDL_PIXELFORMAT_RGBA32, p.SDL_TEXTUREACCESS_STATIC,
                                               PATTERN_SIZE, PATTERN_SIZE)
            if (not self.texture
                    or p.SDL_UpdateTexture(self.texture, None, ct.c_char_p(pixels.tobytes()), PATTERN_SIZE * 4)
                    or p.SDL_SetTextureScaleMode(self.texture, p.SDL_ScaleModeLinear)):
                raise RuntimeError("가드 막 무늬 텍스처 생성 실패")
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.texture:
            self.pico.SDL_DestroyTexture(self.texture)
            self.texture = None
        for owner in (self.field, self.particles):
            if owner is not None:
                owner.close()
        self.field = self.particles = None

    def draw(self, camera, field, center, radius, *, density=1):
        """center와 radius는 월드 픽셀 좌표다."""
        if self.field is None or not field.active:
            return
        x, y = camera.world_to_screen(center)
        size = radius * camera.zoom
        hits = field.hits[-MAX_HOLES:]
        for index, hit in enumerate(hits):
            offset = index * 4
            self.aims[offset:offset + 4] = (*hit.aim, field.hole_angle(hit))
            self.states[offset:offset + 4] = field.age(hit), hit.strength, field.push(hit), float(hit.broken)
        sphere = x, y, size, field.time_seconds % 1000
        owner = self.field
        with owner.batch():
            owner.set_canvas_transform()
            owner.glBlendFuncSeparate(*SCREEN_BLEND)
            if self.pico.SDL_GL_BindTexture(self.texture, None, None):
                raise RuntimeError("가드 막 무늬 연결 실패")
            owner.glUniform1i(owner.uniforms["pattern"], 0)
            owner.glUniform4f(owner.uniforms["sphere"], *sphere)
            owner.upload(owner.uniforms["aims[0]"], len(hits), self.aims)
            owner.upload(owner.uniforms["states[0]"], len(hits), self.states)
            owner.glUniform1i(owner.uniforms["holeCount"], len(hits))
            owner.glUniform1f(owner.uniforms["visibility"], field.visibility())
            owner.draw_arrays(0x0005, 0, 4)
        if density <= 0:
            return
        settings = field.settings
        owner = self.particles
        with owner.batch():
            owner.set_canvas_transform()
            owner.glBlendFuncSeparate(*SCREEN_BLEND)
            owner.glUniform4f(owner.uniforms["sphere"], *sphere)
            for hit in hits:
                light, heavy, broken = PARTICLE_COUNTS
                count = broken if hit.broken else round(light + (heavy - light) * hit.strength)
                window = .34 if hit.broken else .09 + .04 * hit.strength
                age = field.age(hit)
                if age >= window + .5:
                    continue
                owner.glUniform4f(owner.uniforms["aim"], *hit.aim, hit.seed % 97)
                owner.glUniform4f(owner.uniforms["timing"], age, field.hold_seconds(hit), field.peak_angle(hit),
                                  float(hit.broken))
                owner.glUniform4f(owner.uniforms["motion"], settings.travel_seconds, settings.close_seconds,
                                  settings.break_spread_seconds, window)
                owner.draw_instances(0x0005, 0, 4, max(1, round(count * min(1, density))))
