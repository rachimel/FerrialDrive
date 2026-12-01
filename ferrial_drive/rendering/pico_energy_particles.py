"""원형 에너지 입자의 색 번짐과 흰 중심을 공통 마스크로 일괄 표시한다."""

from ctypes import byref, c_float, c_int, c_ubyte
from math import hypot
from struct import Struct

import numpy as np

from ferrial_drive.combat.hit_shockwaves import (
    ORB_BIRTH, ORB_BLUE, ORB_GREEN, ORB_LIFETIME, ORB_ORIGIN_X, ORB_ORIGIN_Y, ORB_RADIUS, ORB_RED,
    ORB_TRAVEL_X, ORB_TRAVEL_Y)
from .canvas import renderer_name
from .gl_pass import SdlOpenGLPass
from .primitive_batch import PrimitiveInstances


ORB_VERTEX = b"""#version 330 core
uniform vec2 outputSize;
uniform float targetFlip;
uniform vec4 transform;
uniform sampler2D instances;
out vec2 disc;
out vec4 ink;
void main() {
    vec4 shape = texelFetch(instances, ivec2(0, gl_InstanceID), 0);
    vec4 motion = texelFetch(instances, ivec2(1, gl_InstanceID), 0);
    vec3 color = texelFetch(instances, ivec2(2, gl_InstanceID), 0).rgb;
    float t = shape.w;
    disc = vec2((gl_VertexID & 1) * 2 - 1, (gl_VertexID / 2) * 2 - 1);
    vec2 point = shape.xy + motion.xy * (1.0 - (1.0-t)*(1.0-t)) + disc * shape.z * (1.0-.25*t);
    vec2 screen = (transform.xy + point * transform.zw) / outputSize;
    gl_Position = vec4(screen.x*2.-1., (1.-screen.y*2.)*targetFlip, 0., 1.);
    ink = vec4(color, 1.-smoothstep(.24, 1., t));
}
"""
ORB_FRAGMENT = b"""#version 330 core
in vec2 disc;
in vec4 ink;
out vec4 result;
void main() {
    float d = length(disc);
    result = vec4(mix(vec3(1.), ink.rgb, smoothstep(.13,.62,d)),
                  (1.-smoothstep(.25,.98,d))*ink.a);
}
"""


ORB_ROW = Struct("=12f")  # 행 규격(12 float32). 패킹은 pack_orb_rows가 한다.
ORB_BATCH_SIZE = 1024


def quad_index_buffer(quads):
    """사각형 quads개(정점 4개씩)의 삼각형 색인 int32 배열. 한 사각형은 0,1,2,0,2,3이다."""
    corners = np.array((0, 1, 2, 0, 2, 3), dtype=np.int32)
    return (np.arange(quads, dtype=np.int32)[:, None] * 4 + corners[None, :]).ravel()


def pack_orb_rows(rows, now, origin, zoom, width, height):
    """오브 저장 행에서 화면에 보이는 인스턴스 행(float32, n x 12)을 순서대로 만든다."""
    dx, dy = origin
    t = (now - rows[:, ORB_BIRTH]) / rows[:, ORB_LIFETIME]
    x = dx + rows[:, ORB_ORIGIN_X] * zoom
    y = dy + rows[:, ORB_ORIGIN_Y] * zoom
    travel_x = rows[:, ORB_TRAVEL_X] * zoom
    travel_y = rows[:, ORB_TRAVEL_Y] * zoom
    radius = rows[:, ORB_RADIUS] * zoom
    remaining = 1 - t
    spread = 1 - remaining * remaining
    cx, cy = x + travel_x * spread, y + travel_y * spread
    extent = radius * (1 - .25 * t)
    visible = ((t >= 0) & ~((cx + extent < -1) | (cx - extent > width + 1)
                            | (cy + extent < -1) | (cy - extent > height + 1)))
    count = int(np.count_nonzero(visible))
    packed = np.zeros((count, 12), dtype=np.float32)
    packed[:, 0], packed[:, 1], packed[:, 2], packed[:, 3] = x[visible], y[visible], radius[visible], t[visible]
    packed[:, 4], packed[:, 5] = travel_x[visible], travel_y[visible]
    packed[:, 8] = rows[visible, ORB_RED]
    packed[:, 9] = rows[visible, ORB_GREEN]
    packed[:, 10] = rows[visible, ORB_BLUE]
    packed[:, 11] = 1
    return packed


