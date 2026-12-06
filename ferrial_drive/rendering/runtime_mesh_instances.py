"""인간형의 스킨 메시와 광원 깊이를 인스턴스별 타일에 렌더링한다."""

import ctypes as ct
from math import ceil

import numpy as np
from OpenGL import GL as gl

from ferrial_drive.gl_error_check import raise_if_gl_error

from ferrial_drive.diagnostics.gpu_profile import bind_gl
from .enemy_part_batch import MAX_SHEET_HEIGHT, SHEET_WIDTH, UPSCALE_GUTTER, SheetLayout, SheetTarget
from .instanced_quads import InstancedQuads
from .gl_pass import SdlOpenGLPass
from .part_shadow_map import SHADOW_FUNCTIONS, SHADOW_UNIFORMS, SURFACE_PROJECTION
from .part_upscale import PartSheetUpscaler
from .pico_runtime_mesh import GROUND_SHADING, GROUND_UNIFORMS, UNIFORMS, _mesh_bindings


COLUMNS = 4
MAX_INSTANCES = 8
WORLD_INSTANCES = 64  # 합성 쿼드의 한 번 제출 한도(QUAD_LIMIT)와 같다.
MAX_FRAME_PALETTE_BATCHES = 32
COLOR_GUTTER = 2

# 인간형 배치는 hiddenGroups=0이다. 색상·재질·법선 출력 없이 같은 스킨/클립 위치만 쓴다.
DEPTH_VERTEX = b"""#version 430 core
layout(location=0) in vec3 position;
layout(location=4) in vec4 joints;
layout(location=5) in vec4 weights;
layout(std430,binding=0) readonly buffer Bones { mat4 bones[]; };
uniform int instanceBones;
uniform vec4 instanceTile;
uniform vec2 instanceSheet;
""" + SURFACE_PROJECTION + b"""
vec4 tilePosition(vec4 clip) {
    if (instanceBones == 0) return clip;
    gl_ClipDistance[0] = clip.w + clip.x;
    gl_ClipDistance[1] = clip.w - clip.x;
    gl_ClipDistance[2] = clip.w + clip.y;
    gl_ClipDistance[3] = clip.w - clip.y;
    int columns = int(instanceTile.w);
    vec2 origin = vec2(gl_InstanceID % columns, gl_InstanceID / columns)
                  * (instanceTile.xy + 2.0 * instanceTile.z) + instanceTile.z;
    clip.xy = ((clip.xy + clip.ww) * 0.5 * instanceTile.xy + origin * clip.w)
              / instanceSheet * 2.0 - clip.ww;
    return clip;
}
void main() {
    ivec4 j=ivec4(joints)+gl_InstanceID*instanceBones;
    mat4 skin=bones[j.x]*weights.x+bones[j.y]*weights.y+bones[j.z]*weights.z+bones[j.w]*weights.w;
    vec3 p=(skin*vec4(position,1.0)).xzy;
    gl_Position=tilePosition(surfaceLightClip(p*100.0));
}
"""
DEPTH_FRAGMENT = b"#version 430 core\nvoid main() {}"

GROUND = b"""#version 330 core
out vec4 outColor;
in vec2 texel;
flat in vec4 sourceBounds;
uniform vec2 atlasSize, groundSize;
""" + SHADOW_FUNCTIONS + GROUND_SHADING + b"""
float readShadow(vec2 uv) {
    vec2 size=sourceBounds.zw-sourceBounds.xy;
    vec2 pixel=sourceBounds.xy+clamp(uv*size, vec2(0.5), size-vec2(0.5));
    return texture(lightDepth,pixel/atlasSize).r;
}
void main() {
    vec2 local=(texel-sourceBounds.xy)*groundSize/(sourceBounds.zw-sourceBounds.xy);
    outColor=groundShadow(local);
}
"""

COMPOSITE = b"""#version 330 core
out vec4 outColor;
in vec2 texel;
flat in vec4 sourceBounds;
uniform sampler2D artwork;
uniform vec2 atlasSize;
void main() {
    vec2 pixel=clamp(texel,sourceBounds.xy+0.5,sourceBounds.zw-0.5);
    outColor=texture(artwork,pixel/atlasSize);
}
"""


