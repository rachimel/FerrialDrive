"""같은 텍스처 영역을 사용하는 월드 섬광을 고정 쿼드로 제출한다."""

import ctypes as ct

from ferrial_drive.diagnostics.gpu_profile import bind_gl
from .gl_pass import SdlOpenGLPass
from .instanced_quads import QUAD_LIMIT


VERTEX = b"""#version 330 core
uniform vec2 outputSize;
uniform float targetFlip;
uniform vec4 screenTransform, cameraPose, tile, curve;
uniform vec4 poses[LIMIT], colors[LIMIT];
out vec2 uv;
flat out vec4 ink;
void main() {
    vec4 pose = poses[gl_InstanceID];
    vec2 corner = vec2(gl_VertexID & 1, gl_VertexID / 2);
    float t = clamp(pose.w / curve.z, 0., 1.);
    float radius = mix(curve.y, curve.x, pow(1.-t, 3.));
    vec2 axis = vec2(cos(pose.z), sin(pose.z));
    vec2 local = (2.*corner-1.) * radius;
    vec2 point = pose.xy + axis*local.x + vec2(-axis.y, axis.x)*local.y;
    vec2 screen = cameraPose.xy + point * cameraPose.z;
    vec2 ndc = (screenTransform.xy + screen * screenTransform.zw) / outputSize;
    gl_Position = vec4(2.*ndc.x-1., (1.-2.*ndc.y)*targetFlip, 0., 1.);
    uv = mix(tile.xy, tile.zw, corner);
    ink = colors[gl_InstanceID];
    ink.a = round(255.*ink.a*min(1., .68+t*8.)*pow(1.-t, 1.8))/255.;
}
""".replace(b"LIMIT", str(QUAD_LIMIT).encode())

FRAGMENT = b"""#version 330 core
uniform sampler2D artwork;
in vec2 uv;
flat in vec4 ink;
out vec4 result;
void main() { result = texture(artwork, uv) * ink; }
"""


class FlashQuadInstances(SdlOpenGLPass):
    def __init__(self, pico):
        self.poses = (ct.c_float * (4 * QUAD_LIMIT))()
        self.colors = (ct.c_float * (4 * QUAD_LIMIT))()
        super().__init__(pico, vertex_shader=VERTEX, fragment_shader=FRAGMENT,
                         extra_uniforms=("screenTransform", "cameraPose", "tile", "curve", "artwork",
                                         "poses[0]", "colors[0]"))

    def _bind_functions(self):
        super()._bind_functions()
        self.upload = bind_gl(self.pico, "glUniform4fv", None, [ct.c_int, ct.c_int, ct.c_void_p])
        self.draw_instances = bind_gl(self.pico, "glDrawArraysInstanced", None,
                                      [ct.c_uint, ct.c_int, ct.c_int, ct.c_int])

    def draw(self, camera, texture, uv, hits, *, lifetime, radii):
        with self.batch():
            self.set_canvas_transform()
            self.glBlendFuncSeparate(0x0302, 1, 0, 1)
            if self.pico.SDL_GL_BindTexture(texture, None, None):
                raise RuntimeError("섬광 아틀라스 연결 실패")
            self.glUniform1i(self.uniforms["artwork"], 0)
            self.glUniform4f(self.uniforms["tile"], *uv)
            self.glUniform4f(self.uniforms["curve"], *radii, lifetime, 0)
            self.glUniform4f(self.uniforms["cameraPose"], *camera.world_to_screen((0, 0)), camera.zoom, 0)
            count = 0
            for hit in hits:
                if hit.age_seconds < -1e-9:
                    continue
                offset = count * 4
                self.poses[offset:offset+4] = hit.position.x, hit.position.y, hit.angle, hit.age_seconds
                r, g, b = hit.color
                self.colors[offset:offset+4] = r/255, g/255, b/255, hit.intensity
                count += 1
                if count == QUAD_LIMIT:
                    self._submit(count)
                    count = 0
            if count:
                self._submit(count)

    def _submit(self, count):
        self.upload(self.uniforms["poses[0]"], count, self.poses)
        self.upload(self.uniforms["colors[0]"], count, self.colors)
        self.draw_instances(0x0005, 0, 4, count)
