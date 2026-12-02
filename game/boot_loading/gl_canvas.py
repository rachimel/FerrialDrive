"""로딩 렌더 스레드 전용의 작은 GL 배치 캔버스.

본편 렌더러와 자원을 공유하지 않는다. 이 스레드의 컨텍스트가 현재일 때만 만들고 호출한다.
GL 함수는 추적·프로필 래퍼가 단일 렌더 스레드를 전제하므로 원시 포인터로 묶는다.
"""

from contextlib import contextmanager
import ctypes as ct

import numpy as np

from ferrial_drive.diagnostics.gpu_profile import raw_bind_gl

from .scene import HEIGHT, WIDTH


VERTEX = b"""#version 330 core
layout(location = 0) in vec2 position;
layout(location = 1) in vec2 texCoord;
layout(location = 2) in vec4 color;
uniform vec4 projection;
out vec2 texel;
out vec4 tint;
void main() {
    gl_Position = vec4(position * projection.xy + projection.zw, 0.0, 1.0);
    texel = texCoord;
    tint = color;
}
"""
FRAGMENT = b"""#version 330 core
in vec2 texel;
in vec4 tint;
uniform sampler2D image;
out vec4 fragment;
void main() {
    fragment = tint * texture(image, texel);
}
"""
TEXTURE_2D, RGBA, RGBA8, UNSIGNED_BYTE, FLOAT = 0x0DE1, 0x1908, 0x8058, 0x1401, 0x1406
ARRAY_BUFFER, STREAM_DRAW, TRIANGLES, SCISSOR_TEST, BLEND = 0x8892, 0x88E0, 0x0004, 0x0C11, 0x0BE2
WHITE = "white"


def _signatures():
    u, i, f, b, ptr, size = ct.c_uint, ct.c_int, ct.c_float, ct.c_ubyte, ct.c_void_p, ct.c_ssize_t
    return {
        "CreateShader": (u, [u]), "ShaderSource": (None, [u, i, ptr, ptr]), "CompileShader": (None, [u]),
        "GetShaderiv": (None, [u, u, ptr]), "GetShaderInfoLog": (None, [u, i, ptr, ptr]),
        "DeleteShader": (None, [u]), "CreateProgram": (u, []), "AttachShader": (None, [u, u]),
        "LinkProgram": (None, [u]), "GetProgramiv": (None, [u, u, ptr]), "DeleteProgram": (None, [u]),
        "UseProgram": (None, [u]), "GetUniformLocation": (i, [u, ct.c_char_p]),
        "Uniform4f": (None, [i, f, f, f, f]),
        "GenVertexArrays": (None, [i, ptr]), "BindVertexArray": (None, [u]),
        "DeleteVertexArrays": (None, [i, ptr]), "GenBuffers": (None, [i, ptr]), "BindBuffer": (None, [u, u]),
        "BufferData": (None, [u, size, ptr, u]), "DeleteBuffers": (None, [i, ptr]),
        "VertexAttribPointer": (None, [u, i, u, b, i, ptr]), "EnableVertexAttribArray": (None, [u]),
        "GenTextures": (None, [i, ptr]), "BindTexture": (None, [u, u]), "DeleteTextures": (None, [i, ptr]),
        "TexParameteri": (None, [u, u, i]), "TexImage2D": (None, [u, i, i, i, i, i, u, u, ptr]),
        "CopyTexSubImage2D": (None, [u, i, i, i, i, i, i, i]), "PixelStorei": (None, [u, i]),
        "ReadPixels": (None, [i, i, i, i, u, u, ptr]),
        "Viewport": (None, [i, i, i, i]), "Scissor": (None, [i, i, i, i]), "Enable": (None, [u]),
        "Disable": (None, [u]), "ClearColor": (None, [f, f, f, f]), "Clear": (None, [u]),
        "BlendFuncSeparate": (None, [u, u, u, u]), "DrawArrays": (None, [u, i, i]), "GetError": (u, []),
    }


GL_FUNCTION_NAMES = tuple("gl" + name for name in _signatures())


