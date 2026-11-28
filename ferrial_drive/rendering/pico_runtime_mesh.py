"""스킨 메시를 OpenGL 깊이 타깃에서 합성한다."""

from collections import OrderedDict
from contextlib import contextmanager
import ctypes as ct
from dataclasses import dataclass
import hashlib
import json
from math import ceil
from pathlib import Path

import numpy as np
from OpenGL import GL as gl
from PIL import Image

from ferrial_drive.diagnostics.gpu_profile import bind_gl

from .atlas_texture_cache import AtlasTextureCache
from .gl_pass import SdlOpenGLPass, TexturedQuadPass
from .part_pbr import PBR_FUNCTIONS, PBR_UNIFORMS
from .part_shadow_map import SHADOW_FUNCTIONS, SHADOW_UNIFORMS, SURFACE_PROJECTION
from .runtime_mesh import GltfAsset, MeshSkeleton, SkinMotion, blend_skin_pose, yaw_matrix


VERTEX = b"""#version 430 core
layout(location=0) in vec3 position;
layout(location=1) in vec3 normal;
layout(location=2) in vec4 tangent;
layout(location=3) in vec2 uv;
layout(location=4) in vec4 joints;
layout(location=5) in vec4 weights;
layout(location=6) in float material;
layout(location=7) in float meshGroup;
layout(std430,binding=0) readonly buffer Bones { mat4 bones[]; };
uniform vec2 outputSize, pivot;
uniform float pixelsPerMeter;
uniform vec3 rightAxis, upAxis, forwardAxis;
uniform int depthOnly;
uniform int hiddenGroups;
uniform int instanceBones;
uniform vec4 instanceTile;
uniform vec2 instanceSheet;
out vec3 surfacePosition, surfaceNormal;
out vec4 surfaceTangent;
out vec2 texel;
out float visibility;
flat out int surfaceMaterial;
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
    surfacePosition=p*100.0;
    surfaceNormal=(mat3(skin)*normal).xzy;
    surfaceTangent=vec4((mat3(skin)*tangent.xyz).xzy,-tangent.w);
    surfaceMaterial=int(material);
    visibility=(int(meshGroup)&hiddenGroups)==0 ? 1.0 : 0.0;
    texel=uv;
    if(depthOnly!=0) {
        gl_Position=tilePosition(surfaceLightClip(surfacePosition));
        return;
    }
    vec2 pixel=pivot+vec2(dot(rightAxis,p),-dot(upAxis,p))*pixelsPerMeter;
    gl_Position=tilePosition(vec4(pixel/outputSize*2.0-1.0,dot(forwardAxis,p)/24.0,1.0));
}
"""

FRAGMENT = b"""#version 430 core
#define COAT
uniform sampler2DArray colorMaps, dataMaps;
uniform vec3 forwardAxis, energyColor;
uniform vec4 rimLight, weaponEffect;
uniform vec4 echoColor;
uniform float echoBrightness;
uniform int depthOnly;
layout(std430,binding=1) readonly buffer Materials { vec4 properties[]; };
in vec3 surfacePosition, surfaceNormal;
in vec4 surfaceTangent;
in vec2 texel;
in float visibility;
flat in int surfaceMaterial;
out vec4 color;
""" + PBR_FUNCTIONS + SHADOW_FUNCTIONS + b"""
vec4 fetchMap(sampler2DArray maps,float layer,vec4 fallback) {
    return layer<0.0 ? fallback : texture(maps,vec3(texel,layer));
}
void main() {
    if (visibility<0.5) discard;
    if(depthOnly!=0) return;
    int i=surfaceMaterial*6;
    vec4 base=properties[i];
    vec4 factors=properties[i+1];
    vec4 emission=properties[i+2];
    vec4 layers=properties[i+3];
    vec4 coat=properties[i+4];
    vec4 effects=properties[i+5];
    vec3 n=normalize(surfaceNormal);
    if (layers.z>=0.0) {
        vec3 t=normalize(surfaceTangent.xyz);
        vec3 bitangent=cross(n,t)*surfaceTangent.w;
        vec3 normalMap=fetchMap(dataMaps,layers.z,vec4(0.5,0.5,1.0,1.0)).xyz*2.0-1.0;
        n=normalize(mat3(t,bitangent,n)*vec3(normalMap.xy*factors.w,normalMap.z));
    }
    vec4 mr=fetchMap(dataMaps,layers.y,vec4(1.0));
    vec3 albedo=base.rgb*fetchMap(colorMaps,layers.x,vec4(1.0)).rgb;
    float coatWeight=coat.x*fetchMap(dataMaps,coat.z,vec4(1.0)).r;
    float coatRough=coat.y*fetchMap(dataMaps,coat.w,vec4(1.0)).g;
    vec3 view=-forwardAxis;
    vec3 lit=shadePbr(albedo,n,surfacePosition,vec3(factors.x*mr.b,factors.y*mr.g,factors.z),
                      vec2(coatWeight,coatRough),surfaceVisibilityAt(surfacePosition),view);
    vec3 glow=emission.rgb*emission.w*fetchMap(colorMaps,layers.w,vec4(1.0)).rgb;
    if (effects.x>0.0) glow=max(glow.r,max(glow.g,glow.b))*srgbToLinear(energyColor);
    lit=linearToSrgb(srgbToLinear(lit)+glow);
    lit+=rimLight.rgb*rimLight.a*pow(1.0-max(dot(n,view),0.0),3.0);
    if (effects.y>0.0) lit=mix(lit,weaponEffect.rgb,weaponEffect.a);
    color=vec4(mix(lit,echoColor.rgb,echoColor.a)*echoBrightness,1.0);
}
"""

GROUND_UNIFORMS = ("groundOrigin", "groundRight", "groundDown", "groundForward", "opacity", "softness")
GROUND_SHADING = b"""
uniform vec4 groundOrigin, groundRight, groundDown, groundForward;
uniform float opacity, softness;
float readShadow(vec2 uv);
vec4 groundShadow(vec2 local) {
    vec3 p=groundOrigin.xyz+groundRight.xyz*local.x+groundDown.xyz*local.y;
    p-=groundForward.xyz*(p.z/groundForward.z);
    vec3 s=surfaceLightCoordinates(p);
    if (any(lessThan(s,vec3(0.0)))||any(greaterThan(s,vec3(1.0)))) discard;
    float shadow=0.0;
    for(int y=-1;y<=1;++y) {
        for(int x=-1;x<=1;++x) {
            vec2 offset=vec2(float(x),float(y));
            float weight=(2.0-abs(offset.x))*(2.0-abs(offset.y));
            shadow+=weight*(1.0-step(s.z-0.003,readShadow(s.xy+offset*softness)));
        }
    }
    return vec4(0.0,0.0,0.0,opacity*shadow/16.0);
}
"""
GROUND_FRAGMENT = b"""#version 330 core
out vec4 outColor;
in vec2 texel;
""" + SHADOW_FUNCTIONS + GROUND_SHADING + b"""
float readShadow(vec2 uv) { return texture(lightDepth, uv).r; }
void main() { outColor=groundShadow(texel); }
"""

