"""인간형에만 적용하는 변경 부하 셰이더 진단. 기본 렌더 경로에는 연결하지 않는다."""

from hashlib import sha256
import os
from time import perf_counter_ns


VARIANTS = ("reference", "control", "no_material", "no_environment", "no_textures",
            "simple_pbr", "simple_pbr_no_textures", "depth_dedicated_full", "depth_minimal", "depth_sparse_weights", "depth_no_clip",
            "depth_no_write", "bicubic_one_sample", "bicubic_no_samples", "bicubic_no_blend")


def replace_once(source, before, after):
    if source.count(before) != 1:
        raise ValueError("진단 셰이더의 원본 경계가 바뀌었다.")
    return source.replace(before, after, 1)


def mesh_fragment(source):
    source = replace_once(source, b"#define COAT", b"""#define COAT
uniform int diagMaterialConstant, diagEnvironmentConstant, diagSimplePbr;
uniform vec4 diagConstant;""")
    source = replace_once(source, b"return layer<0.0 ? fallback : texture(maps,vec3(texel,layer));",
        b"""if (layer<0.0) return fallback;
    if (diagMaterialConstant!=0) return diagConstant+vec4(fract(texel)*0.000001,0,0);
    return texture(maps,vec3(texel,layer));""")
    source = replace_once(source, b"vec3 encoded=texture2D(pbrEnvironment,uv).rgb;", b"""vec3 encoded;
    if (diagEnvironmentConstant!=0) encoded=diagConstant.rgb+vec3(uv*0.000001,0);
    else encoded=texture2D(pbrEnvironment,uv).rgb;""")
    anchor = b"    float metal=attributes.r;"
    source = replace_once(source, anchor, b"""    if (diagSimplePbr!=0) {
        float rough=clamp(attributes.g,0.045,1.0), band=rough*5.0;
        vec3 reflection=reflect(-viewDirection,normal);
        vec3 env=sampleEnvironment(normal,6.0)+mix(sampleEnvironment(reflection,floor(band)),
            sampleEnvironment(reflection,ceil(band)),fract(band));
        if (coat.x>0.0) {
            float cb=clamp(coat.y,0.02,1.0)*5.0;
            env+=coat.x*mix(sampleEnvironment(reflection,floor(cb)),
                sampleEnvironment(reflection,ceil(cb)),fract(cb));
        }
        // Preserve sample count, directions and material dependencies.
        return linearToSrgb(base*0.1+env*0.05+abs(normal)*0.001+attributes*0.001
            +vec3(coat,shadow)*0.001+abs(position)*0.00000001);
    }
""" + anchor)
    return source


def depth_vertex(source):
    first = source.index(b"void main() {")
    return source[:first] + b"""void main() {
    ivec4 j=ivec4(joints)+gl_InstanceID*instanceBones;
    mat4 skin=bones[j.x]*weights.x+bones[j.y]*weights.y+bones[j.z]*weights.z+bones[j.w]*weights.w;
    vec3 p=(skin*vec4(position,1.0)).xzy;
    gl_Position=tilePosition(surfaceLightClip(p*100.0));
}
"""


def bicubic_fragment(source):
    source = replace_once(source, b"uniform sampler2D artwork;", b"""uniform sampler2D artwork;
uniform int diagOneSample, diagNoSamples;
uniform vec4 diagConstant;""")
    source = replace_once(source, b"vec4 s=texture2D(artwork,pixel/atlasSize);", b"""vec4 s;
        if(diagNoSamples!=0) s=diagConstant+vec4(pixel/atlasSize*0.000001,0,0);
        else s=texture2D(artwork,pixel/atlasSize);""")
    source = replace_once(source, b"void main() {", b"""void main() {
    if (diagOneSample!=0) {
        vec2 pixel=clamp(texel,frameBounds.xy+0.5,frameBounds.zw-0.5);
        vec4 s=texture2D(artwork,pixel/atlasSize);
        float alpha=clamp(s.a,0.0,1.0);
        vec3 rgb=alpha>0.00001 ? clamp(s.rgb,0.0,alpha)/alpha : vec3(0.0);
        gl_FragColor=vec4(rgb*modulation.rgb,alpha*modulation.a);
        return;
    }""")
    return source