class OrbInstances(PrimitiveInstances):
    def __init__(self, renderer):
        self.renderer = renderer
        self.texture = self.capacity = 0
        SdlOpenGLPass.__init__(self, renderer.pico, vertex_shader=ORB_VERTEX, fragment_shader=ORB_FRAGMENT,
                               extra_uniforms=("instances", "transform"))
        self.rows = (c_float * (ORB_BATCH_SIZE * 12))()
        self.row_view = np.frombuffer(self.rows, dtype=np.float32).reshape(ORB_BATCH_SIZE, 12)
        # 6·7열(미사용)은 0, 11열은 1로 고정한다.
        self.row_view[:, 6:8] = 0
        self.row_view[:, 11] = 1

    def _pack_batches(self, particles, now, origin, zoom, width, height):
        """보이는 오브만 골라 ORB_BATCH_SIZE 단위로 행 버퍼에 채우고 개수를 내준다."""
        packed = pack_orb_rows(particles.rows, now, origin, zoom, width, height)
        for start in range(0, len(packed), ORB_BATCH_SIZE):
            chunk = packed[start:start + ORB_BATCH_SIZE]
            self.row_view[:len(chunk)] = chunk
            yield len(chunk)

    def draw(self, particles, now, origin, zoom, width, height):
        batches = self._pack_batches(particles, now, origin, zoom, width, height)
        first = next(batches, 0)
        if not first:
            return
        self.renderer.flush_batch()
        with self.batch():
            self.glBlendFuncSeparate(0x0302, 0x0303, 0, 1)
            self.render(self.rows, first, ORB_BATCH_SIZE)
            for count in batches:
                self.render(self.rows, count, ORB_BATCH_SIZE)


def visible_orbs(effects, origin, zoom, width, height):
    dx, dy = origin
    for orb in effects.particles:
        t = (effects.time_seconds - orb.birth) / orb.lifetime
        if t < 0:
            continue
        spread = 1 - (1-t)**2
        x, y = dx + orb.origin[0]*zoom, dy + orb.origin[1]*zoom
        travel_x, travel_y = orb.travel[0]*zoom, orb.travel[1]*zoom
        radius = orb.radius * zoom
        cx, cy = x + travel_x*spread, y + travel_y*spread
        extent = radius * (1 - .25*t)
        if cx + extent < -1 or cx - extent > width + 1 or cy + extent < -1 or cy - extent > height + 1:
            continue
        yield orb, t, x, y, travel_x, travel_y, radius


def smooth_falloff(distance, inner, outer):
    t = max(0., min(1., (distance - inner) / (outer - inner)))
    return 1 - t*t*(3 - 2*t)