QUALITY_SIZE = {"low": 256, "medium": 256, "high": 512}
SHADOW_SIZE = {"low": 192, "medium": 320, "high": 512}
VISIBILITY_GROUPS = {name: 1 << index for index, name in enumerate(
    ("sword", "gun", "scabbard", "akimbo", "back_weapon", "old_back_mount"))}
BODY_GROUP_BONES = {"weapon_sword": "sword", "weapon_gun": "gun", "scabbard": "scabbard", "subarm": "old_back_mount"}
ATTRIBUTES = ("POSITION", "NORMAL", "TANGENT", "TEXCOORD_0", "JOINTS_0", "WEIGHTS_0")
VERTEX_LAYOUT = (
    ("position", "<f4", 3, gl.GL_FLOAT),
    ("normal", "<f4", 3, gl.GL_FLOAT),
    ("tangent", "<f4", 4, gl.GL_FLOAT),
    ("uv", "<f4", 2, gl.GL_FLOAT),
    ("joints", "<u2", 4, gl.GL_UNSIGNED_SHORT),
    ("weights", "<f4", 4, gl.GL_FLOAT),
    ("material", "<u2", 1, gl.GL_UNSIGNED_SHORT),
    ("group", "<u2", 1, gl.GL_UNSIGNED_SHORT),
)
VERTEX_DTYPE = np.dtype([(name, dtype, width) if width > 1 else (name, dtype)
                         for name, dtype, width, _ in VERTEX_LAYOUT], align=True)
UNIFORMS = ("pivot", "pixelsPerMeter", "rightAxis", "upAxis", "forwardAxis", "colorMaps", "dataMaps",
            "energyColor", "rimLight", "weaponEffect", "echoColor", "echoBrightness", "depthOnly", "hiddenGroups",
            "instanceBones", "instanceTile", "instanceSheet",
            *PBR_UNIFORMS, *SHADOW_UNIFORMS)


def _texture(path, size):
    with Image.open(path) as image:
        image = image.convert("RGBA")
        if image.size != (size, size):
            image = image.resize((size, size), Image.Resampling.LANCZOS)
        return image.tobytes()


class MeshMaterials:
    def __init__(self):
        self.rows = []
        self.paths = ({}, {})

    def add(self, asset, material, *, weapon=False):
        def layer(info, kind):
            if not info:
                return -1
            if info.get("texCoord", 0) != 0 or info.get("extensions"):
                raise ValueError("이 메시 렌더러는 Unreal의 UV0 텍스처 출력을 사용한다.")
            texture = asset.data["textures"][info["index"]]
            path = asset.local_path(asset.data["images"][texture["source"]]["uri"])
            with path.open("rb") as source:
                key = hashlib.file_digest(source, "sha256").digest()
            index, _ = self.paths[kind].setdefault(key, (len(self.paths[kind]), path))
            return index

        if material.get("alphaMode", "OPAQUE") != "OPAQUE":
            raise ValueError("깊이 합성에는 불투명한 플레이어 메시가 필요하다.")
        pbr = material.get("pbrMetallicRoughness", {})
        ext = material.get("extensions", {})
        coat = ext.get("KHR_materials_clearcoat", {})
        emission = material.get("emissiveFactor", (0, 0, 0))
        normal = material.get("normalTexture", {})
        index = len(self.rows)
        self.rows.append((
            pbr.get("baseColorFactor", (1, 1, 1, 1)),
            (pbr.get("metallicFactor", 1), pbr.get("roughnessFactor", 1),
             ext.get("KHR_materials_specular", {}).get("specularFactor", .5), normal.get("scale", 1)),
            (*emission, ext.get("KHR_materials_emissive_strength", {}).get("emissiveStrength", 1)),
            (layer(pbr.get("baseColorTexture"), 0), layer(pbr.get("metallicRoughnessTexture"), 1),
             layer(normal, 1), layer(material.get("emissiveTexture"), 0)),
            (coat.get("clearcoatFactor", 0), coat.get("clearcoatRoughnessFactor", 0),
             layer(coat.get("clearcoatTexture"), 1), layer(coat.get("clearcoatRoughnessTexture"), 1)),
            (float(bool(material.get("emissiveTexture") or any(emission))), float(weapon), 0, 0),
        ))
        return index

    def upload(self, names, size, storage_3d):
        bytes_used = 0
        levels = size.bit_length()
        for name, layers, fmt in zip(names, self.paths, (gl.GL_SRGB8_ALPHA8, gl.GL_RGBA8), strict=True):
            depth = max(1, len(layers))
            if depth > gl.glGetIntegerv(gl.GL_MAX_ARRAY_TEXTURE_LAYERS):
                raise ValueError("GPU가 플레이어 텍스처 배열의 레이어 수를 지원하지 않는다.")
            gl.glBindTexture(gl.GL_TEXTURE_2D_ARRAY, name)
            storage_3d(gl.GL_TEXTURE_2D_ARRAY, levels, fmt, size, size, depth)
            for layer, path in layers.values():
                gl.glTexSubImage3D(gl.GL_TEXTURE_2D_ARRAY, 0, 0, 0, layer, size, size, 1,
                                   gl.GL_RGBA, gl.GL_UNSIGNED_BYTE, _texture(path, size))
            gl.glTexParameteri(gl.GL_TEXTURE_2D_ARRAY, gl.GL_TEXTURE_MIN_FILTER, gl.GL_LINEAR_MIPMAP_LINEAR)
            gl.glTexParameteri(gl.GL_TEXTURE_2D_ARRAY, gl.GL_TEXTURE_MAG_FILTER, gl.GL_LINEAR)
            gl.glGenerateMipmap(gl.GL_TEXTURE_2D_ARRAY)
            bytes_used += depth * 4 * sum((size >> level)**2 for level in range(levels))
        return bytes_used