def tile_size(size, gutter, capacity):
    return (size[0] + 2 * gutter) * COLUMNS, (size[1] + 2 * gutter) * (capacity // COLUMNS)


def tile(index, size, gutter):
    width, height = size
    return ((index % COLUMNS) * (width + 2 * gutter) + gutter,
            (index // COLUMNS) * (height + 2 * gutter) + gutter, width, height)


def rect_tuple(rect):
    return rect.x, rect.y, rect.w, rect.h


def create_instance_compositor(pico):
    return InstancedQuads(pico, fragment_shader=COMPOSITE, per_instance_source=True,
                          extra_uniforms=("artwork", "atlasSize"))


def create_instance_ground(pico):
    return InstancedQuads(pico, fragment_shader=GROUND, per_instance_source=True,
                          extra_uniforms=(*SHADOW_UNIFORMS, *GROUND_UNIFORMS, "atlasSize", "groundSize"))


class RuntimeMeshInstances:
    def __init__(self, mesh):
        self.mesh, self.pico = mesh, mesh.pico
        self.shadow_cell = mesh.shadow_size, mesh.shadow_size
        self.capacity = MAX_INSTANCES
        native = getattr(self.pico, "fdrive_native_gl", None)
        if native is not None and mesh.smaa is None and mesh.bicubic is not None:
            required_size = max(*tile_size(mesh.size, COLOR_GUTTER, WORLD_INSTANCES),
                                *tile_size(self.shadow_cell, 0, WORLD_INSTANCES))
            if required_size <= native.max_texture_size:
                self.capacity = WORLD_INSTANCES
        self.color_size = tile_size(mesh.size, COLOR_GUTTER, self.capacity)
        self.shadow_size = tile_size(self.shadow_cell, 0, self.capacity)
        self.color = self.color_fbo = self.color_depth = 0
        self.shadow_fbo = self.shadow = self.bone_buffer = 0
        self.ground = self.compositor = self.upscaler = None
        self.depth_pass = None
        self.upscaled = SheetTarget(self.pico)
        self.palettes = np.empty((self.capacity, mesh.geometry.bones, 4, 4), dtype=np.float32)
        self.body_submits = self.shadow_submits = self.body_instances = self.shadow_instances = 0
        self.storage_bytes = 0
        self.palette_gpu_bytes = 0
        self.palette_slots = []
        self.frame_palettes = None
        try:
            u, i, p = ct.c_uint, ct.c_int, ct.c_void_p
            self.submit_elements = bind_gl(self.pico, "glDrawElementsInstanced", None, [u, i, u, p, i])
            self.flush_color = bind_gl(self.pico, "glFlush", None, [])
            self.depth_pass = SdlOpenGLPass(self.pico, vertex_shader=DEPTH_VERTEX,
                                          fragment_shader=DEPTH_FRAGMENT, extra_uniforms=UNIFORMS)
            with self.depth_pass.batch():
                mesh._light_projection(self.depth_pass.uniforms)
            if mesh.smaa is not None:
                self.compositor = create_instance_compositor(self.pico)
                self.upscaler = PartSheetUpscaler(self.pico, "smaa")
            elif mesh.bicubic is not None:
                self.upscaler = PartSheetUpscaler(self.pico, "off")
            self.bone_buffer = gl.glGenBuffers(1)
            self._make_color()
            raise_if_gl_error(gl, "인간형 인스턴스 색상 타깃")
        except BaseException:
            self.close()
            raise

    def _make_color(self):
        p, mesh = self.pico, self.mesh
        with mesh.pass_.batch(), _mesh_bindings(mesh, initializing=True):
            self.color = p.SDL_CreateTexture(p.renderer, p.SDL_PIXELFORMAT_RGBA32,
                                             p.SDL_TEXTUREACCESS_TARGET, *self.color_size)
            if not self.color or p.SDL_GL_BindTexture(self.color, None, None):
                raise RuntimeError("인간형 인스턴스 색상 텍스처를 만들 수 없다.")
            p.SDL_SetTextureBlendMode(self.color, p.SDL_BLENDMODE_BLEND)
            texture = gl.glGetIntegerv(gl.GL_TEXTURE_BINDING_2D)
            self.color_fbo = gl.glGenFramebuffers(1)
            self.color_depth = gl.glGenRenderbuffers(1)
            gl.glBindFramebuffer(gl.GL_DRAW_FRAMEBUFFER, self.color_fbo)
            gl.glFramebufferTexture2D(gl.GL_DRAW_FRAMEBUFFER, gl.GL_COLOR_ATTACHMENT0, gl.GL_TEXTURE_2D, texture, 0)
            gl.glBindRenderbuffer(gl.GL_RENDERBUFFER, self.color_depth)
            gl.glRenderbufferStorage(gl.GL_RENDERBUFFER, gl.GL_DEPTH_COMPONENT24, *self.color_size)
            gl.glFramebufferRenderbuffer(gl.GL_DRAW_FRAMEBUFFER, gl.GL_DEPTH_ATTACHMENT,
                                         gl.GL_RENDERBUFFER, self.color_depth)
            if gl.glCheckFramebufferStatus(gl.GL_DRAW_FRAMEBUFFER) != gl.GL_FRAMEBUFFER_COMPLETE:
                raise RuntimeError("인간형 인스턴스 색상·깊이 타깃이 완전하지 않다.")
        self.storage_bytes += self.color_size[0] * self.color_size[1] * 8

    def _make_shadows(self):
        mesh = self.mesh
        self.ground = create_instance_ground(self.pico)
        with self.ground.batch(), _mesh_bindings(mesh):
            self.shadow = gl.glGenTextures(1)
            gl.glBindTexture(gl.GL_TEXTURE_2D, self.shadow)
            mesh.storage_2d(gl.GL_TEXTURE_2D, 1, gl.GL_DEPTH_COMPONENT24, *self.shadow_size)
            gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_MIN_FILTER, gl.GL_NEAREST)
            gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_MAG_FILTER, gl.GL_NEAREST)
            self.shadow_fbo = gl.glGenFramebuffers(1)
            gl.glBindFramebuffer(gl.GL_DRAW_FRAMEBUFFER, self.shadow_fbo)
            gl.glDrawBuffer(gl.GL_NONE)
            gl.glFramebufferTexture2D(gl.GL_DRAW_FRAMEBUFFER, gl.GL_DEPTH_ATTACHMENT, gl.GL_TEXTURE_2D,
                                     self.shadow, 0)
            if gl.glCheckFramebufferStatus(gl.GL_DRAW_FRAMEBUFFER) != gl.GL_FRAMEBUFFER_COMPLETE:
                raise RuntimeError("인간형 인스턴스 광원 깊이 타깃이 완전하지 않다.")
            uniforms = self.ground.uniforms
            mesh._light_projection(uniforms)
            for name, axis in mesh.ground_axes:
                gl.glUniform4f(uniforms[name], *axis, 0)
            gl.glUniform1i(uniforms["lightDepth"], 0)
            gl.glUniform2f(uniforms["atlasSize"], *self.shadow_size)
            gl.glUniform2f(uniforms["groundSize"], *mesh.size)
        raise_if_gl_error(gl, "인간형 인스턴스 그림자 타깃")
        self.storage_bytes += self.shadow_size[0] * self.shadow_size[1] * 4

    def begin_frame(self):
        self.frame_palettes = {}

    def _bind_palettes(self, rows):
        cache = self.frame_palettes
        buffer = self.bone_buffer
        slot = None
        poses = tuple(pose for pose, _, _ in rows)
        if cache is not None:
            key = tuple(map(id, poses))
            entry = cache.get(key)
            if entry is not None:
                gl.glBindBufferBase(gl.GL_SHADER_STORAGE_BUFFER, 0, entry[0])
                return
            slot = len(cache)
            if slot < MAX_FRAME_PALETTE_BATCHES:
                if slot == len(self.palette_slots):
                    self.palette_slots.append((gl.glGenBuffers(1), 0))
                buffer = self.palette_slots[slot][0]
            else:
                slot = None
        values = self.palettes[:len(rows)]
        for dest, pose in zip(values, poses, strict=True):
            dest[:] = pose.palettes[0][1].transpose(0, 2, 1)
        gl.glBindBuffer(gl.GL_SHADER_STORAGE_BUFFER, buffer)
        self.mesh.allocate_buffer(gl.GL_SHADER_STORAGE_BUFFER, values.nbytes, values.ctypes.data, gl.GL_STREAM_DRAW)
        if slot is None:
            self.palette_gpu_bytes = values.nbytes
        else:
            self.palette_slots[slot] = buffer, values.nbytes
            # 같은 프레임에 포즈 식별자가 재사용되지 않도록 참조를 유지한다.
            cache[key] = buffer, poses
        gl.glBindBufferBase(gl.GL_SHADER_STORAGE_BUFFER, 0, buffer)

    def _render(self, rows, *, shadow=False, energy_color=None):
        stage = getattr(self, "diagnostic_stage", None)
        mesh = self.mesh
        cell, gutter, size, fbo = ((self.shadow_cell, 0, self.shadow_size, self.shadow_fbo) if shadow
                                   else (mesh.size, COLOR_GUTTER, self.color_size, self.color_fbo))
        shader = self.depth_pass if shadow else mesh.pass_
        uniforms = shader.uniforms
        with shader.batch(), _mesh_bindings(mesh):
            if stage:
                stage.mark("batch_state_enter")
            mesh._begin_target(fbo, size, cull=not shadow)
            if stage:
                stage.mark("target_depth_clear")
            if shadow:
                gl.glUniform1i(uniforms["depthOnly"], 1)
            else:
                mesh._color_state(energy_color)
                # 합성에서 읽은 시트의 clear를 제출해 다음 배치에 이전 색이 남지 않게 한다.
                self.flush_color()
            if stage:
                stage.mark("color_clear_material_state" if not shadow else "depth_mode_uniform")
            self._bind_palettes(rows)
            if stage:
                stage.mark("palette_binding_upload")
            gl.glBindBufferBase(gl.GL_SHADER_STORAGE_BUFFER, 1, mesh.buffers[1])
            gl.glBindVertexArray(mesh.geometry.vao)
            gl.glUniform1i(uniforms["hiddenGroups"], 0)
            gl.glUniform4f(uniforms["instanceTile"], *cell, gutter, COLUMNS)
            gl.glUniform2f(uniforms["instanceSheet"], *size)
            gl.glUniform1i(uniforms["instanceBones"], mesh.geometry.bones)
            start, count, _ = mesh.geometry.ranges["enemy"]
            if stage:
                stage.mark("vertex_material_uniform_state")
            try:
                for index in range(4):
                    gl.glEnable(gl.GL_CLIP_DISTANCE0 + index)
                if stage:
                    stage.mark("clip_state")
                self.submit_elements(gl.GL_TRIANGLES, count, mesh.geometry.index_type,
                                     start * mesh.geometry.index_size, len(rows))
                if stage:
                    stage.mark("mesh_draw")
            finally:
                # 클립 거리는 이 제출에서만 켠다.
                for index in range(4):
                    gl.glDisable(gl.GL_CLIP_DISTANCE0 + index)
                gl.glUniform1i(uniforms["instanceBones"], 0)
                if stage:
                    stage.mark("clip_instance_restore")
        if stage:
            stage.mark("batch_state_restore")

    def _composite(self, texture, size, regions):
        sampler, p = self.compositor, self.pico
        with sampler.batch():
            if p.SDL_GL_BindTexture(texture, None, None):
                raise RuntimeError("인간형 인스턴스 본체 합성 텍스처를 연결할 수 없다.")
            sampler.glBlendFuncSeparate(gl.GL_ONE, gl.GL_ONE_MINUS_SRC_ALPHA, gl.GL_ONE, gl.GL_ONE_MINUS_SRC_ALPHA)
            sampler.glUniform1i(sampler.uniforms["artwork"], 0)
            sampler.glUniform2f(sampler.uniforms["atlasSize"], *size)
            sampler.draw_rectangles(regions)

    def draw_bodies(self, rows, scale, energy_color):
        mesh, p = self.mesh, self.pico
        capacity = self.capacity
        if self.compositor is not None:
            sample = mesh._destination(0, 0, scale)
            sx, sy = ct.c_float(), ct.c_float()
            p.SDL_RenderGetScale(p.renderer, ct.byref(sx), ct.byref(sy))
            width, height = max(1, ceil(sample.w * sx.value)), max(1, ceil(sample.h * sy.value))
            capacity = min(capacity, (SHEET_WIDTH // (width + UPSCALE_GUTTER))
                           * (MAX_SHEET_HEIGHT // (height + UPSCALE_GUTTER)))
            if capacity < 2:
                for pose, x, y in rows:
                    mesh.paint(pose, x, y, scale, energy_color=energy_color)
                return
        for first in range(0, len(rows), capacity):
            chunk = rows[first:first + capacity]
            destinations = [rect_tuple(mesh._destination(x, y, scale)) for _, x, y in chunk]
            sources = [tile(i, mesh.size, COLOR_GUTTER) for i in range(len(chunk))]
            with mesh.timings.scope("enemy.mesh.batch_body"):
                self._render(chunk, energy_color=energy_color)
                self.body_submits += 1
                self.body_instances += len(chunk)
            mesh.draws += 1
            mesh.body_draws += 1
            if self.compositor is not None:
                with mesh.timings.scope("enemy.mesh.batch_upscale"):
                    layout = SheetLayout(gutter=UPSCALE_GUTTER)
                    slots = [layout.place(width, height) for _ in chunk]
                    self.upscaled.reserve(layout)
                    self.upscaler.draw(self.color, self.color_size, self.upscaled.texture,
                                       self.upscaled.size, list(zip(sources, slots, strict=True)))
                self._composite(self.upscaled.texture, self.upscaled.size,
                                list(zip(slots, destinations, strict=True)))
            elif self.upscaler is not None:
                with mesh.timings.scope("enemy.mesh.batch_upscale"):
                    self.upscaler.composite(self.color, self.color_size,
                                            list(zip(sources, destinations, strict=True)))
            else:
                for source, destination in zip(sources, destinations, strict=True):
                    if p.SDL_RenderCopy(p.renderer, self.color, p.SDL_Rect(*source), p.SDL_Rect(*destination)):
                        raise RuntimeError("인간형 인스턴스 본체 합성에 실패했다.")

    def prepare_shadows(self):
        if self.ground is None:
            self._make_shadows()

    def draw_shadows(self, rows, scale, opacity, softness):
        mesh = self.mesh
        self.prepare_shadows()
        for first in range(0, len(rows), self.capacity):
            chunk = rows[first:first + self.capacity]
            with mesh.timings.scope("enemy.mesh.batch_shadow_depth"):
                self._render(chunk, shadow=True)
                self.shadow_submits += 1
                self.shadow_instances += len(chunk)
            mesh.shadow_draws += 1
            regions = [(tile(i, self.shadow_cell, 0), rect_tuple(mesh._destination(x, y, scale)))
                       for i, (_, x, y) in enumerate(chunk)]
            with mesh.timings.scope("enemy.mesh.batch_shadow_ground"), self.ground.batch():
                gl.glBindTexture(gl.GL_TEXTURE_2D, self.shadow)
                gl.glUniform1f(self.ground.uniforms["opacity"], opacity)
                gl.glUniform1f(self.ground.uniforms["softness"], max(.5, softness * .55) / mesh.shadow_size)
                self.ground.draw_rectangles(regions)

    def report(self):
        return {"body_submits": self.body_submits, "body_instances": self.body_instances,
                "shadow_submits": self.shadow_submits, "shadow_instances": self.shadow_instances,
                "storage_bytes": (self.storage_bytes + self.palette_gpu_bytes + sum(size for _, size in self.palette_slots)
                                  + self.upscaled.size[0] * self.upscaled.size[1] * 4
                                  + (self.upscaler.aa.storage_bytes if self.compositor is not None else 0))}

    def close(self):
        for sampler in (self.ground, self.compositor, self.upscaler, self.depth_pass):
            if sampler is not None:
                sampler.close()
        self.upscaled.close()
        buffers = [name for name in (self.color_fbo, self.shadow_fbo) if name]
        if buffers:
            gl.glDeleteFramebuffers(len(buffers), buffers)
        if self.color_depth:
            gl.glDeleteRenderbuffers(1, [self.color_depth])
        palettes = [buffer for buffer, _ in self.palette_slots]
        if self.bone_buffer:
            palettes.append(self.bone_buffer)
        if palettes:
            gl.glDeleteBuffers(len(palettes), palettes)
        self.palette_slots.clear()
        self.frame_palettes = None
        self.bone_buffer = 0
        if self.shadow:
            gl.glDeleteTextures([self.shadow])
        if self.color:
            self.pico.SDL_DestroyTexture(self.color)
