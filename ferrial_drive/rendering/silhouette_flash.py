"""프리멀티플라이 아틀라스 타일의 윤곽을 흰빛으로 가산 합성한다. 맞은 적의 점멸에 쓴다."""

import ctypes as ct

from ferrial_drive.diagnostics.gpu_profile import bind_gl
from .gl_pass import SdlOpenGLPass


VERTEX = b"""#version 330 core
uniform vec2 outputSize;
uniform float targetFlip;
uniform vec4 screenTransform, destination, tile;
out vec2 uv;
void main() {
    vec2 corner = vec2(gl_VertexID & 1, gl_VertexID / 2);
    vec2 screen = destination.xy + corner * destination.zw;
    vec2 ndc = (screenTransform.xy + screen * screenTransform.zw) / outputSize;
    gl_Position = vec4(2.*ndc.x-1., (1.-2.*ndc.y)*targetFlip, 0., 1.);
    uv = mix(tile.xy, tile.zw, corner);
}
"""

# 알파는 윤곽, 원본 색은 장갑의 명암이다. 명암을 남겨 기체 형태가 읽히면서 어두운 도장도 밝아지게 섞는다.
FRAGMENT = b"""#version 330 core
uniform sampler2D artwork;
uniform vec4 ink;
in vec2 uv;
out vec4 result;
void main() {
    vec4 texel = texture(artwork, uv);
    result = vec4((ink.rgb * texel.a * .16 + texel.rgb * 1.15) * ink.a, 0.);
}
"""


class SilhouetteFlash(SdlOpenGLPass):
    def __init__(self, pico):
        super().__init__(pico, vertex_shader=VERTEX, fragment_shader=FRAGMENT,
                         extra_uniforms=("screenTransform", "destination", "tile", "ink", "artwork"))

    def _bind_functions(self):
        super()._bind_functions()
        self.draw_arrays = bind_gl(self.pico, "glDrawArrays", None, [ct.c_uint, ct.c_int, ct.c_int])

    def draw(self, texture, quads, rgb=(1., 1., 1.)):
        """quads는 ((x, y, w, h) 캔버스 픽셀, (u0, v0, u1, v1), 0~1 세기)의 목록이다."""
        if not quads:
            return
        with self.batch():
            self.set_canvas_transform()
            # 색만 더하고 대상 알파는 보존한다.
            self.glBlendFuncSeparate(1, 1, 0, 1)
            if self.pico.SDL_GL_BindTexture(texture, None, None):
                raise RuntimeError("점멸 아틀라스 연결 실패")
            self.glUniform1i(self.uniforms["artwork"], 0)
            for bounds, uv, level in quads:
                self.glUniform4f(self.uniforms["destination"], *bounds)
                self.glUniform4f(self.uniforms["tile"], *uv)
                self.glUniform4f(self.uniforms["ink"], *rgb, level)
                self.draw_arrays(0x0005, 0, 4)
