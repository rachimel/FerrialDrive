"""원거리 적의 타일 표와 프레임 인스턴스를 보관하는 native GL 패스."""

from contextlib import contextmanager
import ctypes as ct

from OpenGL import GL

from ferrial_drive.diagnostics.gpu_profile import bind_gl
from ferrial_drive.gl_error_check import raise_if_gl_error
from .gl_program import FRAGMENT_STAGE, VERTEX_STAGE, ShaderProgram


VERTEX = b"""#version 430 core
layout(std430, binding=6) readonly buffer Tiles { vec4 tiles[]; };
layout(std430, binding=7) readonly buffer Instances { vec4 rows[]; };
uniform int firstRow;
out vec2 uv;
uniform vec4 canvasProjection;  // native_gl pixel to clip space
void main() {
    vec4 row = rows[firstRow + gl_InstanceID];
    int tile = int(row.w)*2;
    vec4 area = tiles[tile], bounds = tiles[tile+1];
    vec2 corner = vec2(gl_VertexID & 1, gl_VertexID >> 1);
    vec2 origin = roundEven(row.xy + bounds.xy*row.z);
    vec2 size = max(vec2(1), roundEven(bounds.zw*row.z));
    gl_Position = vec4((origin + corner*size) * canvasProjection.xy + canvasProjection.zw, 0, 1);
    uv = mix(area.xy, area.zw, corner);
}
"""
FRAGMENT = b"""#version 430 core
uniform sampler2D artwork;
uniform float opacity;
in vec2 uv;
out vec4 color;
void main() { color = texture(artwork,uv); color.a *= opacity; }
"""


def create_crowd_draw_program(pico, vertex=VERTEX):
    return ShaderProgram(pico, ((VERTEX_STAGE, vertex), (FRAGMENT_STAGE, FRAGMENT)),
                         ("firstRow", "opacity", "canvasProjection"))


class CrowdInstanceFrame:
    def __init__(self, pico, tiles, *, vertex=VERTEX):
        self.native = pico.fdrive_native_gl
        self.shader = create_crowd_draw_program(pico, vertex)
        self.buffers = ()
        self.vao = 0
        self.active = False
        self.uploads = self.instances = self.submits = 0
        try:
            self.draw_instances = bind_gl(pico, "glDrawArraysInstanced", None,
                                          [ct.c_uint, ct.c_int, ct.c_int, ct.c_int])
            self.buffer_data = bind_gl(pico, "glBufferData", None,
                                       [ct.c_uint, ct.c_ssize_t, ct.c_void_p, ct.c_uint])
            self.get_indexed_size = bind_gl(pico, "glGetInteger64i_v", None,
                                           [ct.c_uint, ct.c_uint, ct.POINTER(ct.c_int64)])
            self.get_indexed = bind_gl(pico, "glGetIntegeri_v", None,
                                      [ct.c_uint, ct.c_uint, ct.POINTER(ct.c_int)])
            self.bind_base = bind_gl(pico, "glBindBufferBase", None, [ct.c_uint] * 3)
            self.bind_range = bind_gl(pico, "glBindBufferRange", None,
                                     [ct.c_uint, ct.c_uint, ct.c_uint, ct.c_ssize_t, ct.c_ssize_t])
            self.uniform_int = bind_gl(pico, "glUniform1i", None, [ct.c_int, ct.c_int])
            self.buffers = tuple(GL.glGenBuffers(2))
            self.vao = GL.glGenVertexArrays(1)
            self._upload(self.buffers[0], tiles, GL.GL_STATIC_DRAW)
            raise_if_gl_error(GL, "군집 인스턴스 버퍼")
        except BaseException:
            self.close()
            raise

    def _upload(self, name, values, usage):
        # COPY_WRITE는 VAO나 다른 패스의 SSBO 바인딩을 바꾸지 않는다.
        target = GL.GL_COPY_WRITE_BUFFER
        old = self.native.integer(GL.GL_COPY_WRITE_BUFFER_BINDING)
        try:
            self.native.BindBuffer(target, name)
            self.buffer_data(target, len(values)*values.itemsize, values.buffer_info()[0], usage)
        finally:
            self.native.BindBuffer(target, old)

    @contextmanager
    def bindings(self):
        try:
            with self._storage_bindings(6, self.buffers):
                yield
        finally:
            self.active = False

    @contextmanager
    def _storage_bindings(self, first, buffers):
        target = GL.GL_SHADER_STORAGE_BUFFER
        old = self.native.integer(GL.GL_SHADER_STORAGE_BUFFER_BINDING)
        saved = []
        previous = ct.c_int()
        start, size = ct.c_int64(), ct.c_int64()
        previous_ptr, start_ptr, size_ptr = ct.byref(previous), ct.byref(start), ct.byref(size)
        try:
            for slot, name in enumerate(buffers, first):
                self.get_indexed(GL.GL_SHADER_STORAGE_BUFFER_BINDING, slot, previous_ptr)
                if previous.value:
                    self.get_indexed_size(GL.GL_SHADER_STORAGE_BUFFER_START, slot, start_ptr)
                    self.get_indexed_size(GL.GL_SHADER_STORAGE_BUFFER_SIZE, slot, size_ptr)
                    saved.append((slot, previous.value, start.value, size.value))
                else:
                    saved.append((slot, 0, 0, 0))
                self.bind_base(target, slot, name)
            self.native.BindBuffer(target, old)
            yield
        finally:
            for slot, name, start, size in saved:
                if size:
                    self.bind_range(target, slot, name, start, size)
                else:
                    self.bind_base(target, slot, name)
            self.native.BindBuffer(target, old)

    def upload_frame(self, shadows, bodies):
        self.uploads = self.submits = 0
        self.instances = (len(shadows) + len(bodies)) // 4
        self.body_cursor = len(shadows) // 4
        if self.instances:
            shadows.extend(bodies)
            self._upload(self.buffers[1], shadows, GL.GL_STREAM_DRAW)
            self.uploads = 1
        self.active = True

    def draw(self, texture, first, count, alpha):
        if not count:
            return
        native = self.native
        native._submit_vertices()
        native._prepare_draw()
        surface = native.texture_for(texture)
        native._draw_material(surface.blend, surface.name)
        native.BindVertexArray(self.vao)
        try:
            native.UseProgram(self.shader.handle)
            self.uniform_int(self.shader.uniforms["firstRow"], first)
            GL.glUniform1f(self.shader.uniforms["opacity"], alpha / 255)
            native.Uniform4f(self.shader.uniforms["canvasProjection"], *native._projection)
            self._draw_range(first, count)
            self.submits += 1
        finally:
            # 프로그램과 VAO를 바꿨으므로 기본 그리기 상태를 다시 준비하게 한다.
            native._end_draw()

    def _draw_range(self, first, count):
        self.draw_instances(GL.GL_TRIANGLE_STRIP, 0, 4, count)

    def close(self):
        if self.vao:
            GL.glDeleteVertexArrays(1, [self.vao])
            self.vao = 0
        if self.buffers:
            GL.glDeleteBuffers(2, self.buffers)
            self.buffers = ()
        self.shader.close()