class GlCanvas:
    def __init__(self, pico, size):
        for name, (result, arguments) in _signatures().items():
            setattr(self, name, raw_bind_gl(pico, "gl" + name, result, arguments))
        self.textures = {}
        self.runs, self.pending, self.clips = [], [], []
        self.transform = 0.0, 0.0, 1.0
        self.program = self._program()
        self.projection = self.GetUniformLocation(self.program, b"projection")
        self.array, self.buffer = ct.c_uint(), ct.c_uint()
        self.GenVertexArrays(1, ct.byref(self.array))
        self.GenBuffers(1, ct.byref(self.buffer))
        self.BindVertexArray(self.array.value)
        self.BindBuffer(ARRAY_BUFFER, self.buffer.value)
        for location, count, offset in ((0, 2, 0), (1, 2, 8), (2, 4, 16)):
            self.VertexAttribPointer(location, count, FLOAT, 0, 32, ct.c_void_p(offset))
            self.EnableVertexAttribArray(location)
        self.PixelStorei(0x0CF5, 1)
        self.upload(WHITE, 1, 1, b"\xff\xff\xff\xff")
        self.resize(size)

    def _program(self):
        shaders = []
        for stage, source in ((0x8B31, VERTEX), (0x8B30, FRAGMENT)):
            shader = self.CreateShader(stage)
            text, length = ct.c_char_p(source), ct.c_int(len(source))
            self.ShaderSource(shader, 1, ct.byref(text), ct.byref(length))
            self.CompileShader(shader)
            status = ct.c_int()
            self.GetShaderiv(shader, 0x8B81, ct.byref(status))
            if not status.value:
                log = ct.create_string_buffer(2048)
                self.GetShaderInfoLog(shader, 2048, None, log)
                raise RuntimeError("로딩화면 셰이더 컴파일 실패: " + log.value.decode(errors="replace"))
            shaders.append(shader)
        program = self.CreateProgram()
        for shader in shaders:
            self.AttachShader(program, shader)
        self.LinkProgram(program)
        status = ct.c_int()
        self.GetProgramiv(program, 0x8B82, ct.byref(status))
        for shader in shaders:
            self.DeleteShader(shader)
        if not status.value:
            raise RuntimeError("로딩화면 셰이더 링크 실패")
        return program

    def resize(self, size):
        """창의 실제 픽셀 크기. 960×540을 가운데 맞추고 남는 영역까지 area에 포함한다."""
        self.size = size
        width, height = size
        self.scale = min(width / WIDTH, height / HEIGHT) or 1.0
        logical = width / self.scale, height / self.scale
        self.area = ((WIDTH - logical[0]) / 2, (HEIGHT - logical[1]) / 2, *logical)

    def upload(self, key, width, height, data):
        name = self.textures.get(key, (ct.c_uint(), False))[0]
        if not name.value:
            self.GenTextures(1, ct.byref(name))
        self.BindTexture(TEXTURE_2D, name.value)
        for option, value in ((0x2801, 0x2601), (0x2800, 0x2601), (0x2802, 0x812F), (0x2803, 0x812F)):
            self.TexParameteri(TEXTURE_2D, option, value)
        self.TexImage2D(TEXTURE_2D, 0, RGBA8, width, height, 0, RGBA, UNSIGNED_BYTE, data)
        self.textures[key] = name, False

    def grab(self, key):
        """방금 그린(아직 표시하지 않은) 화면을 텍스처로 복사한다. 행 순서가 아래부터다."""
        width, height = self.size
        self.upload(key, width, height, None)
        self.CopyTexSubImage2D(TEXTURE_2D, 0, 0, 0, 0, 0, width, height)
        self.textures[key] = self.textures[key][0], True

    def rect(self, x, y, width, height, color, alpha):
        self.image(WHITE, x, y, width, height, color, alpha)

    def image(self, key, x, y, width, height, color, alpha, uv=(0, 0, 1, 1)):
        if width <= 0 or height <= 0 or alpha <= 0:
            return
        x, y, width, height = self._place(x, y, width, height)
        u0, v0, u1, v1 = uv
        corners = ((x, y, u0, v0), (x + width, y, u1, v0), (x + width, y + height, u1, v1),
                   (x, y, u0, v0), (x + width, y + height, u1, v1), (x, y + height, u0, v1))
        state = self._state(key, False)
        if not self.pending or self.pending[-1][0] != state:
            self.pending.append((state, []))
        values = self.pending[-1][1]
        for corner in corners:
            values.extend((*corner, *color, alpha))

    def quads(self, key, vertices, *, additive=False):
        if len(vertices):
            self._seal()
            self.runs.append((self._state(key or WHITE, additive), vertices))

    def _state(self, key, additive):
        return key, additive, self.clips[-1] if self.clips else None

    @contextmanager
    def scaled(self, anchor_x, anchor_y, factor):
        """안에서 그리는 사각형을 기준점 중심으로 확대·축소한다."""
        previous = self.transform
        offset_x, offset_y, scale = previous
        self.transform = (offset_x + anchor_x * (1 - factor) * scale, offset_y + anchor_y * (1 - factor) * scale,
                          scale * factor)
        try:
            yield
        finally:
            self.transform = previous

    def _place(self, x, y, width, height):
        offset_x, offset_y, scale = self.transform
        return offset_x + x * scale, offset_y + y * scale, width * scale, height * scale

    @contextmanager
    def clip(self, x, y, width, height):
        x, y, width, height = self._place(x, y, width, height)
        left, top, _, _ = self.area
        s = self.scale
        pixel = (round((x - left) * s), round(self.size[1] - (y - top + height) * s),
                 max(0, round(width * s)), max(0, round(height * s)))
        self.clips.append(pixel)
        try:
            yield
        finally:
            self.clips.pop()

    def _seal(self):
        for state, values in self.pending:
            self.runs.append((state, np.array(values, np.float32).reshape(-1, 8)))
        self.pending = []

    def flush(self):
        """모은 사각형을 버퍼 한 번으로 올리고 상태가 바뀌는 구간마다 그린다."""
        self._seal()
        runs, self.runs = self.runs, []
        if not runs:
            return
        left, top, width, height = self.area
        data = []
        for (key, _, _), vertices in runs:
            if self.textures[key][1]:
                vertices = vertices.copy()
                vertices[:, 3] = 1 - vertices[:, 3]
            data.append(vertices)
        data = np.ascontiguousarray(np.concatenate(data), np.float32)
        self.Viewport(0, 0, *self.size)
        self.UseProgram(self.program)
        self.Uniform4f(self.projection, 2 / width, -2 / height, -2 * left / width - 1, 2 * top / height + 1)
        self.BindVertexArray(self.array.value)
        self.BindBuffer(ARRAY_BUFFER, self.buffer.value)
        self.BufferData(ARRAY_BUFFER, data.nbytes, data.ctypes.data_as(ct.c_void_p), STREAM_DRAW)
        self.Enable(BLEND)
        first = 0
        for (key, additive, clip), vertices in runs:
            if clip is None:
                self.Disable(SCISSOR_TEST)
            else:
                self.Enable(SCISSOR_TEST)
                self.Scissor(*clip)
            self.BlendFuncSeparate(0x0302, 1 if additive else 0x0303, 1, 0x0303)
            self.BindTexture(TEXTURE_2D, self.textures[key][0].value)
            self.DrawArrays(TRIANGLES, first, len(vertices))
            first += len(vertices)
        self.Disable(SCISSOR_TEST)

    def read_frame(self):
        """검증용. 방금 그린 화면의 위에서부터 RGBA."""
        width, height = self.size
        data = (ct.c_ubyte * (width * height * 4))()
        self.ReadPixels(0, 0, width, height, RGBA, UNSIGNED_BYTE, data)
        return width, height, np.frombuffer(data, np.uint8).reshape(height, width, 4)[::-1].tobytes()

    def close(self):
        for name, _ in self.textures.values():
            self.DeleteTextures(1, ct.byref(name))
        self.textures.clear()
        self.DeleteBuffers(1, ct.byref(self.buffer))
        self.DeleteVertexArrays(1, ct.byref(self.array))
        self.DeleteProgram(self.program)