class PicoEnergyParticles:
    def __init__(self, renderer):
        self.renderer = renderer
        self.native = OrbInstances(renderer) if renderer_name(renderer.pico) == "opengl" else None
        self.texture = None
        self.capacity = 0

    def _prepare(self, count):
        p = self.renderer.pico
        if not self.texture:
            size = 32
            pixels = (c_ubyte * (size * size * 4))()
            for y in range(size):
                for x in range(size):
                    distance = hypot((x + .5) / 16 - 1, (y + .5) / 16 - 1)
                    offset = 4 * (size*y + x)
                    pixels[offset:offset+4] = (255, 255, 255, round(255 * smooth_falloff(distance, .25, .98)))
            tex = p.SDL_CreateTexture(p.renderer, p.SDL_PIXELFORMAT_RGBA32, p.SDL_TEXTUREACCESS_STATIC, size, size)
            if not tex:
                raise RuntimeError("에너지 입자 텍스처 생성 실패")
            if p.SDL_UpdateTexture(tex, None, pixels, size*4):
                p.SDL_DestroyTexture(tex)
                raise RuntimeError("에너지 입자 마스크 업로드 실패")
            p.SDL_SetTextureBlendMode(tex, p.SDL_BLENDMODE_BLEND)
            p.SDL_SetTextureScaleMode(tex, p.SDL_ScaleModeLinear)
            self.texture = tex
        if count <= self.capacity:
            return
        self.capacity = max(32, count, self.capacity * 2)
        self.vertices = (p.SDL_Vertex * (8*self.capacity))()
        self.indices = (c_int * (12*self.capacity)).from_buffer_copy(quad_index_buffer(2*self.capacity))
        for i, v in enumerate(self.vertices):
            v.tex_coord.x, v.tex_coord.y = ((0, 0), (1, 0), (1, 1), (0, 1))[i % 4]

    def draw(self, camera, effects):
        if not effects.particles:
            return
        p = self.renderer.pico
        viewport = p.SDL_Rect()
        p.SDL_RenderGetViewport(p.renderer, byref(viewport))
        origin = camera.world_to_screen((0, 0))
        if self.native:
            self.native.draw(effects.particles, effects.time_seconds, origin, camera.zoom, viewport.w, viewport.h)
            return
        visible = visible_orbs(effects, origin, camera.zoom, viewport.w, viewport.h)
        visible = [(orb, t) for orb, t, *_ in visible]
        count = len(visible)
        if not count:
            return
        self._prepare(count)
        for i, (orb, t) in enumerate(visible):
            spread = 1 - (1-t)**2
            x, y = camera.world_to_screen((orb.origin[0] + spread * orb.travel[0],
                                           orb.origin[1] + spread * orb.travel[1]))
            radius = orb.radius * (1 - .25*t) * camera.zoom
            alpha = round(255 * smooth_falloff(t, .24, 1))
            rgb = self.renderer.rgba(orb.color)[:3]
            for layer, (r, ink) in enumerate(((radius, rgb), (.62*radius, (255, 255, 255)))):
                for j, (vx, vy) in enumerate(((-r,-r), (r,-r), (r,r), (-r,r))):
                    v = self.vertices[8*i + 4*layer + j]
                    v.position.x, v.position.y = x+vx, y+vy
                    v.color.r, v.color.g, v.color.b, v.color.a = *ink, alpha
        self.renderer.flush_batch()
        if p.SDL_RenderGeometry(p.renderer, self.texture, self.vertices, 8*count, self.indices, 12*count):
            raise RuntimeError("에너지 입자 배치 표시 실패")

    def draw_collecting(self, camera, orbs):
        self._prepare(len(orbs))
        for i, orb in enumerate(orbs):
            x, y, radius, dx, dy, stretch = orb.pose(camera)
            rgb = self.renderer.rgba(orb.particle.color)[:3]
            for layer, (r, ink) in enumerate(((radius, rgb), (.62*radius, (255, 255, 255)))):
                along, across = r*stretch, r/stretch**.5
                for j, (a, b) in enumerate(((-along,-across), (along,-across), (along,across), (-along,across))):
                    v = self.vertices[8*i + 4*layer + j]
                    v.position.x, v.position.y = x+a*dx-b*dy, y+a*dy+b*dx
                    v.color.r, v.color.g, v.color.b, v.color.a = *ink, 255
        self.renderer.flush_batch()
        p = self.renderer.pico
        if p.SDL_RenderGeometry(p.renderer, self.texture, self.vertices, 8*len(orbs), self.indices, 12*len(orbs)):
            raise RuntimeError("흡수 오브 표시 실패")

    def close(self):
        if self.native:
            self.native.close()
            self.native = None
        if self.texture:
            self.renderer.pico.SDL_DestroyTexture(self.texture)
            self.texture = None
