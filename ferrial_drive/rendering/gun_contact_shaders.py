"""총기 명중·폭발·불똥의 고정 토폴로지를 효과 인스턴스에서 전개한다."""

VERTEX_SHADER = b'''#version 330 core
uniform vec2 outputSize;
uniform float targetFlip;
uniform sampler2D instances;
uniform int instanceOffset;
uniform int effectKind;
uniform int explosionRays;
uniform vec4 screenTransform;
uniform vec4 cameraTransform;
uniform vec4 energyInk;
out vec4 ink;
const float TAU = 6.283185307179586;
const int QUAD[6] = int[6](0, 1, 2, 0, 2, 3);
vec2 point;

void color(vec3 rgb, float alpha) {
    ink = vec4(rgb, floor(clamp(alpha, 0.0, 1.0) * 255.0 + 0.5) / 255.0);
}
void diamond(int index, vec2 start, vec2 end, float halfWidth, vec3 rgb, float alpha) {
    vec2 delta = end - start;
    float size = length(delta);
    vec2 direction = size > 0.000000001 ? delta / size : vec2(0.0);
    vec2 side = vec2(-direction.y, direction.x) * halfWidth;
    int corner = QUAD[index];
    point = corner == 0 ? start : corner == 2 ? end : (start + end) * 0.5 + (corner == 1 ? side : -side);
    color(rgb, alpha);
}
void glow(int index, int segments, vec2 origin, vec2 radii, vec3 rgb, float alpha) {
    int corner = index % 3;
    float angle = TAU * float((index / 3 + corner - 1) % segments) / float(segments);
    point = origin + (corner == 0 ? vec2(0.0) : vec2(cos(angle), sin(angle)) * radii);
    color(rgb, corner == 0 ? alpha : 0.0);
}
void ring(int index, vec2 origin, vec2 radii, vec3 rgb, float alpha, float thickness) {
    int triangle = index / 6;
    int corner = index % 6;
    // (inner_a, inner_b, outer_b), (inner_a, outer_b, outer_a)
    bool next = corner == 1 || corner == 2 || corner == 4;
    bool outer = corner == 2 || corner == 4 || corner == 5;
    float angle = TAU * float((triangle + (next ? 1 : 0)) % 24) / 24.0;
    point = origin + vec2(cos(angle), sin(angle)) * radii * (outer ? 1.0 : 1.0 - thickness);
    color(rgb, outer ? 0.0 : alpha);
}
void main() {
    int row = gl_InstanceID + instanceOffset;
    vec4 geometry = texelFetch(instances, ivec2(0, row), 0);
    vec4 params = texelFetch(instances, ivec2(1, row), 0);
    vec2 origin = geometry.xy;
    float age = params.x, progress = clamp(age / params.y, 0.0, 1.0);
    float opacity = pow(1.0 - progress, effectKind == 0 ? 1.5 : effectKind == 1 ? 1.4 : 0.65);
    int index = gl_VertexID;
    if (effectKind == 0) {
        float radius = params.z * (0.65 + 0.35 * progress);
        vec2 axis = geometry.zw;
        if (index < 48) {
            glow(index, 16, origin, vec2(radius), energyInk.rgb, opacity * (170.0 / 255.0));
        } else if (index < 72) {
            int shape = (index - 48) / 6;
            vec2 direction = shape < 2 ? axis : vec2(-axis.y, axis.x) * 0.7;
            vec2 extent = direction * radius * (shape % 2 == 0 ? 1.0 : 0.4);
            diamond((index - 48) % 6, origin - extent, origin + extent,
                    radius * (shape % 2 == 0 ? 0.17 : 0.07),
                    shape % 2 == 0 ? energyInk.rgb : vec3(1.0, 250.0 / 255.0, 240.0 / 255.0), opacity);
        } else if (index < 216) {
            ring(index - 72, origin, vec2(radius, radius * 0.65) * (0.45 + progress),
                 energyInk.rgb, opacity * 0.85, 0.08);
        } else {
            int ray = (index - 216) / 6;
            float angle = TAU * float(ray) / 6.0 + axis.x;
            vec2 direction = vec2(cos(angle), sin(angle));
            float distance = radius * (0.3 + progress * 1.25);
            diamond((index - 216) % 6, origin + direction * distance * 0.6,
                    origin + direction * distance, radius * 0.035, energyInk.rgb, opacity);
        }
    } else if (effectKind == 1) {
        vec2 radii = geometry.zw;
        float expansion = 0.25 + 0.75 * (1.0 - pow(1.0 - progress, 3.0));
        if (index < 144) {
            ring(index, origin, radii * expansion, energyInk.rgb, opacity, 0.13);
        } else if (index < 288) {
            ring(index - 144, origin, radii * expansion * 0.7, vec3(220.0 / 255.0, 246.0 / 255.0, 1.0), opacity * 0.7, 0.06);
        } else if (index < 360) {
            glow(index - 288, 24, origin, radii * (0.55 + progress * 0.6), energyInk.rgb, opacity * 0.9);
        } else if (index < 720) {
            int lobe = (index - 360) / 72;
            float angle = TAU * float(lobe) / 5.0 + params.w;
            vec2 offset = vec2(cos(angle), sin(angle)) * radii * 0.28 * expansion + vec2(0.0, -radii.x * progress * 0.2);
            glow((index - 360) % 72, 24, origin + offset,
                 vec2(radii.x * 0.48, radii.x * 0.38) * (0.4 + progress), energyInk.rgb, opacity * 0.6);
        } else if (index < 792) {
            glow(index - 720, 24, origin, vec2(radii.x) * (0.18 + progress * 0.25),
                 vec3(1.0, 250.0 / 255.0, 240.0 / 255.0), max(0.0, 1.0 - progress * 3.0));
        } else {
            int shape = (index - 792) / 6;
            float angle = TAU * float(shape / 2) / float(explosionRays) + params.w;
            vec2 direction = vec2(cos(angle), sin(angle) * 0.65);
            vec2 end = origin + direction * radii.x * (0.25 + progress * 0.95);
            vec2 start = end - direction * radii.x * (0.12 + 0.15 * (1.0 - progress));
            diamond((index - 792) % 6, start, end, (shape % 2 == 0 ? 1.8 : 0.65) * (1.0 - progress),
                    shape % 2 == 0 ? energyInk.rgb : vec3(1.0, 250.0 / 255.0, 240.0 / 255.0), opacity);
        }
    } else {
        vec2 end = origin + geometry.zw * age;
        bool core = index >= 6;
        diamond(index % 6, end - geometry.zw * 0.028, end, params.z * (core ? 0.2 : 0.5),
                core ? vec3(1.0, 248.0 / 255.0, 224.0 / 255.0) : vec3(1.0, 174.0 / 255.0, 55.0 / 255.0), opacity);
    }
    vec2 screen = cameraTransform.xy + point * cameraTransform.z;
    screen = screenTransform.xy + screen * screenTransform.zw;
    vec2 ndc = screen / outputSize;
    gl_Position = vec4(ndc.x * 2.0 - 1.0, (1.0 - ndc.y * 2.0) * targetFlip, 0.0, 1.0);
}
'''

FRAGMENT_SHADER = b'''#version 330 core
in vec4 ink;
out vec4 result;
void main() { result = ink; }
'''