def _geometry(asset, materials, skeleton, group):
    mesh, = asset.data["meshes"]
    vertices, indices = [], []
    base = 0
    labels = np.zeros(len(skeleton.indices), dtype=np.uint8)
    if group == "player":
        for bone, name in BODY_GROUP_BONES.items():
            if bone in skeleton.indices:
                labels[skeleton.indices[bone]] = VISIBILITY_GROUPS[name]
    else:
        labels.fill(VISIBILITY_GROUPS.get("back_weapon" if group == "back" else group, 0))
    for primitive in mesh["primitives"]:
        if primitive.get("mode", 4) != 4:
            raise ValueError("삼각형 glTF 메시가 필요하다.")
        data = asset.data["materials"][primitive["material"]]
        index = materials.add(asset, data, weapon=group == "akimbo")
        columns = [asset.array(primitive["attributes"][name]) for name in ATTRIBUTES]
        joints, weights = columns[4], columns[5]
        if index > np.iinfo(np.uint16).max or np.any(joints >= len(labels)):
            raise ValueError("메시 재질 또는 관절 인덱스가 지원 범위를 벗어났다.")
        dominant = joints[np.arange(len(joints)), weights.argmax(axis=1)].astype(np.intp)
        block = np.empty(len(columns[0]), dtype=VERTEX_DTYPE)
        for (name, *_), values in zip(VERTEX_LAYOUT[:len(ATTRIBUTES)], columns, strict=True):
            block[name] = values
        block["material"] = index
        block["group"] = labels[dominant]
        vertices.append(block)
        indices.append(asset.array(primitive["indices"]).ravel().astype(np.uint32) + base)
        base += len(block)
    return np.concatenate(vertices), np.concatenate(indices)


MESH_TEXTURE_UNITS = 4  # 색·재질 배열 0~1, 환경 2, 광원 깊이 3


def _save_mesh_raster_state(get_integer):
    """메시 패스가 바꾸는 텍스처 유닛·깊이·컬링 상태를 저장하고 복원 함수를 반환한다."""
    def read(name):
        value = ct.c_int()
        get_integer(name, ct.byref(value))
        return value.value

    active = read(gl.GL_ACTIVE_TEXTURE)
    textures = []
    for unit in range(MESH_TEXTURE_UNITS):
        gl.glActiveTexture(gl.GL_TEXTURE0 + unit)
        textures.append((read(gl.GL_TEXTURE_BINDING_2D), read(gl.GL_TEXTURE_BINDING_2D_ARRAY)))
    gl.glActiveTexture(active)
    enabled = [(flag, bool(gl.glIsEnabled(flag)))
               for flag in (gl.GL_DEPTH_TEST, gl.GL_CULL_FACE, gl.GL_POLYGON_OFFSET_FILL)]
    depth_func, depth_mask = read(gl.GL_DEPTH_FUNC), read(gl.GL_DEPTH_WRITEMASK)
    cull_mode, front_face = read(gl.GL_CULL_FACE_MODE), read(gl.GL_FRONT_FACE)
    clear_depth = (ct.c_float * 1)()
    gl.glGetFloatv(gl.GL_DEPTH_CLEAR_VALUE, clear_depth)

    def restore():
        for unit, (texture, array) in enumerate(textures):
            gl.glActiveTexture(gl.GL_TEXTURE0 + unit)
            gl.glBindTexture(gl.GL_TEXTURE_2D, texture)
            gl.glBindTexture(gl.GL_TEXTURE_2D_ARRAY, array)
        gl.glActiveTexture(active)
        for flag, value in enabled:
            (gl.glEnable if value else gl.glDisable)(flag)
        gl.glDepthFunc(depth_func)
        gl.glDepthMask(bool(depth_mask))
        gl.glCullFace(cull_mode)
        gl.glFrontFace(front_face)
        gl.glClearDepth(clear_depth[0])

    return restore


@contextmanager
def _mesh_bindings(get_integer, get_indexed, *, initializing=False):
    vao, fbo, ssbo = ct.c_int(), ct.c_int(), ct.c_int()
    matrix, material = ct.c_int(), ct.c_int()
    get_integer(gl.GL_VERTEX_ARRAY_BINDING, ct.byref(vao))
    get_integer(gl.GL_DRAW_FRAMEBUFFER_BINDING, ct.byref(fbo))
    get_integer(gl.GL_SHADER_STORAGE_BUFFER_BINDING, ct.byref(ssbo))
    get_indexed(gl.GL_SHADER_STORAGE_BUFFER_BINDING, 0, ct.byref(matrix))
    get_indexed(gl.GL_SHADER_STORAGE_BUFFER_BINDING, 1, ct.byref(material))
    if initializing:
        array, rbo = ct.c_int(), ct.c_int()
        get_integer(gl.GL_ARRAY_BUFFER_BINDING, ct.byref(array))
        get_integer(gl.GL_RENDERBUFFER_BINDING, ct.byref(rbo))
    restore_raster = _save_mesh_raster_state(get_integer)
    try:
        yield
    finally:
        gl.glBindBufferBase(gl.GL_SHADER_STORAGE_BUFFER, 0, matrix.value)
        gl.glBindBufferBase(gl.GL_SHADER_STORAGE_BUFFER, 1, material.value)
        gl.glBindBuffer(gl.GL_SHADER_STORAGE_BUFFER, ssbo.value)
        gl.glBindVertexArray(vao.value)
        gl.glBindFramebuffer(gl.GL_DRAW_FRAMEBUFFER, fbo.value)
        if initializing:
            gl.glBindBuffer(gl.GL_ARRAY_BUFFER, array.value)
            gl.glBindRenderbuffer(gl.GL_RENDERBUFFER, rbo.value)
        restore_raster()


class RuntimeMeshDraw:
    def __init__(self, groups, materials):
        self.skeletons, self.ranges, self.triangles = {}, {}, {}
        self.vao = self.vbo = self.ibo = 0
        vertex_blocks, index_blocks = [], []
        base = index_offset = bone_offset = 0
        for name, assets in groups.items():
            reference = MeshSkeleton(assets[0])
            if bone_offset + len(reference.indices) > np.iinfo(np.uint16).max + 1:
                raise ValueError("통합 메시의 관절 수가 16비트 인덱스 범위를 넘었다.")
            self.skeletons[name] = reference
            first_index = index_offset
            for asset in assets:
                skeleton = MeshSkeleton(asset)
                if (skeleton.indices != reference.indices or skeleton.parents != reference.parents
                        or not np.array_equal(skeleton.inverse_bind, reference.inverse_bind)):
                    raise ValueError("같은 메시 그룹의 골격과 바인드 행렬이 일치해야 한다.")
                vertices, indices = _geometry(asset, materials, skeleton, name)
                vertices["joints"] += bone_offset
                vertex_blocks.append(vertices)
                index_blocks.append(indices + base)
                base += len(vertices)
                index_offset += len(indices)
            count = index_offset - first_index
            self.ranges[name] = first_index, count, bone_offset
            self.triangles[name] = count // 3
            bone_offset += len(reference.indices)
        self.bones = bone_offset
        vertices, indices = np.concatenate(vertex_blocks), np.concatenate(index_blocks)
        self.index_type = gl.GL_UNSIGNED_INT
        if base <= np.iinfo(np.uint16).max + 1:
            indices = indices.astype(np.uint16)
            self.index_type = gl.GL_UNSIGNED_SHORT
        self.index_size = indices.itemsize
        self.storage_bytes = vertices.nbytes + indices.nbytes
        try:
            self.vao = gl.glGenVertexArrays(1)
            self.vbo, self.ibo = gl.glGenBuffers(2)
            gl.glBindVertexArray(self.vao)
            gl.glBindBuffer(gl.GL_ARRAY_BUFFER, self.vbo)
            gl.glBufferData(gl.GL_ARRAY_BUFFER, vertices.nbytes, vertices, gl.GL_STATIC_DRAW)
            gl.glBindBuffer(gl.GL_ELEMENT_ARRAY_BUFFER, self.ibo)
            gl.glBufferData(gl.GL_ELEMENT_ARRAY_BUFFER, indices.nbytes, indices, gl.GL_STATIC_DRAW)
            for location, (name, _, width, kind) in enumerate(VERTEX_LAYOUT):
                offset = VERTEX_DTYPE.fields[name][1]
                gl.glEnableVertexAttribArray(location)
                gl.glVertexAttribPointer(location, width, kind, False, vertices.strides[0], ct.c_void_p(offset))
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.vao:
            gl.glDeleteVertexArrays(1, [self.vao])
            self.vao = 0
        buffers = [name for name in (self.vbo, self.ibo) if name]
        if buffers:
            gl.glDeleteBuffers(len(buffers), buffers)
            self.vbo = self.ibo = 0


