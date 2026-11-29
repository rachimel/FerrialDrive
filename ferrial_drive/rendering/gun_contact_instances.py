"""효과당 8개 실수만 전송하는 총기 효과. 정점·삼각형 연결은 GPU에서 재사용한다."""

import ctypes as ct
from math import tau

from .gl_pass import SdlOpenGLPass
from .primitive_batch import PrimitiveInstances
from .gun_contact_shaders import VERTEX_SHADER, FRAGMENT_SHADER


class GunContactInstances(PrimitiveInstances):
    def __init__(self, pico):
        self.texture = self.capacity = self.gpu_capacity = self.count = 0
        self.data = None
        self.stats = {}
        SdlOpenGLPass.__init__(self, pico, vertex_shader=VERTEX_SHADER, fragment_shader=FRAGMENT_SHADER,
            extra_uniforms=("instances", "instanceOffset", "effectKind", "explosionRays",
                            "screenTransform", "cameraTransform", "energyInk"))
        self.max_rows = self.integer(0x0D33)

    def prepare(self, contact):
        required = len(contact.impacts) + len(contact.explosions) + len(contact.sparks)
        self.stats = dict(backend="instanced", effects=0, submits=0, upload_bytes=0, buffer_allocations=0)
        if required > self.capacity:
            capacity = min(self.max_rows, max(required, 256, self.capacity * 2))
            if capacity < required:
                raise ValueError("총기 효과 수가 GL 데이터 텍스처 행 상한을 넘었다.")
            self.data = (ct.c_float * (capacity * 8))()
            self.capacity = capacity
            self.stats["buffer_allocations"] += 1
        self.count = 0
        groups = []
        for kind, effects in enumerate((contact.impacts, contact.explosions, contact.sparks)):
            first = self.count
            for effect in effects:
                age = contact.time_seconds - effect.created_seconds
                if not 0 <= age < effect.lifetime_seconds:
                    continue
                if kind == 0:
                    vector, width, phase = effect.direction, effect.radius_pixels, 0
                elif kind == 1:
                    vector, width, phase = effect.radii_pixels, 0, effect.seed * 2.39996 % tau
                else:
                    vector, width, phase = effect.velocity, effect.width_pixels, 0
                offset = self.count * 8
                self.data[offset:offset + 8] = (effect.origin.x, effect.origin.y, vector.x, vector.y,
                                              age, effect.lifetime_seconds, width, phase)
                self.count += 1
            groups.append((kind, first, self.count - first))
        self.stats["effects"] = self.count
        return groups

    def draw(self, camera, contact, energy_rgb):
        groups = self.prepare(contact)
        if not self.count:
            return
        p = self.pico
        with self.batch():
            keys = (0x0CF5, 0x0CF2, 0x0CF3, 0x0CF4)
            unpack, buffer = tuple(self.outer_binding(key) for key in keys), self.outer_binding(0x88EF)
            try:
                self.glBindBuffer(0x88EC, 0)
                for key, value in zip(keys, (4, 0, 0, 0)):
                    self.glPixelStorei(key, value)
                if not self.texture:
                    texture = ct.c_uint()
                    self.glGenTextures(1, ct.byref(texture))
                    self.texture = texture.value
                self.glBindTexture(0x0DE1, self.texture)
                if self.capacity > self.gpu_capacity:
                    self.glTexParameteri(0x0DE1, 0x2801, 0x2600)
                    self.glTexParameteri(0x0DE1, 0x2800, 0x2600)
                    self.glTexImage2D(0x0DE1, 0, 0x8814, 2, self.capacity, 0, 0x1908, 0x1406, None)
                    self.gpu_capacity = self.capacity
                self.glTexSubImage2D(0x0DE1, 0, 0, 0, 2, self.count, 0x1908, 0x1406, self.data)
                self.stats["upload_bytes"] = self.count * 32
                sx, sy = ct.c_float(), ct.c_float()
                p.SDL_RenderGetScale(p.renderer, ct.byref(sx), ct.byref(sy))
                vx, vy, vw, vh = self.viewport
                self.glUniform1i(self.uniforms["instances"], 0)
                self.glUniform4f(self.uniforms["screenTransform"], vx, vy, sx.value, sy.value)
                self.glUniform4f(self.uniforms["cameraTransform"], *camera.world_to_screen((0, 0)), camera.zoom, 0)
                self.glUniform4f(self.uniforms["energyInk"], *(value / 255 for value in energy_rgb), 1)
                self.glUniform1i(self.uniforms["explosionRays"], contact.explosion_rays)
                # SDL_BLENDMODE_ADD와 같은 RGB 가산·대상 알파 보존.
                self.glBlendFuncSeparate(0x0302, 1, 0, 1)
                clip = p.SDL_Rect(vx, vy, vw, vh)
                if p.SDL_RenderIsClipEnabled(p.renderer):
                    p.SDL_RenderGetClipRect(p.renderer, ct.byref(clip))
                    clip = p.SDL_Rect(vx + int(clip.x * sx.value), vy + int(clip.y * sy.value),
                                      int(clip.w * sx.value), int(clip.h * sy.value))
                self.glEnable(0x0C11)
                cy = self.output_size[1] - clip.y - clip.h if self.target_flip > 0 else clip.y
                self.glScissor(clip.x, cy, clip.w, clip.h)
                for kind, first, count in groups:
                    if not count:
                        continue
                    self.glUniform1i(self.uniforms["effectKind"], kind)
                    self.glUniform1i(self.uniforms["instanceOffset"], first)
                    vertices = (252, 792 + contact.explosion_rays * 12, 12)[kind]
                    self.glDrawArraysInstanced(0x0004, 0, vertices, count)
                    self.stats["submits"] += 1
            finally:
                for key, value in zip(keys, unpack):
                    self.glPixelStorei(key, value)
                self.glBindBuffer(0x88EC, buffer)

    def close(self):
        super().close()
        self.data = None
        self.count = self.gpu_capacity = 0
