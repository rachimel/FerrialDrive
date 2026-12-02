"""Live2D 인물을 전용 호환 컨텍스트에서 텍스처에 그리고 본편 렌더러에 합성한다.

Cubism OpenGL 렌더러는 클라이언트 정점 배열을 써서 `native_gl`의 Core 컨텍스트에서 동작하지 않는다.
본편 컨텍스트와 텍스처를 공유하는 컨텍스트를 하나 만들어 모델·FBO를 그 안에 두고, 본편은 결과 텍스처만 읽는다.
SDL `opengl` 렌더러도 같은 경로를 쓴다. 한 번에 하나만 연다.
"""

import ctypes as ct
import importlib.util
from math import exp
from pathlib import Path
from types import SimpleNamespace

from ferrial_drive.diagnostics.gpu_profile import bind_gl
from ferrial_drive.rendering.canvas import renderer_name
from ferrial_drive.rendering.gl_pass import TexturedQuadPass, flush_sdl_renderer


TOOL_DIR = Path(__file__).resolve().parents[2] / "Tools" / "portrait_editor"
MAX_STEP_SECONDS = 0.05
FACE_DRAWABLE = "ArtMeshFace"
FACE_FOLLOW_SECONDS = 0.35  # 얼굴 중앙 정렬이 머리 움직임을 따라가는 시정수
HOLOGRAM_TIME_WRAP_SECONDS = 600.0
SYNC_GPU_COMMANDS_COMPLETE = 0x9117
TIMEOUT_IGNORED = 0xFFFFFFFFFFFFFFFF
# live2d-py는 `dispose` 뒤의 재초기화를 받지 않는다. 프레임워크는 프로세스에서 한 번만 초기화하고
# 컨텍스트에 속한 자원(`glInit`~`glRelease`)만 인물과 함께 열고 닫는다.
_framework_ready = False

FRAGMENT_SHADER = b'''#version 330 core
out vec4 outColor;
uniform sampler2D artwork;
uniform vec2 atlasSize;
uniform float opacity;
uniform float hologram;
uniform float seconds;
uniform vec4 tint;
in vec2 texel;
float noise(float n) { return fract(sin(n * 91.7) * 43758.5453); }
vec4 take(vec2 p) {
    vec4 s = texture(artwork, p / atlasSize);
    return vec4(s.a > 0.00001 ? s.rgb / s.a : vec3(0.0), s.a);
}
void main() {
    if (hologram < 0.5) {
        vec4 plain = take(texel);
        outColor = vec4(plain.rgb, plain.a * opacity);
        return;
    }
    float unit = atlasSize.y / 400.0;
    float tick = floor(seconds * 12.0);
    float band = floor(texel.y / (14.0 * unit));
    float tear = step(0.93, noise(tick)) * step(0.82, noise(band + tick * 3.1));
    vec2 p = texel + vec2((noise(band * 7.3 + tick) - 0.5) * 11.0 * unit * tear, 0.0);
    vec4 center = take(p);
    vec4 left = take(p - vec2(1.6 * unit, 0.0));
    vec4 right = take(p + vec2(1.6 * unit, 0.0));
    vec3 split = vec3(left.r, center.g, right.b);
    float luma = dot(split, vec3(0.299, 0.587, 0.114));
    vec3 color = mix(split, tint.rgb * (0.14 + luma * 0.86), tint.a);
    float scan = 0.82 + 0.18 * smoothstep(0.2, 0.8, abs(fract(p.y / (4.0 * unit)) * 2.0 - 1.0));
    float sweep = 1.0 - smoothstep(0.0, 0.07, abs(fract(p.y / atlasSize.y + seconds * 0.22) - 0.5));
    color = color * scan + tint.rgb * sweep * 0.14;
    float flicker = 0.94 + 0.04 * sin(seconds * 37.0) * sin(seconds * 11.0) - 0.12 * step(0.97, noise(tick + 5.0));
    outColor = vec4(color, center.a * flicker * opacity);
}
'''


