"""한 번 렌더한 투명 레이어에 적용하는 OpenGL 방향성 모션 블러."""

from .gl_pass import COLOR_AND_SCISSOR_STATE, TexturedQuadPass


FRAGMENT_SHADER = b'''#version 330 core
out vec4 outColor;
uniform sampler2D artwork;
uniform vec2 atlasSize;
uniform vec4 modulation;
uniform vec2 motionVector;
uniform float blurStrength;
uniform float forwardBias;
uniform vec2 warpCenter;
uniform float warpAmount;
uniform int sampleCount;
in vec2 texel;
vec4 sampleLayer(vec2 pixel) {
    if (pixel.x < 0.0 || pixel.y < 0.0 || pixel.x >= atlasSize.x || pixel.y >= atlasSize.y)
        return vec4(0.0);
    return texture(artwork, pixel / atlasSize);
}
void main() {
    vec2 pixel = texel;
    vec2 delta = motionVector;
    if (warpAmount > 0.0 && length(motionVector) > 0.00001) {
        vec2 along = normalize(motionVector);
        vec2 across = vec2(-along.y, along.x);
        vec2 offset = pixel - warpCenter;
        float stretch = 1.0 + 0.85 * warpAmount;
        float squash = 1.0 - 0.28 * warpAmount;
        pixel = warpCenter + along * (dot(offset, along) / stretch)
                           + across * (dot(offset, across) / squash);
        delta /= stretch;
    }
    vec4 blurred = vec4(0.0);
    float total = 0.0;
    for (int i = 0; i < 65; ++i) {
        if (i >= sampleCount) break;
        float t = float(i) / float(sampleCount - 1);
        float weight = 1.0 - 0.75 * abs(2.0 * t - 1.0);
        blurred += sampleLayer(pixel + delta * (t - 0.5 - forwardBias * 0.5)) * weight;
        total += weight;
    }
    vec4 result = mix(sampleLayer(pixel), blurred / total, blurStrength);
    vec3 rgb = result.a > 0.00001 ? result.rgb / result.a : vec3(0.0);
    outColor = vec4(rgb * modulation.rgb, result.a * modulation.a);
}
'''


class DirectionalBlurSampler(TexturedQuadPass):
    def __init__(self, pico):
        super().__init__(pico, fragment_shader=FRAGMENT_SHADER,
                         extra_uniforms=('motionVector', 'blurStrength', 'sampleCount', 'forwardBias',
                                         'warpCenter', 'warpAmount'))

    def draw_blurred(self, texture, size, source, destination, displacement, strength, samples=33, *,
                     forward_bias=0, warp_amount=0, warp_center=(0, 0), pixel_clip=None):
        if not 0 <= forward_bias <= 1:
            raise ValueError('방향성 블러의 이동 방향 치우침은 0~1이어야 한다.')
        if not 0 <= warp_amount <= 1:
            raise ValueError('방향성 블러의 왜곡 강도는 0~1이어야 한다.')
        with self.batch(raster_attributes=COLOR_AND_SCISSOR_STATE):
            self.glUniform2f(self.uniforms['motionVector'], *displacement)
            self.glUniform1f(self.uniforms['blurStrength'], strength)
            self.glUniform1f(self.uniforms['forwardBias'], forward_bias)
            self.glUniform2f(self.uniforms['warpCenter'], *warp_center)
            self.glUniform1f(self.uniforms['warpAmount'], warp_amount)
            self.glUniform1i(self.uniforms['sampleCount'], max(2, min(65, samples)))
            self.draw(texture, size, source, destination, pixel_clip=pixel_clip)
