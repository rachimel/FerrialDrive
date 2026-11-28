"""성능 대조용 접촉 그림자. 화면 접지점 주변의 감쇠를 픽셀마다 계산한다."""

from ferrial_drive.rendering.gl_pass import TexturedQuadPass


SHADER = b"""#version 120
uniform vec4 modulation;
uniform float opacity;
varying vec2 texel;
void main() {
    vec2 point=texel*2.0-1.0;
    float core=1.0-smoothstep(0.05,1.0,dot(point,point));
    vec2 offset=(point-vec2(0.18,-0.14))*vec2(1.1,1.6);
    float tail=1.0-smoothstep(0.0,0.72,dot(offset,offset));
    gl_FragColor=vec4(vec3(0.0),opacity*max(core*0.72,tail*0.38)*modulation.a);
}
"""


class RealtimeContactShadow:
    def __init__(self, pico):
        self.pico = pico
        self.sampler = TexturedQuadPass(pico, fragment_shader=SHADER, extra_uniforms=("opacity",))

    def draw(self, x, y, *, scale, opacity):
        width, height = max(1, round(130 * scale)), max(1, round(56 * scale))
        destination = self.pico.SDL_Rect(round(x - width / 2), round(y - height / 2), width, height)
        with self.sampler.batch():
            self.sampler.glUniform1f(self.sampler.uniforms["opacity"], opacity)
            self.sampler.draw(None, (1, 1), self.pico.SDL_Rect(0, 0, 1, 1), destination)

    def close(self):
        self.sampler.close()