@dataclass(frozen=True, slots=True)
class RuntimeMeshPose:
    palettes: tuple
    hidden_groups: int = 0
    local_transforms: dict | None = None
    joint_matrices: np.ndarray | None = None


class PicoRuntimeMesh:
    def __init__(self, pico, catalog, lighting, projection, quality, timings, *, texture_size=None, upscale_aa="off",
                 enemy=False, bicubic_upscale=False):
        self.pico = pico
        self.timings = timings
        self.mesh_scope = "enemy.mesh" if enemy else "player.mesh"
        self.pass_ = None
        self.ground_pass = None
        self.smaa = self.bicubic = None
        self.target = self.fbo = self.depth = 0
        self.light_fbo = self.light_depth = 0
        self.buffers = self.maps = ()
        self.geometry = None
        self.instance_batch = None
        self.echo_cache = OrderedDict()
        self.echo_atlas = None
        self.echo_composites = 0
        self.draws = 0
        self.body_draws = self.echo_draws = self.missile_draws = 0
        self.shadow_draws = 0
        self.storage_bytes = 0
        self.motion_cache = {}
        self.prepared = self.shadowed = self.depth_pose = None
        self._destination_key = self._destination_rect = None
        self._akimbo_joint_indices = None
        lighting = Path(lighting)
        self.light = json.loads(lighting.read_text(encoding="utf-8"))
        self.environment_cache = self.environment_key = None
        self.source = source = Path(catalog).resolve()
        self.catalog = json.loads(source.read_text(encoding="utf-8"))
        if self.catalog["version"] != 1:
            raise ValueError("지원하지 않는 플레이어 메시 카탈로그다.")
        data = projection
        camera = data["surface_camera"]
        forward = np.subtract(camera["target"], camera["position"])
        self.forward = forward / np.linalg.norm(forward)
        right = (-self.forward[1], self.forward[0], 0)
        self.right = right / np.linalg.norm(right)
        self.up = np.cross(self.forward, self.right)
        self.pixel_scale = data["pixel_scale"]
        self.pixels_per_meter = data["size"][0] * 100 / camera["width_cm"]
        self.size = tuple(data["size"])
        self.pivot = tuple(data["pivot_top_left"])
        cm_per_pixel = 100 / self.pixels_per_meter
        right = self.right * cm_per_pixel
        down = -self.up * cm_per_pixel
        origin = -right * self.pivot[0] - down * self.pivot[1]
        self.ground_axes = (("groundRight", right), ("groundDown", down),
                            ("groundOrigin", origin), ("groundForward", self.forward))
        self.texture_size = texture_size or QUALITY_SIZE[quality]
        if self.texture_size not in (256, 512):
            raise ValueError("런타임 메시 텍스처는 256 또는 512 해상도를 지원한다.")
        self.shadow_size = SHADOW_SIZE[quality]
        light = np.array(self.light["key_position"][:3])
        to_light = light - (0, 0, 220)
        distance = np.linalg.norm(to_light)
        axis = to_light / distance
        horizontal = np.cross((0, 0, 1), axis)
        horizontal /= np.linalg.norm(horizontal)
        vertical = np.cross(axis, horizontal)
        self.light_axes = tuple((*v, -np.dot(v, light)) for v in
                                (horizontal * (2 * distance / 1500), vertical * (2 * distance / 1500), -axis))
        self.light_range = (distance, 2 / 1500)
        def package_path(relative):
            path = (source.parent / relative).resolve()
            if not path.is_relative_to(source.parent.resolve()):
                raise ValueError(f"메시 또는 동작이 카탈로그 밖을 가리킨다. {relative}")
            return path

        self.motion_paths = {name: package_path(path) for name, path in self.catalog["motions"].items()}
        self.materials = MeshMaterials()
        try:
            self.get_integer = bind_gl(pico, "glGetIntegerv", None, [ct.c_uint, ct.POINTER(ct.c_int)])
            self.get_indexed = bind_gl(pico, "glGetIntegeri_v", None, [ct.c_uint, ct.c_uint, ct.POINTER(ct.c_int)])
            self.submit_elements = bind_gl(pico, "glDrawElements", None,
                                           [ct.c_uint, ct.c_int, ct.c_uint, ct.c_void_p])
            self.update_buffer = bind_gl(pico, "glBufferSubData", None,
                                          [ct.c_uint, ct.c_ssize_t, ct.c_ssize_t, ct.c_void_p])
            self.allocate_buffer = bind_gl(pico, "glBufferData", None,
                                            [ct.c_uint, ct.c_ssize_t, ct.c_void_p, ct.c_uint])
            # PyOpenGL이 이 함수들을 찾을 때 쓰는 확장 문자열 조회는 Core에서 오류다.
            self.storage_2d = bind_gl(pico, "glTexStorage2D", None, [ct.c_uint, ct.c_int, ct.c_uint, ct.c_int, ct.c_int])
            self.storage_3d = bind_gl(pico, "glTexStorage3D", None,
                                       [ct.c_uint, ct.c_int, ct.c_uint, ct.c_int, ct.c_int, ct.c_int])
            self.environment_cache = AtlasTextureCache(pico, timings=timings, synchronize_upload=False)
            self.environment_key, environment = self.environment_cache.acquire(self.light["environment"], lighting.parent)
            self.pass_ = SdlOpenGLPass(pico, vertex_shader=VERTEX, fragment_shader=FRAGMENT, extra_uniforms=UNIFORMS)
            self.ground_pass = TexturedQuadPass(pico, fragment_shader=GROUND_FRAGMENT,
                extra_uniforms=(*SHADOW_UNIFORMS, "groundOrigin", "groundRight", "groundDown", "groundForward",
                                "opacity", "softness"))
            with self.pass_.batch(), _mesh_bindings(self.get_integer, self.get_indexed, initializing=True):
                if pico.SDL_GL_BindTexture(environment["texture"], None, None):
                    raise RuntimeError("플레이어 환경 텍스처를 OpenGL과 연결할 수 없다.")
                self.environment = gl.glGetIntegerv(gl.GL_TEXTURE_BINDING_2D)
                group_names = ("enemy",) if enemy else ("player", "back", "akimbo", "missile")
                groups = {name: [GltfAsset(package_path(path)) for path in self.catalog["meshes"][name]]
                          for name in group_names}
                self.geometry = RuntimeMeshDraw(groups, self.materials)
                self.maps = tuple(gl.glGenTextures(2))
                self.storage_bytes = self.materials.upload(self.maps, self.texture_size, self.storage_3d)
                self.storage_bytes += self.geometry.storage_bytes
                self.buffers = tuple(gl.glGenBuffers(2))
                matrix, material = self.buffers
                self.palette_upload = np.zeros((self.geometry.bones, 4, 4), dtype=np.float32)
                rows = np.array(self.materials.rows, dtype=np.float32)
                for name, size, values, mode in ((matrix, self.palette_upload.nbytes, None, gl.GL_STREAM_DRAW),
                                                 (material, rows.nbytes, rows, gl.GL_STATIC_DRAW)):
                    gl.glBindBuffer(gl.GL_SHADER_STORAGE_BUFFER, name)
                    gl.glBufferData(gl.GL_SHADER_STORAGE_BUFFER, size, values, mode)
                    self.storage_bytes += size
                self._target()
                self._shadow_target()
                self._set_mesh_constants()
            with self.ground_pass.batch():
                uniforms = self.ground_pass.uniforms
                self._light_projection(uniforms)
                for name, axis in self.ground_axes:
                    gl.glUniform4f(uniforms[name], *axis, 0)
                gl.glUniform1i(uniforms["lightDepth"], 0)
            if bicubic_upscale or upscale_aa == "smaa":
                from .bicubic import acquire_sampler

                self.bicubic = acquire_sampler(pico)
            if upscale_aa == "smaa":
                from .smaa import Smaa1x

                self.smaa = Smaa1x(pico)
            for name in self.motion_paths:
                mesh = "enemy" if enemy else {"back_deploy": "back", "missile": "missile"}.get(name, "player")
                self.motion(name, mesh)
        except BaseException:
            self.close()
            raise

    def _target(self):
        p = self.pico
        self.target = p.SDL_CreateTexture(p.renderer, p.SDL_PIXELFORMAT_RGBA32, p.SDL_TEXTUREACCESS_TARGET, *self.size)
        if not self.target:
            raise RuntimeError("플레이어 메시의 색상 타깃을 생성할 수 없다.")
        p.SDL_SetTextureBlendMode(self.target, p.SDL_BLENDMODE_BLEND)
        self.fbo = gl.glGenFramebuffers(1)
        self.depth = gl.glGenRenderbuffers(1)
        gl.glBindFramebuffer(gl.GL_DRAW_FRAMEBUFFER, self.fbo)
        if p.SDL_GL_BindTexture(self.target, None, None):
            raise RuntimeError("플레이어 메시 타깃을 OpenGL과 연결할 수 없다.")
        color = gl.glGetIntegerv(gl.GL_TEXTURE_BINDING_2D)
        gl.glFramebufferTexture2D(gl.GL_DRAW_FRAMEBUFFER, gl.GL_COLOR_ATTACHMENT0, gl.GL_TEXTURE_2D, color, 0)
        gl.glBindRenderbuffer(gl.GL_RENDERBUFFER, self.depth)
        gl.glRenderbufferStorage(gl.GL_RENDERBUFFER, gl.GL_DEPTH_COMPONENT24, *self.size)
        gl.glFramebufferRenderbuffer(gl.GL_DRAW_FRAMEBUFFER, gl.GL_DEPTH_ATTACHMENT, gl.GL_RENDERBUFFER, self.depth)
        if gl.glCheckFramebufferStatus(gl.GL_DRAW_FRAMEBUFFER) != gl.GL_FRAMEBUFFER_COMPLETE:
            raise RuntimeError("플레이어 메시의 깊이 타깃을 구성할 수 없다.")
        self.storage_bytes += self.size[0] * self.size[1] * 8

    def _shadow_target(self):
        self.light_depth = gl.glGenTextures(1)
        gl.glBindTexture(gl.GL_TEXTURE_2D, self.light_depth)
        self.storage_2d(gl.GL_TEXTURE_2D, 1, gl.GL_DEPTH_COMPONENT24, self.shadow_size, self.shadow_size)
        for option, value in ((gl.GL_TEXTURE_MIN_FILTER, gl.GL_NEAREST), (gl.GL_TEXTURE_MAG_FILTER, gl.GL_NEAREST),
                              (gl.GL_TEXTURE_WRAP_S, gl.GL_CLAMP_TO_EDGE), (gl.GL_TEXTURE_WRAP_T, gl.GL_CLAMP_TO_EDGE)):
            gl.glTexParameteri(gl.GL_TEXTURE_2D, option, value)
        self.light_fbo = gl.glGenFramebuffers(1)
        gl.glBindFramebuffer(gl.GL_DRAW_FRAMEBUFFER, self.light_fbo)
        gl.glDrawBuffer(gl.GL_NONE)
        gl.glFramebufferTexture2D(gl.GL_DRAW_FRAMEBUFFER, gl.GL_DEPTH_ATTACHMENT, gl.GL_TEXTURE_2D, self.light_depth, 0)
        if gl.glCheckFramebufferStatus(gl.GL_DRAW_FRAMEBUFFER) != gl.GL_FRAMEBUFFER_COMPLETE:
            raise RuntimeError("플레이어 메시의 광원 깊이 타깃 구성이 실패했다.")
        self.storage_bytes += self.shadow_size**2 * 4

    def motion(self, name, mesh="player"):
        if name not in self.motion_paths:
            return None
        key = (self.motion_paths[name], mesh)
        if key not in self.motion_cache:
            self.motion_cache[key] = SkinMotion.load(GltfAsset(key[0]), self.geometry.skeletons[mesh])
        return self.motion_cache[key]

    def has_body_motion(self, name):
        return name in self.motion_paths and name not in ("back_deploy", "missile")

    def body(self, name, seconds, loop, angles, *, second_loadout=False, lower=None, upper_held=(), back=None,
             group_visibility=None):
        with self.timings.scope("player.mesh.pose"):
            skeleton = self.geometry.skeletons["player"]
            motion = self.motion(name)
            if lower:
                lower = (self.motion(lower[0]), *lower[1:])
            matrices = skeleton.posed(motion, seconds, loop, *angles, lower=lower, upper_held=upper_held)
            self.joint_positions = matrices[:, :3, 3].copy()
            visible = dict.fromkeys(("sword", "gun", "scabbard"), not second_loadout)
            visible.update(akimbo=second_loadout, back_weapon=back is not None, old_back_mount=back is None)
            if group_visibility and any(group not in VISIBILITY_GROUPS or type(flag) is not bool
                                        for group, flag in group_visibility.items()):
                raise ValueError("플레이어 메시 그룹의 이름과 bool 가시성이 필요하다.")
            visible.update(group_visibility or {})
            hidden = sum(VISIBILITY_GROUPS[group] for group, flag in visible.items() if not flag)
            palettes = [("player", skeleton.palette(matrices))]
            if visible["akimbo"]:
                attachment = self.geometry.skeletons["akimbo"]
                if self._akimbo_joint_indices is None:
                    self._akimbo_joint_indices = [skeleton.indices[bone] for bone in attachment.indices]
                palettes.append(("akimbo", attachment.palette(matrices[self._akimbo_joint_indices])))
            if visible["back_weapon"]:
                home = matrices[skeleton.indices["waist"], :3, 3]
                attachment = self.geometry.skeletons["back"]
                motion = self.motion("back_deploy", "back")
                pose = attachment.posed(motion, motion.duration_seconds * (back or 0), False, angles[0], angles[0])
                pose[:, :3, 3] += home - pose[attachment.indices["waist"], :3, 3]
                palettes.append(("back", attachment.palette(pose)))
        return RuntimeMeshPose(tuple(palettes), hidden)

    def missile(self, yaw):
        skeleton = self.geometry.skeletons["missile"]
        motion = self.motion("missile", "missile")
        pose = skeleton.posed(motion, 0., False, yaw, yaw)
        return RuntimeMeshPose((("missile", skeleton.palette(pose)),))

    def enemy_body(self, name, seconds, loop, yaw, *, blend_from=None, weight=1):
        with self.timings.scope("enemy.mesh.pose"):
            skeleton = self.geometry.skeletons["enemy"]
            motion = self.motion(name, "enemy")
            local = motion.sample(seconds, loop)
            if blend_from is not None:
                local = blend_skin_pose(blend_from, local, weight)
            pose = yaw_matrix(yaw) @ skeleton.world_pose(local)
            return RuntimeMeshPose((("enemy", skeleton.palette(pose)),),
                                   local_transforms=local, joint_matrices=pose)

    def enemy_bodies(self, requests):
        if len(requests) < 2:
            return [self.enemy_body(name, seconds, name == "move", yaw, blend_from=source, weight=weight)
                    for name, seconds, yaw, source, weight in requests]
        with self.timings.scope("enemy.mesh.pose"):
            skeleton = self.geometry.skeletons["enemy"]
            local = {key: np.empty((len(requests), *values.shape), dtype=values.dtype)
                     for key, values in skeleton.bind_pose.items()}
            groups, crossfades = {}, []
            for index, (name, seconds, _, source, weight) in enumerate(requests):
                groups.setdefault(name, []).append((index, seconds))
                if source is not None:
                    crossfades.append((index, source, weight))
            for name, rows in groups.items():
                indices, seconds = zip(*rows, strict=True)
                motion = self.motion(name, "enemy")
                if len(rows) == 1:
                    for key, values in motion.sample(seconds[0], name == "move").items():
                        local[key][indices[0]] = values
                else:
                    for key, values in motion.sample_many(seconds, name == "move").items():
                        local[key][list(indices)] = values
            if crossfades:
                indices, sources, weights = zip(*crossfades, strict=True)
                indices = list(indices)
                first = {key: np.stack([source[key] for source in sources]) for key in local}
                second = {key: values[indices] for key, values in local.items()}
                weights = np.asarray(weights, dtype=np.float32)[:, None, None]
                for key, values in blend_skin_pose(first, second, weights).items():
                    local[key][indices] = values
            turns = np.stack([yaw_matrix(row[2]) for row in requests])
            matrices = turns[:, None] @ skeleton.world_pose(local)
            palettes = skeleton.palette(matrices)
            return [RuntimeMeshPose((("enemy", palette),), local_transforms={key: values[index]
                                      for key, values in local.items()}, joint_matrices=pose)
                    for index, (palette, pose) in enumerate(zip(palettes, matrices, strict=True))]

    def enemy_anchor(self, pose, bone, offset_m):
        joint = self.geometry.skeletons["enemy"].indices[bone]
        transform = pose.joint_matrices[joint]
        point = (transform[:3, :3] @ offset_m + transform[:3, 3])[[0, 2, 1]]
        factor = self.pixels_per_meter * self.pixel_scale
        return np.dot(self.right, point) * factor, -np.dot(self.up, point) * factor

    def anchor(self, bone):
        skeleton = self.geometry.skeletons["player"]
        point = self.joint_positions[skeleton.indices[bone], [0, 2, 1]]
        factor = self.pixels_per_meter * self.pixel_scale
        return np.dot(self.right, point) * factor, -np.dot(self.up, point) * factor

    def _light_projection(self, uniforms):
        for name, values in zip(("surfaceLightRight", "surfaceLightUp", "surfaceLightForward"), self.light_axes, strict=True):
            gl.glUniform4f(uniforms[name], *values)
        gl.glUniform2f(uniforms["surfaceLightRange"], *self.light_range)

    def _set_mesh_constants(self):
        uniforms = self.pass_.uniforms
        self._light_projection(uniforms)
        gl.glUniform1f(uniforms["shadowTexel"], 1 / self.shadow_size)
        gl.glUniform2f(uniforms["pivot"], *self.pivot)
        gl.glUniform1f(uniforms["pixelsPerMeter"], self.pixels_per_meter)
        for name, axis in (("rightAxis", self.right), ("upAxis", self.up), ("forwardAxis", self.forward)):
            gl.glUniform3f(uniforms[name], *axis)
        for unit, name in enumerate(("colorMaps", "dataMaps", "pbrEnvironment", "lightDepth")):
            gl.glUniform1i(uniforms[name], unit)
        for key, name in (("pbrEnvironmentSize", "environment_size"), ("pbrKeyPosition", "key_position"),
                          ("pbrKeyColor", "key_color"), ("pbrKeyDirection", "key_direction")):
            gl.glUniform4f(uniforms[key], *self.light[name])
        gl.glUniform1f(uniforms["pbrExposure"], self.light["exposure"])

    def _draw_pose(self, draws):
        if draws is not self.prepared:
            spans = []
            for name, palette in draws.palettes:
                start, count, bone = self.geometry.ranges[name]
                spans.append((start, start + count))
                self.palette_upload[bone:bone + len(palette)] = palette.transpose(0, 2, 1)
            self.prepared_span = min(span[0] for span in spans), max(span[1] for span in spans)
            values = self.palette_upload
            gl.glBindBuffer(gl.GL_SHADER_STORAGE_BUFFER, self.buffers[0])
            self.allocate_buffer(gl.GL_SHADER_STORAGE_BUFFER, values.nbytes, None, gl.GL_STREAM_DRAW)
            self.update_buffer(gl.GL_SHADER_STORAGE_BUFFER, 0, values.nbytes, values.ctypes.data)
            self.prepared = draws
        for index, name in enumerate(self.buffers):
            gl.glBindBufferBase(gl.GL_SHADER_STORAGE_BUFFER, index, name)
        gl.glBindVertexArray(self.geometry.vao)
        gl.glUniform1i(self.pass_.uniforms["hiddenGroups"], draws.hidden_groups)
        start, end = self.prepared_span
        self.submit_elements(gl.GL_TRIANGLES, end - start, self.geometry.index_type,
                             start * self.geometry.index_size)
        return 1

    def _begin_target(self, framebuffer, size):
        gl.glBindFramebuffer(gl.GL_DRAW_FRAMEBUFFER, framebuffer)
        gl.glViewport(0, 0, *size)
        for state in (gl.GL_BLEND, gl.GL_CULL_FACE, gl.GL_SCISSOR_TEST):
            gl.glDisable(state)
        gl.glEnable(gl.GL_DEPTH_TEST)
        gl.glDepthFunc(gl.GL_LESS)
        gl.glDepthMask(True)
        gl.glClearBufferfv(gl.GL_DEPTH, 0, (1.,))

    def _destination(self, x, y, scale):
        key = x, y, scale
        if key != self._destination_key:
            factor = scale * self.pixel_scale
            self._destination_rect = self.pico.SDL_Rect(
                round(x - self.pivot[0] * factor), round(y - self.pivot[1] * factor),
                round(self.size[0] * factor), round(self.size[1] * factor))
            self._destination_key = key
        return self._destination_rect

    def draw_shadow(self, draws, x, y, scale, opacity, softness, *, reuse_for_body=True):
        if draws is not self.depth_pose:
            with self.timings.scope(self.mesh_scope + ".shadow_depth"), self.pass_.batch(), _mesh_bindings(self.get_integer, self.get_indexed):
                self._begin_target(self.light_fbo, (self.shadow_size, self.shadow_size))
                gl.glUniform1i(self.pass_.uniforms["depthOnly"], 1)
                self.shadow_draws += self._draw_pose(draws)
            self.depth_pose = draws
        self.shadowed = draws if reuse_for_body else None
        shader = self.ground_pass
        size = self.size
        with self.timings.scope(self.mesh_scope + ".shadow_ground"), shader.batch():
            uniforms = shader.uniforms
            gl.glUniform1f(uniforms["opacity"], opacity)
            gl.glUniform1f(uniforms["softness"], max(.5, softness * .55) / self.shadow_size)
            gl.glBindTexture(gl.GL_TEXTURE_2D, self.light_depth)
            shader.draw(None, size, self.pico.SDL_Rect(0, 0, *size), self._destination(x, y, scale))

    def _color_state(self, energy_color, *, self_shadow=False, rim=(0., 0., 0., 0.), fade=None,
                     tint=(1., 1., 1.), tint_mix=0., brightness=1.):
        uniforms = self.pass_.uniforms
        gl.glColorMask(True, True, True, True)
        gl.glClearBufferfv(gl.GL_COLOR, 0, (0., 0., 0., 0.))
        gl.glUniform1i(uniforms["depthOnly"], 0)
        gl.glUniform2f(uniforms["outputSize"], *self.size)
        gl.glUniform4f(uniforms["echoColor"], *tint, tint_mix)
        gl.glUniform1f(uniforms["echoBrightness"], brightness)
        gl.glUniform1f(uniforms["shadowOn"], float(self_shadow))
        gl.glActiveTexture(gl.GL_TEXTURE3)
        gl.glBindTexture(gl.GL_TEXTURE_2D, self.light_depth)
        gl.glUniform3f(uniforms["energyColor"], *energy_color)
        gl.glUniform4f(uniforms["rimLight"], *rim)
        color, effect, *_ = fade or ((0., 0., 0.), 0., 0.)
        gl.glUniform4f(uniforms["weaponEffect"], *color, effect)
        for i, texture in enumerate(self.maps):
            gl.glActiveTexture(gl.GL_TEXTURE0 + i)
            gl.glBindTexture(gl.GL_TEXTURE_2D_ARRAY, texture)
        gl.glActiveTexture(gl.GL_TEXTURE2)
        gl.glBindTexture(gl.GL_TEXTURE_2D, self.environment)

    def paint(self, draws, x, y, scale, *, energy_color=(1., 1., 1.), rim=(0., 0., 0., 0.), fade=None,
              opacity=1., tint=(1., 1., 1.), tint_mix=0., brightness=1.):
        p = self.pico
        with self.timings.scope(self.mesh_scope + ".submit"), self.pass_.batch(), _mesh_bindings(self.get_integer, self.get_indexed):
            self._begin_target(self.fbo, self.size)
            self._color_state(energy_color, self_shadow=draws is self.shadowed, rim=rim, fade=fade,
                              tint=tint, tint_mix=tint_mix, brightness=brightness)
            submissions = self._draw_pose(draws)
            self.draws += submissions
            if draws.palettes[0][0] == "missile":
                self.missile_draws += submissions
            elif opacity < 1:
                self.echo_draws += submissions
            else:
                self.body_draws += submissions
        dst = self._destination(x, y, scale)
        if self.bicubic is not None and opacity == 1 and draws.palettes[0][0] in ("player", "enemy"):
            with self.timings.scope(self.mesh_scope + ".upscale"):
                source = p.SDL_Rect(0, 0, *self.size)
                if self.smaa is None:
                    self.bicubic.draw(self.target, self.size, source, dst, premultiplied=True)
                else:
                    from .part_upscale import render_target

                    sx, sy = ct.c_float(), ct.c_float()
                    p.SDL_RenderGetScale(p.renderer, ct.byref(sx), ct.byref(sy))
                    pixels = max(1, ceil(dst.w * sx.value)), max(1, ceil(dst.h * sy.value))
                    self.smaa.draw(self.bicubic, self.target, self.size, source, dst, pixels, render_target)
            return
        if opacity < 1:
            p.SDL_SetTextureAlphaMod(self.target, round(opacity * 255))
        try:
            p.SDL_RenderCopy(p.renderer, self.target, None, ct.byref(dst))
        finally:
            if opacity < 1:
                p.SDL_SetTextureAlphaMod(self.target, 255)

    def paint_cached_echo(self, echo, name, seconds, angles, x, y, scale, *, back, group_visibility,
                          energy_color, opacity, tint, tint_mix, brightness):
        """고정 잔상의 포즈와 PBR 출력을 한 번 만들고 수명 동안 재사용한다."""
        from .part_upscale import render_target

        pico = self.pico
        token = id(echo)
        state = (back, tuple(sorted((group_visibility or {}).items())), tuple(energy_color))
        entry = self.echo_cache.get(token)
        if entry is None or entry[0] is not echo:
            if self.echo_atlas is None:
                self.echo_atlas = pico.SDL_CreateTexture(pico.renderer, pico.SDL_PIXELFORMAT_RGBA32,
                                                        pico.SDL_TEXTUREACCESS_TARGET,
                                                        self.size[0] * 4, self.size[1] * 2)
                if not self.echo_atlas:
                    raise RuntimeError("검 잔상 캐시 아틀라스를 생성할 수 없다.")
                pico.SDL_SetTextureBlendMode(self.echo_atlas, pico.SDL_BLENDMODE_BLEND)
            used = {record[2] for record in self.echo_cache.values()}
            slot = next((index for index in range(8) if index not in used), None)
            if slot is None:
                _, (_, _, slot) = self.echo_cache.popitem(last=False)
            entry = (echo, None, slot)
            self.echo_cache[token] = entry
        slot = entry[2]
        if entry[1] != state:
            try:
                draws = self.body(name, seconds, False, angles, upper_held=("weapon_sword",),
                                  back=back, group_visibility=group_visibility)
                with self.timings.scope(self.mesh_scope + ".echo_prepare"), self.pass_.batch(), _mesh_bindings(
                        self.get_integer, self.get_indexed):
                    self._begin_target(self.fbo, self.size)
                    self._color_state(energy_color, tint=tint, tint_mix=tint_mix)
                    submissions = self._draw_pose(draws)
                    self.draws += submissions
                    self.echo_draws += submissions
                with render_target(pico, self.echo_atlas, clear=False):
                    pico.SDL_SetTextureBlendMode(self.target, pico.SDL_BLENDMODE_NONE)
                    try:
                        cell = pico.SDL_Rect((slot % 4) * self.size[0], (slot // 4) * self.size[1], *self.size)
                        if pico.SDL_RenderCopy(pico.renderer, self.target, None, ct.byref(cell)):
                            raise RuntimeError("검 잔상 캐시 복사에 실패했다.")
                    finally:
                        pico.SDL_SetTextureBlendMode(self.target, pico.SDL_BLENDMODE_BLEND)
            except BaseException:
                self.echo_cache.pop(token, None)
                raise
            self.echo_cache[token] = (echo, state, slot)
        self.echo_cache.move_to_end(token)
        modulation = round(max(0., min(1., brightness)) * 255)
        pico.SDL_SetTextureColorMod(self.echo_atlas, modulation, modulation, modulation)
        pico.SDL_SetTextureAlphaMod(self.echo_atlas, round(max(0., min(1., opacity)) * 255))
        destination = self._destination(x, y, scale)
        source = pico.SDL_Rect((slot % 4) * self.size[0], (slot // 4) * self.size[1], *self.size)
        if pico.SDL_RenderCopy(pico.renderer, self.echo_atlas, ct.byref(source), ct.byref(destination)):
            raise RuntimeError("검 잔상 화면 합성에 실패했다.")
        self.echo_composites += 1

    def prune_echo_cache(self, echoes):
        active = {id(echo) for echo in echoes}
        for token in tuple(self.echo_cache):
            if token not in active:
                self.echo_cache.pop(token)

    def clear_echo_cache(self, *, release=False):
        self.echo_cache.clear()
        if release and self.echo_atlas is not None:
            self.pico.SDL_DestroyTexture(self.echo_atlas)
            self.echo_atlas = None

    def report(self):
        echo_bytes = self.size[0] * self.size[1] * 32 if self.echo_atlas else 0
        return {"source": str(self.source), "draws": self.draws,
                "gpu_storage_bytes": self.storage_bytes + echo_bytes,
                "body_draws": self.body_draws, "echo_draws": self.echo_draws,
                "echo_composites": self.echo_composites, "missile_draws": self.missile_draws,
                "shadow_draws": self.shadow_draws, "texture_size": self.texture_size,
                "shadow_size": self.shadow_size,
                "upscale_aa": "smaa" if self.smaa is not None else "off",
                "upscale_aa_gpu_storage_bytes": self.smaa.storage_bytes if self.smaa is not None else 0,
                "motion_cpu_storage_bytes": sum(motion.storage_bytes for motion in self.motion_cache.values()),
                "motion_clips": len(self.motion_cache),
                "echo_cache_storage_bytes": echo_bytes,
                "material_layers": [len(paths) for paths in self.materials.paths],
                "triangles": self.geometry.triangles.copy(),
                "instance_batch": self.instance_batch.report() if self.instance_batch is not None else None}

    def close(self):
        self.clear_echo_cache(release=True)
        if self.instance_batch is not None:
            self.instance_batch.close()
            self.instance_batch = None
        if self.smaa is not None:
            self.smaa.close()
            self.smaa = None
        if self.bicubic is not None:
            self.bicubic.release()
            self.bicubic = None
        if self.geometry is not None:
            self.geometry.close()
            self.geometry = None
        if self.maps:
            gl.glDeleteTextures(self.maps)
            self.maps = ()
        if self.buffers:
            gl.glDeleteBuffers(len(self.buffers), self.buffers)
            self.buffers = ()
        if self.depth:
            gl.glDeleteRenderbuffers(1, [self.depth])
            self.depth = 0
        if self.light_fbo:
            gl.glDeleteFramebuffers(1, [self.light_fbo])
            self.light_fbo = 0
        if self.light_depth:
            gl.glDeleteTextures([self.light_depth])
            self.light_depth = 0
        if self.fbo:
            gl.glDeleteFramebuffers(1, [self.fbo])
            self.fbo = 0
        if self.target:
            self.pico.SDL_DestroyTexture(self.target)
            self.target = 0
        if self.pass_ is not None:
            self.pass_.close()
            self.pass_ = None
        if self.ground_pass is not None:
            self.ground_pass.close()
            self.ground_pass = None
        if self.environment_key is not None:
            self.environment_cache.release(self.environment_key)
            self.environment_key = None
