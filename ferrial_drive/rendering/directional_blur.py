"""한 번 렌더한 투명 레이어에 적용하는 OpenGL 방향성 모션 블러."""

from .gl_pass import COLOR_AND_SCISSOR_STATE, TexturedQuadPass


# edgeClamp: 화면을 꽉 채우는 월드 레이어. 바깥은 가장자리 색으로 채우고 불투명하게 합성한다.
# 레이어의 알파를 그대로 쓰면 덜 채워진 곳에 이전 프레임의 화면이 비쳐 겹겹이 쌓인다.
# radial: 중심에서 멀수록 긴 방사형 번짐. zoomAmount가 0이면 방향성 블러만 남는다.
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
uniform vec2 zoomCenter;
uniform float zoomAmount;
uniform float edgeClamp;
uniform int sampleCount;
in vec2 texel;
vec4 sampleLayer(vec2 pixel) {
    if (edgeClamp > 0.5) pixel = clamp(pixel, vec2(0.5), atlasSize - vec2(0.5));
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
    vec2 radial = (pixel - zoomCenter) * zoomAmount;
    vec4 blurred = vec4(0.0);
    float total = 0.0;
    for (int i = 0; i < 65; ++i) {
        if (i >= sampleCount) break;
        float t = float(i) / float(sampleCount - 1);
        float weight = 1.0 - 0.75 * abs(2.0 * t - 1.0);
        blurred += sampleLayer(pixel + delta * (t - 0.5 - forwardBias * 0.5) + radial * (t - 0.5)) * weight;
        total += weight;
    }
    vec4 result = mix(sampleLayer(pixel), blurred / total, blurStrength);
    vec3 rgb = result.a > 0.00001 ? result.rgb / result.a : vec3(0.0);
    outColor = edgeClamp > 0.5 ? vec4(result.rgb * modulation.rgb, modulation.a)
                               : vec4(rgb * modulation.rgb, result.a * modulation.a);
}
'''


class DirectionalBlurSampler(TexturedQuadPass):
    def __init__(self, pico):
        super().__init__(pico, fragment_shader=FRAGMENT_SHADER,
                         extra_uniforms=('motionVector', 'blurStrength', 'sampleCount', 'forwardBias',
                                         'warpCenter', 'warpAmount', 'zoomCenter', 'zoomAmount', 'edgeClamp'))

    def draw_blurred(self, texture, size, source, destination, displacement, strength, samples=33, *,
                     forward_bias=0, warp_amount=0, warp_center=(0, 0), zoom_amount=0, zoom_center=(0, 0),
                     clamp_edges=False, pixel_clip=None):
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
            self.glUniform2f(self.uniforms['zoomCenter'], *zoom_center)
            self.glUniform1f(self.uniforms['zoomAmount'], zoom_amount)
            self.glUniform1f(self.uniforms['edgeClamp'], float(clamp_edges))
            self.glUniform1i(self.uniforms['sampleCount'], max(2, min(65, samples)))
            self.draw(texture, size, source, destination, pixel_clip=pixel_clip)