def _tool_module(name):
    """포즈 전환과 모델 설정의 재사용 구현을 도구 폴더에서 직접 읽는다."""
    spec = importlib.util.spec_from_file_location(f"fdrive_portrait_{name}", TOOL_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _CompositePass(TexturedQuadPass):
    """프리멀티플라이 텍스처를 불투명도와 함께 화면에 얹는다."""

    def __init__(self, pico):
        super().__init__(pico, fragment_shader=FRAGMENT_SHADER, extra_uniforms=("opacity", "hologram", "seconds", "tint"))

    def composite(self, name, size, destination, opacity, tint, seconds):
        """`tint`는 (r, g, b, 강도)이고 None이면 원본 그대로 합성한다."""
        width, height = size
        with self.batch():
            self.glActiveTexture(0x84C0)
            self.glBindTexture(0x0DE1, name)
            self.glUniform1f(self.uniforms["opacity"], opacity)
            self.glUniform1f(self.uniforms["hologram"], 0.0 if tint is None else 1.0)
            self.glUniform1f(self.uniforms["seconds"], seconds)
            self.glUniform4f(self.uniforms["tint"], *(tint or (0.0, 0.0, 0.0, 0.0)))
            # FBO는 아래에서 위로 저장하므로 원본 세로 방향을 뒤집는다.
            self.draw(None, size, SimpleNamespace(x=0, y=height, w=width, h=-height), destination)


class Live2DPortrait:
    """모델 하나의 포즈·표시 상태와 GPU 자원을 소유한다. `close` 전에 렌더러를 닫지 않는다."""

    def __init__(self, pico, config):
        if getattr(pico, "fdrive_native_gl", None) is None and renderer_name(pico) != "opengl":
            raise RuntimeError("Live2D 스탠딩은 OpenGL 렌더러가 필요하다.")
        if not config.model.is_file():
            raise FileNotFoundError(f"Live2D 모델이 없다: {config.model}")
        import live2d
        from OpenGL import GL

        self.pico, self.config, self.live2d, self.gl = pico, config, live2d, GL
        self.motion = _tool_module("rose_pose_motion")
        self.model = self.context = self.composite = self.player = None
        self.targets = {}  # 배치 이름 → (크기, 텍스처, FBO, 카메라)
        self.face_points = {}  # 배치 이름 → 따라가는 중인 얼굴 중심(모델 좌표)
        self.hologram_tint = (*(int(config.hologram_tint[i:i + 2], 16) / 255 for i in (1, 3, 5)),
                              config.hologram_strength)
        self.started = False
        self.visible = False
        self.mood = ""
        self.opacity = 0.0
        self.time_seconds = 0.0
        self.pending_seconds = 0.0
        self.frame_clock = 0.0
        self.drawn = None  # 마지막으로 다시 그린 배치
        try:
            self._create(_tool_module("physics_preview"))
        except BaseException:
            self.close()
            raise

    def _create(self, physics):
        p, GL = self.pico, self.gl
        flush_sdl_renderer(p)
        self.composite = _CompositePass(p)
        # 부호 없는 64비트 대기 시간을 그대로 넘기도록 동기화 함수는 직접 바인딩한다.
        self.fence_sync = bind_gl(p, "glFenceSync", ct.c_void_p, [ct.c_uint, ct.c_uint])
        self.wait_sync = bind_gl(p, "glWaitSync", None, [ct.c_void_p, ct.c_uint, ct.c_uint64])
        self.delete_sync = bind_gl(p, "glDeleteSync", None, [ct.c_void_p])
        self.context = self._create_context()
        with self._side_context():
            global _framework_ready
            if not _framework_ready:
                self.live2d.init()
                _framework_ready = True
            self.live2d.glInit()
            self.started = True
            path = self.config.model.resolve()
            self.model = self.live2d.Model()
            self.model.LoadFromJsonString(physics.model_json_variant(path, True), True, path.parent.as_posix() + "/")
            self.model.SetAutoBlink(False)
            self.model.SetAutoBreath(False)
            ids = [name for name in self.model.GetParamIds() if "Swing" not in name]
            drawables = list(self.model.GetDrawableIds())
            self.face_index = drawables.index(FACE_DRAWABLE) if FACE_DRAWABLE in drawables else None
            self.player = self.motion.PoseMotion(
                {name: self.model.GetParamDefaultById(name) for name in ids},
                {name: (self.model.GetParamMinById(name), self.model.GetParamMaxById(name)) for name in ids},
                self._pose_config())
            GL.glBindTexture(GL.GL_TEXTURE_2D, 0)

    def _pose_config(self):
        """분위기 목록을 포즈 전환기의 설정으로 바꾼다. 분위기는 기본 포즈에 파라미터를 덮어쓴 값이다."""
        base = self.motion.load_poses()
        poses = {pose["id"]: pose for pose in base["poses"]}
        self.mood_indices, moods = {}, []
        for name, mood in self.config.moods.items():
            pose = poses[mood["pose"]]
            self.mood_indices[name] = len(moods)
            moods.append({"id": name, "label": name, "values": {**pose["values"], **mood["values"]},
                          "hands": pose.get("hands", {})})
        return {"idle": base["idle"], "poses": moods}

    def _create_context(self):
        p = self.pico
        previous = ct.c_int()
        p.SDL_GL_GetAttribute(p.SDL_GL_CONTEXT_PROFILE_MASK, ct.byref(previous))
        main, window = p.SDL_GL_GetCurrentContext(), p.SDL_GL_GetCurrentWindow()
        p.SDL_GL_SetAttribute(p.SDL_GL_SHARE_WITH_CURRENT_CONTEXT, 1)
        p.SDL_GL_SetAttribute(p.SDL_GL_CONTEXT_PROFILE_MASK, p.SDL_GL_CONTEXT_PROFILE_COMPATIBILITY)
        try:
            context = p.SDL_GL_CreateContext(window)
        finally:
            p.SDL_GL_SetAttribute(p.SDL_GL_SHARE_WITH_CURRENT_CONTEXT, 0)
            p.SDL_GL_SetAttribute(p.SDL_GL_CONTEXT_PROFILE_MASK, previous.value)
            p.SDL_GL_MakeCurrent(window, main)
        if not context:
            raise RuntimeError("Live2D용 OpenGL 컨텍스트를 만들 수 없다.")
        return context

    def _side_context(self):
        return _ContextScope(self.pico, self.context)

    def show(self, state):
        """표시 상태를 바꾼다. 보이지 않던 인물은 전환 없이 새 분위기로 나타난다."""
        self.visible = state.visible
        if not state.visible or state.mood == self.mood:
            return
        self.mood = state.mood
        index = self.mood_indices[state.mood]
        if self.opacity > 0:
            self.player.select(index)
        else:
            self._snap(index)
            self.drawn = None

    def _snap(self, index):
        player = self.player
        player.select(index)
        player.target = player.values_of(index)
        player.current, player.start = dict(player.target), dict(player.target)
        player.velocity = dict.fromkeys(player.velocity, 0.0)
        player.pending.clear()
        player.segments.clear()
        player.swap_pending = player.dipping = player.blink = False
        player.elapsed = 10.0

    def update(self, delta_seconds):
        step = delta_seconds / self.config.fade_seconds
        self.opacity = min(1.0, self.opacity + step) if self.visible else max(0.0, self.opacity - step)
        self.time_seconds += delta_seconds
        self.pending_seconds = min(MAX_STEP_SECONDS, self.pending_seconds + delta_seconds)
        self.frame_clock += delta_seconds

    def draw(self, layout_name, *, hologram=False):
        """현재 논리 좌표의 배치 영역에 그린다. 완전히 숨었으면 아무것도 하지 않는다."""
        if self.opacity <= 0 or not self.mood:
            return
        p, GL = self.pico, self.gl
        layout = self.config.layouts[layout_name]
        x, y, width, height = layout.rect_px
        scale_x, scale_y = ct.c_float(), ct.c_float()
        p.SDL_RenderGetScale(p.renderer, ct.byref(scale_x), ct.byref(scale_y))
        size = max(1, round(width * scale_x.value)), max(1, round(height * scale_y.value))
        period = 1 / self.config.model_fps
        target = self.targets.get(layout_name)
        if self.drawn != layout_name or target is None or target[0] != size or self.frame_clock >= period:
            self.frame_clock %= period
            target = self._render(layout_name, layout, size)
            self.drawn = layout_name
        self.composite.composite(target[1], size, p.SDL_Rect(x, y, width, height), self.opacity,
                                 self.hologram_tint if hologram else None,
                                 self.time_seconds % HOLOGRAM_TIME_WRAP_SECONDS)

    def _render(self, layout_name, layout, size):
        """모델을 지난 시간만큼 갱신해 배치의 텍스처에 다시 그린다."""
        p, GL = self.pico, self.gl
        delta, self.pending_seconds = self.pending_seconds, 0.0
        values = self.player.idle(self.player.step(delta), self.time_seconds)
        flush_sdl_renderer(p)
        with self._side_context():
            target = self.targets.get(layout_name)
            if target is None or target[0] != size:
                self._release_target(layout_name)
                target = self.targets[layout_name] = self._create_target(size, layout)
                self.face_points.pop(layout_name, None)
            _, _, framebuffer, camera = target
            scale, offset_x, offset_y, projection = camera
            GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, framebuffer)
            GL.glViewport(0, 0, *size)
            GL.glClearColor(0.0, 0.0, 0.0, 0.0)
            GL.glClear(GL.GL_COLOR_BUFFER_BIT)
            for name, value in values.items():
                self.model.SetSaveParamById(name, value)
            self.model.Update(delta)
            if layout.face_anchor and self.face_index is not None:
                offset_x, offset_y = self._face_offset(layout_name, layout, projection, delta)
            self._apply_camera(size, (scale, offset_x, offset_y))
            self.model.Draw()
            GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, 0)
            fence = self.fence_sync(SYNC_GPU_COMMANDS_COMPLETE, 0)
            GL.glFlush()
        self.wait_sync(fence, 0, TIMEOUT_IGNORED)
        self.delete_sync(fence)
        return target

    def _face_offset(self, layout_name, layout, projection, delta_seconds):
        """얼굴 중심이 `face_anchor`에 오는 카메라 이동. 급한 고갯짓은 늦춰 따라간다."""
        import numpy as np

        points = np.asarray(self.model.GetDrawableVertices(self.face_index), dtype=float).reshape(-1, 2)
        face = (points.min(axis=0) + points.max(axis=0)) / 2
        previous = self.face_points.get(layout_name)
        if previous is not None and self.drawn == layout_name:
            face = previous + (face - previous) * (1 - exp(-delta_seconds / FACE_FOLLOW_SECONDS))
        self.face_points[layout_name] = face
        linear, origin, axes = projection
        goal = np.array([layout.face_anchor[0] * 2 - 1, 1 - layout.face_anchor[1] * 2])
        offset = np.linalg.solve(axes, goal - (linear @ face + origin))
        return float(offset[0]), float(offset[1])

    def _apply_camera(self, size, camera):
        scale, offset_x, offset_y = camera[:3]
        self.model.Resize(*size)
        self.model.SetScale(scale)
        self.model.SetOffset(offset_x, offset_y)

    def _create_target(self, size, layout):
        GL = self.gl
        texture = int(GL.glGenTextures(1))
        GL.glBindTexture(GL.GL_TEXTURE_2D, texture)
        GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGBA8, *size, 0, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE, None)
        for option in (GL.GL_TEXTURE_MIN_FILTER, GL.GL_TEXTURE_MAG_FILTER):
            GL.glTexParameteri(GL.GL_TEXTURE_2D, option, GL.GL_LINEAR)
        for option in (GL.GL_TEXTURE_WRAP_S, GL.GL_TEXTURE_WRAP_T):
            GL.glTexParameteri(GL.GL_TEXTURE_2D, option, GL.GL_CLAMP_TO_EDGE)
        GL.glBindTexture(GL.GL_TEXTURE_2D, 0)
        framebuffer = int(GL.glGenFramebuffers(1))
        GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, framebuffer)
        GL.glFramebufferTexture2D(GL.GL_FRAMEBUFFER, GL.GL_COLOR_ATTACHMENT0, GL.GL_TEXTURE_2D, texture, 0)
        if GL.glCheckFramebufferStatus(GL.GL_FRAMEBUFFER) != GL.GL_FRAMEBUFFER_COMPLETE:
            GL.glDeleteFramebuffers(1, [framebuffer])
            GL.glDeleteTextures(1, [texture])
            raise RuntimeError("Live2D 렌더 타깃을 만들 수 없다.")
        GL.glViewport(0, 0, *size)
        return size, texture, framebuffer, self._frame_camera(size, layout)

    def _frame_camera(self, size, layout):
        """머리 위에서 `visible_ratio`까지가 영역을 채우는 (배율, x, y, 투영). 모델을 한 번 그려 좌표를 얻는다.

        투영은 같은 배율에서 모델 점 p와 이동 t의 화면 좌표를 `linear @ p + origin + axes @ t`로 계산한다.
        """
        import numpy as np

        model = self.model

        def projected(points, scale, offset_x, offset_y):
            self._apply_camera(size, (scale, offset_x, offset_y))
            model.Draw()
            matrix = np.asarray(model.GetMvp(), dtype=float).reshape(4, 4, order="F")
            clip = np.column_stack([points, np.zeros(len(points)), np.ones(len(points))]) @ matrix.T
            return clip[:, :2] / clip[:, 3:4]

        vertices = np.concatenate([np.asarray(model.GetDrawableVertices(index), dtype=float).reshape(-1, 2)
                                   for index in range(len(model.GetDrawableIds()))])
        low, high = vertices.min(axis=0), vertices.max(axis=0)
        center_x = (low[0] + high[0]) / 2
        bottom = high[1] - (high[1] - low[1]) * layout.visible_ratio
        frame = np.array([[center_x, bottom], [center_x, high[1]]])
        ys = projected(frame, 1.0, 0.0, 0.0)[:, 1]
        top_ndc = 1 - 2 * layout.top_margin
        scale = (top_ndc + 1) / max(1e-6, abs(ys[1] - ys[0]))
        middle = frame.mean(axis=0)[None, :]
        origin = projected(middle, scale, 0.0, 0.0)[0]
        axis_x = projected(middle, scale, 1.0, 0.0)[0] - origin
        axis_y = projected(middle, scale, 0.0, 1.0)[0] - origin
        goal = np.array([0.0, (top_ndc - 1) / 2])
        axes = np.column_stack([axis_x, axis_y])
        offset = np.linalg.solve(axes, goal - origin)
        basis = projected(np.array([[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]]), scale, 0.0, 0.0)
        linear = np.column_stack([basis[1] - basis[0], basis[2] - basis[0]])
        return float(scale), float(offset[0]), float(offset[1]), (linear, basis[0], axes)

    def _release_target(self, layout_name):
        target = self.targets.pop(layout_name, None)
        if target is not None:
            self.gl.glDeleteFramebuffers(1, [target[2]])
            self.gl.glDeleteTextures(1, [target[1]])

    def close(self):
        if self.context:
            flush_sdl_renderer(self.pico)
            try:
                with self._side_context():
                    for name in list(self.targets):
                        self._release_target(name)
                    if self.model is not None:
                        self.model.DestroyRenderer()
                        self.model = None
                    if self.started:
                        self.live2d.glRelease()
                        self.started = False
            finally:
                self.pico.SDL_GL_DeleteContext(self.context)
                self.context = None
        if self.composite is not None:
            self.composite.close()
            self.composite = None


class _ContextScope:
    """지정한 컨텍스트를 선택하고 이전 컨텍스트로 되돌린다."""

    def __init__(self, pico, context):
        self.pico, self.context = pico, context

    def __enter__(self):
        p = self.pico
        self.window, self.previous = p.SDL_GL_GetCurrentWindow(), p.SDL_GL_GetCurrentContext()
        if p.SDL_GL_MakeCurrent(self.window, self.context):
            raise RuntimeError("Live2D용 OpenGL 컨텍스트를 선택할 수 없다.")
        return self

    def __exit__(self, *_):
        if self.pico.SDL_GL_MakeCurrent(self.window, self.previous):
            raise RuntimeError("본편 OpenGL 컨텍스트로 돌아갈 수 없다.")