class HumanoidShaderProbe:
    def __init__(self, stage_probe, variant):
        if variant not in VARIANTS:
            raise ValueError("지원하지 않는 인간형 셰이더 진단")
        self.stage_probe, self.variant = stage_probe, variant
        self.owned = []
        self.runtime_overhead_ns = 0
        self.metadata = {}
        self.capture_dir = os.environ.get('FDRIVE_SHADER_CAPTURE')
        self.capture_ns = 0
        self.captures = []

    def capture(self, label, batch=None, rows=None, shadow=False):
        """600프레임 전용 읽기 되돌림. 성능 실행과 분리하고 비용을 따로 기록한다."""
        owner = self.stage_probe.owner
        if (not self.capture_dir or os.environ.get('FDRIVE_SHADER_CAPTURE_TARGETS') == '0'
                or owner.owner.frames != 600 or not owner.collecting):
            return
        from pathlib import Path
        import numpy as np
        from OpenGL import GL
        from ferrial_drive.diagnostics.part_motion_check import read_pixels
        started = perf_counter_ns()
        folder = Path(self.capture_dir)
        folder.mkdir(parents=True, exist_ok=True)
        stem = f'{len(self.captures):02d}_{label}'
        item = {'name':stem, 'frame':600}
        if batch is not None:
            previous = int(GL.glGetIntegerv(GL.GL_READ_FRAMEBUFFER_BINDING))
            size = batch.shadow_size if shadow else batch.color_size
            GL.glBindFramebuffer(GL.GL_READ_FRAMEBUFFER, batch.shadow_fbo if shadow else batch.color_fbo)
            try:
                depth = np.empty((size[1],size[0]),dtype=np.float32)
                GL.glReadPixels(0,0,*size,GL.GL_DEPTH_COMPONENT,GL.GL_FLOAT,depth)
                np.save(folder/(stem+'_depth.npy'),depth)
                if not shadow:
                    color = np.empty((size[1],size[0],4),dtype=np.uint8)
                    GL.glReadPixels(0,0,*size,GL.GL_RGBA,GL.GL_UNSIGNED_BYTE,color)
                    np.save(folder/(stem+'_color.npy'),color)
            finally:
                GL.glBindFramebuffer(GL.GL_READ_FRAMEBUFFER,previous)
            item['positions'] = [[float(x),float(y)] for _,x,y in rows]
            item['palettes_sha256'] = sha256(batch.palettes[:len(rows)].tobytes()).hexdigest()
        else:
            owner.view.primitives.flush()
            # 이 진단은 기존 1920x1080 복원 입력과 동일 해상도에서 실행한다.
            pixels = read_pixels(self.mesh.pico,1920,1080)
            np.save(folder/(stem+'_screen.npy'),pixels)
        self.captures.append(item)
        self.capture_ns += perf_counter_ns()-started

    def install(self):
        from OpenGL import GL
        from ferrial_drive.rendering import pico_runtime_mesh as runtime
        from ferrial_drive.rendering.gl_pass import SdlOpenGLPass
        from ferrial_drive.rendering.instanced_quads import InstancedQuads
        from ferrial_drive.rendering.bicubic import FRAGMENT_SHADER
        from ferrial_drive.rendering.runtime_mesh_instances import RuntimeMeshInstances

        started = perf_counter_ns()
        owner = self.stage_probe.owner
        p = owner.owner
        humanoid = owner.view.humanoid_mesh
        mesh = humanoid.mesh
        self.mesh = mesh
        v = self.variant
        original_pass = mesh.pass_
        fragment = mesh_fragment(runtime.FRAGMENT)
        static = os.environ.get('FDRIVE_SHADER_STATIC') == '1'
        material_off = int(v in ("no_material","no_textures","simple_pbr_no_textures"))
        environment_off = int(v in ("no_environment","no_textures","simple_pbr_no_textures"))
        simple_pbr = int(v in ("simple_pbr","simple_pbr_no_textures"))
        if static:
            fragment = replace_once(fragment,
                b'uniform int diagMaterialConstant, diagEnvironmentConstant, diagSimplePbr;',
                f'const int diagMaterialConstant={material_off}, diagEnvironmentConstant={environment_off}, diagSimplePbr={simple_pbr};'.encode())
        flags = ("diagMaterialConstant", "diagEnvironmentConstant", "diagSimplePbr", "diagConstant")
        if v != "reference":
            shader = SdlOpenGLPass(mesh.pico, vertex_shader=runtime.VERTEX, fragment_shader=fragment,
                                   extra_uniforms=(*runtime.UNIFORMS, *flags))
            self.owned.append(shader)
            p.replace(mesh, "pass_", lambda old: shader)
            with shader.batch():
                mesh._set_mesh_constants()
                GL.glUniform1i(shader.uniforms[flags[0]], int(v in ("no_material","no_textures","simple_pbr_no_textures")))
                GL.glUniform1i(shader.uniforms[flags[1]], int(v in ("no_environment","no_textures","simple_pbr_no_textures")))
                GL.glUniform1i(shader.uniforms[flags[2]], int(v in ("simple_pbr","simple_pbr_no_textures")))
                GL.glUniform4f(shader.uniforms['diagConstant'], .5, .5, .5, 1.)

        batch = humanoid._instances()  # 전체 조건에서 측정 전에 같은 자원 경로를 준비한다.
        if batch.upscaler is None:
            raise RuntimeError("이번 진단은 인간형 bicubic 합성 경로가 필요하다.")
        if v != "reference":
            source = bicubic_fragment(FRAGMENT_SHADER)
            if static:
                source = replace_once(source, b'uniform int diagOneSample, diagNoSamples;',
                    f'const int diagOneSample={int(v=="bicubic_one_sample")}, diagNoSamples={int(v=="bicubic_no_samples")};'.encode())
            source = replace_once(source,b"uniform vec4 frameBounds;",b"flat in vec4 sourceBounds;\n#define frameBounds sourceBounds")
            source = replace_once(source,b"varying vec2 texel;",b"in vec2 texel;")
            sampler = InstancedQuads(mesh.pico, fragment_shader=source, per_instance_source=True,
                extra_uniforms=("artwork","atlasSize","modulation","premultipliedSource",
                                "diagOneSample","diagNoSamples","diagConstant"))
            self.owned.append(sampler)
            p.replace(batch.upscaler, "sampler", lambda old: sampler)
            with sampler.batch():
                GL.glUniform1i(sampler.uniforms['diagOneSample'], int(v=='bicubic_one_sample'))
                GL.glUniform1i(sampler.uniforms['diagNoSamples'], int(v=='bicubic_no_samples'))
                GL.glUniform4f(sampler.uniforms['diagConstant'], .25, .25, .25, .5)
            if v=='bicubic_no_blend':
                call = sampler.draw_instanced
                def unblended(*args):
                    before = perf_counter_ns()
                    old = bool(GL.glIsEnabled(GL.GL_BLEND))
                    GL.glDisable(GL.GL_BLEND)
                    self.runtime_overhead_ns += perf_counter_ns()-before
                    try:
                        return call(*args)
                    finally:
                        before = perf_counter_ns()
                        if old: GL.glEnable(GL.GL_BLEND)
                        self.runtime_overhead_ns += perf_counter_ns()-before
                p.replace(sampler, 'draw_instanced', lambda old: unblended)

        depth = None
        weights_audit = None
        if v in ('depth_dedicated_full', 'depth_minimal', 'depth_sparse_weights'):
            vertex = runtime.VERTEX if v=='depth_dedicated_full' else depth_vertex(runtime.VERTEX)
            if v=='depth_sparse_weights':
                import numpy as np
                from collections import Counter
                from ferrial_drive.rendering.runtime_mesh import GltfAsset
                counts = Counter()
                for relative in mesh.catalog['meshes']['enemy']:
                    asset = GltfAsset(mesh.source.parent / relative)
                    for source_mesh in asset.data['meshes']:
                        for primitive in source_mesh['primitives']:
                            values = asset.array(primitive['attributes']['WEIGHTS_0'])
                            if not np.isfinite(values).all():
                                raise ValueError('유한한 스킨 웨이트만 진단한다.')
                            active, frequencies = np.unique(np.count_nonzero(values, axis=1), return_counts=True)
                            counts.update({int(k):int(n) for k,n in zip(active,frequencies)})
                weights_audit = dict(counts)
                vertex = replace_once(vertex,
                    b'mat4 skin=bones[j.x]*weights.x+bones[j.y]*weights.y+bones[j.z]*weights.z+bones[j.w]*weights.w;',
                    b'''mat4 skin=bones[j.x]*weights.x;
    if (weights.y!=0.0) skin+=bones[j.y]*weights.y;
    if (weights.z!=0.0) skin+=bones[j.z]*weights.z;
    if (weights.w!=0.0) skin+=bones[j.w]*weights.w;''')
            depth = SdlOpenGLPass(mesh.pico, vertex_shader=vertex,
                fragment_shader=(runtime.FRAGMENT if v=='depth_dedicated_full' else
                                 b'#version 430 compatibility\nvoid main() {}'), extra_uniforms=runtime.UNIFORMS)
            self.owned.append(depth)
            saved, mesh.pass_ = mesh.pass_, depth
            try:
                with depth.batch():mesh._set_mesh_constants()
            finally:mesh.pass_ = saved

        # 동일한 래퍼를 모든 대조에 연결하며 상태 변경 CPU 비용을 독립 기록한다.
        def render(original):
            def wrapped(obj, rows, **kwargs):
                if obj is not batch:
                    return original(obj, rows, **kwargs)
                before = perf_counter_ns()
                shadow = bool(kwargs.get('shadow'))
                previous_pass = mesh.pass_
                previous_depth = obj.depth_pass
                if shadow and depth:
                    mesh.pass_ = depth
                    obj.depth_pass = depth
                self.shadow_active = shadow
                self.runtime_overhead_ns += perf_counter_ns()-before
                try:
                    result = original(obj, rows, **kwargs)
                    self.capture('shadow' if shadow else 'body',obj,rows,shadow)
                    return result
                finally:
                    before = perf_counter_ns()
                    mesh.pass_ = previous_pass
                    obj.depth_pass = previous_depth
                    self.shadow_active = False
                    self.runtime_overhead_ns += perf_counter_ns()-before
            return wrapped
        self.shadow_active = False
        p.replace(RuntimeMeshInstances, '_render', render)
        if self.capture_dir:
            clear_mode = os.environ.get('FDRIVE_SHADER_CAPTURE_CLEAR')
            if clear_mode:
                if clear_mode not in ('inspect','legacy','finish','flush','legacy_only'):
                    raise ValueError('지원하지 않는 색상 clear 진단')
                if clear_mode in ('inspect','legacy') and os.environ.get('FDRIVE_SHADER_CAPTURE_TARGETS') == '0':
                    raise ValueError('clear 직후 검사에는 타깃 읽기가 필요하다.')
                def color_state(original):
                    def wrapped(*args, **kwargs):
                        result = original(*args, **kwargs)
                        if owner.owner.frames == 600 and owner.collecting:
                            before = perf_counter_ns()
                            if clear_mode in ('finish','flush','legacy_only'):
                                if clear_mode == 'finish':
                                    GL.glFinish()
                                elif clear_mode == 'flush':
                                    GL.glFlush()
                                else:
                                    previous = GL.glGetFloatv(GL.GL_COLOR_CLEAR_VALUE)
                                    GL.glClearColor(0,0,0,0)
                                    GL.glClear(GL.GL_COLOR_BUFFER_BIT)
                                    GL.glClearColor(*previous)
                                self.capture_ns += perf_counter_ns()-before
                                return result
                            state = {name: np_value.tolist() for name,np_value in (
                                ('color_mask',GL.glGetBooleanv(GL.GL_COLOR_WRITEMASK)),
                                ('viewport',GL.glGetIntegerv(GL.GL_VIEWPORT)),
                                ('scissor_box',GL.glGetIntegerv(GL.GL_SCISSOR_BOX)))}
                            state['scissor_enabled'] = bool(GL.glIsEnabled(GL.GL_SCISSOR_TEST))
                            state['draw_fbo'] = int(GL.glGetIntegerv(GL.GL_DRAW_FRAMEBUFFER_BINDING))
                            self.capture_ns += perf_counter_ns()-before
                            self.capture('clear',batch,[],False)
                            self.captures[-1]['clear_state'] = state
                            if clear_mode == 'legacy':
                                before = perf_counter_ns()
                                previous = GL.glGetFloatv(GL.GL_COLOR_CLEAR_VALUE)
                                GL.glClearColor(0,0,0,0)
                                GL.glClear(GL.GL_COLOR_BUFFER_BIT)
                                GL.glClearColor(*previous)
                                self.capture_ns += perf_counter_ns()-before
                                self.capture('clear_legacy',batch,[],False)
                        return result
                    return wrapped
                p.replace(mesh,'_color_state',color_state)
            for method in ('_draw_bodies','_draw_attack_effects'):
                def capture_layer(original, method=method):
                    def wrapped(*args, **kwargs):
                        self.capture(owner.kind+method+'_before')
                        result = original(*args, **kwargs)
                        self.capture(owner.kind+method+'_after')
                        return result
                    return wrapped
                p.replace(owner.view,method,capture_layer)
        if v in ('depth_no_clip','depth_no_write'):
            def submit(original):
                def wrapped(*args):
                    if not self.shadow_active:return original(*args)
                    before = perf_counter_ns()
                    if v=='depth_no_clip':
                        for i in range(4):GL.glDisable(GL.GL_CLIP_DISTANCE0+i)
                    else:GL.glDepthMask(False)
                    self.runtime_overhead_ns += perf_counter_ns()-before
                    try:return original(*args)
                    finally:
                        before = perf_counter_ns()
                        if v=='depth_no_clip':
                            for i in range(4):GL.glEnable(GL.GL_CLIP_DISTANCE0+i)
                        else:GL.glDepthMask(True)
                        self.runtime_overhead_ns += perf_counter_ns()-before
                return wrapped
            p.replace(batch, 'submit_elements', submit)
        self.metadata = {'variant':v,'static_variant':static,'setup_ns':perf_counter_ns()-started,
            'texture_size':mesh.texture_size,'color_cell':mesh.size,'shadow_cell':batch.shadow_cell,
            'color_sheet':batch.color_size,'shadow_sheet':batch.shadow_size,
            'capture_clear_mode':os.environ.get('FDRIVE_SHADER_CAPTURE_CLEAR'),
            'capture_targets_enabled':os.environ.get('FDRIVE_SHADER_CAPTURE_TARGETS') != '0',
            'material_rows':len(mesh.materials.rows), 'nonzero_weight_histogram':weights_audit,
            'mesh_fragment_sha256':sha256(fragment).hexdigest(),
            'original_mesh_fragment_sha256':sha256(runtime.FRAGMENT).hexdigest(),
            'note':'reference 이외는 진단 프로그램. control은 모든 분기 비활성. setup은 측정 전. '
                   '차이는 ALU/TEX/캐시/점유율/화면 변화가 겹친 변경 부하 민감도이며 배타적 비용이 아니다.'}

    def report(self):
        return {**self.metadata, 'runtime_control_cpu_ns':self.runtime_overhead_ns,
                'capture_cpu_ns':self.capture_ns,'captures':self.captures,
                'capture_note':'capture가 있는 실행의 성능 값은 비교에서 제외한다.'}

    def close(self):
        for item in reversed(self.owned):item.close()
        self.owned.clear()
