"""직접 조작의 프레임에 실제 전투 이벤트와 함수별 경과 시간을 연결한다."""

from collections import Counter
from contextlib import contextmanager
import sys
from time import perf_counter_ns


DIALOGUE_SCOPE = "hud.draw.dialogue"
DIALOGUE_PHASES = {
    "renderer.text": "text",
    "renderer.rich_text": "text",
    "renderer.filtered_polygons": "filtered_polygons",
    "hud.draw.panel_scanlines": "scanlines",
}


class InteractiveFrameTrace:
    def __init__(self, probe, canvas):
        self.probe, self.canvas = probe, canvas
        self.app = probe.app
        self.recording = False
        self.times, self.events = {}, []
        self.live_combat_root = f"{type(self.app).__name__}.draw_live_combat_motion"
        self.live_combat_stacks = Counter()
        self.dialogue_ns = Counter()
        self.text_by_caller = {}
        self.atlas_events = []
        self.current_atlas_event = None
        self.mask_events = []
        renderer = getattr(getattr(self.app, "hud", None), "renderer", None)
        self.text_atlases = {}
        if probe.detailed:
            for field, attr in (("hud_text_atlas", "text_atlas"), ("damage_text_atlas", "damage_text_atlas"),
                                ("dynamic_text_atlas", "dynamic_text_atlas")):
                atlas = getattr(renderer, attr, None)
                if atlas is not None:
                    self.text_atlases[field] = atlas

    def begin(self):
        if self.probe.memory is not None:
            self.probe.memory.begin()
        self.times.clear()
        self.events.clear()
        self.live_combat_stacks.clear()
        self.dialogue_ns.clear()
        self.text_by_caller.clear()
        self.atlas_events.clear()
        self.mask_events.clear()
        self.atlas_before = {field: self._atlas_counts(atlas) for field, atlas in self.text_atlases.items()}
        self.recording = self.probe.active = True

    @staticmethod
    def _atlas_counts(atlas):
        return {key: getattr(atlas, key) for key in ("hits", "uploads", "resets")}

    def timing(self, path, elapsed, own):
        if self.recording:
            scope = path[-1]
            if self.current_atlas_event is not None and scope in ("text.atlas_pack", "text.atlas_upload"):
                self.current_atlas_event[scope.split(".")[-1] + "_ns"] = elapsed
            text_scopes = ("renderer.text", "renderer.rich_text", "renderer.neon_text")
            if scope in text_scopes and not any(name in text_scopes for name in path[:-1]):
                caller = next((name for name in reversed(path[:-1])
                               if name.startswith(("hud.draw.", "hud.probe."))), "other")
                text_row = self.text_by_caller.setdefault(caller, [0, 0])
                text_row[0] += 1
                text_row[1] += elapsed
            row = self.times.get(scope)
            if row is None:
                self.times[scope] = [1, elapsed, own]
            else:
                row[0] += 1
                row[1] += elapsed
                row[2] += own
            if self.live_combat_root in path:
                self.live_combat_stacks[path[path.index(self.live_combat_root):]] += own
            if DIALOGUE_SCOPE in path:
                children = path[path.index(DIALOGUE_SCOPE) + 1:]
                phase = next((DIALOGUE_PHASES[label] for label in children if label in DIALOGUE_PHASES), "other")
                self.dialogue_ns[phase] += own

    def stop(self):
        self.recording = self.probe.active = False

    def finish(self, row, budget_ms):
        if self.probe.memory is not None:
            self.probe.memory.finish(row)
        if self.atlas_events:
            row["hud_atlas_uploads"] = list(self.atlas_events)
        if self.mask_events:
            row["hud_panel_masks"] = list(self.mask_events)
        if row["work_ms"] > budget_ms:
            hud = self.app.hud.state.hud
            slide = getattr(getattr(self.app.hud, "loadout_slide", None), "visual", None)
            row["combat_events"] = list(self.events)
            row["combat_state"] = {
                "loadout": hud.active_loadout_index + 1,
                "weapon_kind": hud.active_weapon_kind,
                "loadout_transition": getattr(self.app, "loadout_fade_seconds", 0) > 0 or getattr(slide, "moving", False),
            }
            row["function_timings_ns"] = dict(self.times)
            if self.text_by_caller:
                row["text_by_caller"] = dict(self.text_by_caller)
            for field, atlas in self.text_atlases.items():
                row[field] = {key: value - self.atlas_before[field][key]
                              for key, value in self._atlas_counts(atlas).items()}
            if any(phase != "other" for phase in self.dialogue_ns):
                row["dialogue_timings_ns"] = dict(self.dialogue_ns)
            if any(self.live_combat_stacks.values()):
                row["flamegraph_order"] = "first_call"
                row["live_combat_stacks"] = [{"stack": list(path), "self_wall_ns": own}
                                             for path, own in self.live_combat_stacks.items()]
        self.stop()

    def _install_atlas_events(self, atlas):
        evicted = set()
        def wrap_flush(original):
            def flush():
                original()
                evicted.clear()
                evicted.update(atlas.entries)
            return flush

        def wrap_get(original):
            def get(key, render_surface, *render_args):
                if not self.recording or key in atlas.entries:
                    return original(key, render_surface, *render_args)
                # 일반 문자열 키는 여섯 필드, 네온 키는 종류 접두사를 가진다.
                neon = key[0] in ("glow", "neon_core") and isinstance(key[3], str)
                kind, text, role = key[:3] if neon else ("plain", *key[:2])
                caller = next((item[0] for item in reversed(self.probe.stack)
                               if item[0].startswith(("hud.draw.", "hud.probe."))), None)
                if caller is None:
                    frame = sys._getframe(1)
                    while frame and frame.f_locals.get("self") is not self.app.hud.view:
                        frame = frame.f_back
                    caller = frame.f_code.co_name if frame else "other"
                    del frame
                event = dict(hud=caller, text=text, role=role, kind=kind, key=list(key),
                             restored=key in evicted, surface_ns=0)
                def surface():
                    start = perf_counter_ns()
                    value = render_surface(*render_args)
                    event["surface_ns"] = perf_counter_ns() - start
                    return value
                resets, mask_hits = atlas.resets, atlas.mask_hits
                start = perf_counter_ns()
                self.current_atlas_event = event
                try:
                    rect = original(key, surface)
                finally:
                    self.current_atlas_event = None
                if rect is not None:
                    event.update(total_ns=perf_counter_ns() - start, reset=atlas.resets != resets,
                                 mask_reused=atlas.mask_hits != mask_hits)
                    self.atlas_events.append(event)
                return rect
            return get
        self.probe.replace(atlas, "flush", wrap_flush)
        self.probe.replace(atlas, "get", wrap_get)

    def _hud_caller(self):
        """지금 그리는 HUD 구성요소. 등록 구간이 없으면 HUD 뷰의 메서드 이름이다."""
        caller = next((item[0] for item in reversed(self.probe.stack)
                       if item[0].startswith(("hud.draw.", "hud.probe.", "hud.panel_backgrounds"))), None)
        if caller is not None:
            return caller
        view = self.app.hud.view
        frame = sys._getframe(2)
        while frame and frame.f_locals.get("self") is not view:
            frame = frame.f_back
        caller = frame.f_code.co_name if frame else "other"
        del frame
        return caller

    def _install_panel_mask_events(self, renderer):
        """패널 마스크를 새로 그린 호출을 프레임별로 기록한다.

        캐시 미스 한 번(`_account_filtered_mask`)이 한 이벤트다. 처음 보는 키는 `new`, 그린 적 있으나
        캐시에서 밀려나 다시 그린 키는 `restored`다. 준비 프레임의 생성도 이력에 넣어 첫 측정 프레임을
        `new`로 잘못 세지 않는다. 미스에서만 동작하므로 캐시 적중 경로에는 비용을 더하지 않는다.
        """
        if not (callable(getattr(renderer, "_filtered_texture", None))
                and callable(getattr(renderer, "_account_filtered_mask", None))):
            return
        seen, builds = set(), []

        def wrap_texture(original):
            def build(polygons, color, width, height, samples, **kwargs):
                start = perf_counter_ns()
                try:
                    return original(polygons, color, width, height, samples, **kwargs)
                finally:
                    builds.append((width, height, samples, perf_counter_ns() - start))
            return build

        def wrap_account(original):
            def account(key, texel_bytes):
                cached = len(renderer.filtered_textures)
                result = original(key, texel_bytes)
                restored = key in seen
                seen.add(key)
                if self.recording:
                    width, height, samples = builds[0][:3] if builds else (0, 0, 0)
                    self.mask_events.append(dict(
                        hud=self._hud_caller(), width=width, height=height, samples=samples,
                        passes=len(builds), build_ns=sum(item[3] for item in builds),
                        reason="restored" if restored else "new",
                        evicted=cached - len(renderer.filtered_textures), cached=len(renderer.filtered_textures)))
                builds.clear()
                return result
            return account

        self.probe.replace(renderer, "_filtered_texture", wrap_texture)
        self.probe.replace(renderer, "_account_filtered_mask", wrap_account)

    def _install_live2d(self):
        """Live2D 스탠딩의 갱신·그리기를 나눈다. 모듈이 없으면 아무것도 하지 않는다.

        `_render` 자체 시간에는 포즈 값 계산, Cubism `Update`·`Draw`, `glFlush`·`glWaitSync` 호출이 남는다.
        Cubism 내부는 전수 호출 추적(`--full-call-frames`)으로 나눈다. GPU 실행 시간은 포함하지 않는다.
        """
        try:
            from ferrial_drive.rendering import live2d_portrait
        except ImportError:
            return
        probe = self.probe
        portrait = getattr(live2d_portrait, "Live2DPortrait", None)
        if portrait is not None:
            for name in ("show", "update", "draw", "_render", "_face_offset", "_apply_camera",
                         "_create_target", "_release_target"):
                if callable(getattr(portrait, name, None)):
                    probe.method(portrait, name, f"Live2DPortrait.{name}")
        composite = getattr(live2d_portrait, "_CompositePass", None)
        if callable(getattr(composite, "composite", None)):
            probe.method(composite, "composite", "Live2DPortrait.composite")
        scope = getattr(live2d_portrait, "_ContextScope", None)
        for name, label in (("__enter__", "Live2DPortrait.context_enter"), ("__exit__", "Live2DPortrait.context_exit")):
            if callable(getattr(scope, name, None)):
                probe.method(scope, name, label)
        if callable(getattr(live2d_portrait, "flush_sdl_renderer", None)):
            probe.method(live2d_portrait, "flush_sdl_renderer", "Live2DPortrait.flush_sdl_renderer")

    def install(self):
        from ferrial_drive.rendering.atlas_texture_cache import AtlasTextureCache
        from ferrial_drive.rendering.part_atlas_residency import PartAtlasResidency
        from ferrial_drive.rendering.part_painter import PartPainter
        from ferrial_drive.rendering.part_shadow_map import PartShadowMap
        from ferrial_drive.rendering.part_upscale import PartEchoTarget, PartUpscaler
        from ferrial_drive.rendering.pico_part_motion import PicoPartMotion
        from ferrial_drive.rendering.smaa import Smaa1x

        app, probe = self.app, self.probe
        if "hud_text_atlas" in self.text_atlases:
            self._install_atlas_events(self.text_atlases["hud_text_atlas"])
        hud_renderer = getattr(getattr(app, "hud", None), "renderer", None)
        if hud_renderer is not None:
            self._install_panel_mask_events(hud_renderer)
        self._install_live2d()
        probe.frame_trace = self
        probe.install_dialogue()
        groups = (
            (app, ("handle_event", "draw", "draw_scene", "draw_targets", "update_guns",
                   "update_back_weapon", "update_loadout_fade", "draw_back_weapon", "draw_missiles",
                   "draw_missile_smoke", "draw_live_combat_motion")),
            (getattr(app, "encounter_view", None), ("draw",)),
            (PicoPartMotion, ("prepare_frame", "prepare_draw", "draw")),
            (PartAtlasResidency, ("stream", "_prepare_prefetch", "require")),
            (AtlasTextureCache, ("acquire", "_upload_gl")),
            (PartPainter, ("paint",)),
            (PartShadowMap, ("render_surface",)),
            (PartUpscaler, ("draw",)),
            (PartEchoTarget, ("draw",)),
            (Smaa1x, ("draw",)),
            (getattr(app, "gun_renderer", None), ("draw",)),
            (getattr(app, "sword_renderer", None), ("draw_contacts",)),
            (app.hud.view, ("weapons", "resources", "radar")),
            (self.canvas, ("present",)),
            (self.canvas.pico, ("SDL_RenderFlush", "SDL_SetRenderTarget")),
        )
        for target, names in groups:
            for name in names:
                if callable(getattr(target, name, None)):
                    owner = target if isinstance(target, type) else type(target)
                    label = name if target is self.canvas.pico else f"{owner.__name__}.{name}"
                    if label == "SDL_RenderFlush" and getattr(self.canvas.pico, "fdrive_native_gl", None) is not None:
                        label = "NativeGlRenderer.flush"
                    probe.method(target, name, label)
        if callable(getattr(app, "draw_live_combat_motion", None)):
            phases = (
                ("pose_prepare", app, ("live_part_selection", "part_render_angles")),
                ("pose_prepare", PicoPartMotion, ("prepare_frame", "prepare_draw", "anchor_offset")),
                ("shadow_prepare", PicoPartMotion, ("shadow_frame", "prepare_shadow", "prepare_surface")),
                ("shadow_submit", PartShadowMap, ("render_depth", "render_surfaces", "draw_ground_many")),
                ("parts_compose", PicoPartMotion, ("draw",)),
            )
            for phase, target, names in phases:
                for name in names:
                    if callable(getattr(target, name, None)):
                        self._watch_live_combat_phase(target, name, phase)
        for index, gun in enumerate(app.guns, 1):
            for method in ("update", "fire_followup"):
                if callable(getattr(gun, method, None)):
                    self._watch_gun(gun, index, method)
        swap = getattr(app, "swap_actions", None)
        if callable(getattr(swap, "launch", None)):
            self._watch_launch(swap)
        if callable(getattr(app, "perform_hud_action", None)):
            self._watch_loadout_action()
        self._watch_loadout_apply()
        self._install_paint_breakdown()
        return self

    def _install_paint_breakdown(self):
        """파츠 합성 한 호출을 CPU 준비·바인딩·uniform 전달·draw 제출로 나눈다."""
        from ferrial_drive.rendering import part_painter
        from ferrial_drive.rendering.gl_pass import TexturedQuadPass
        from ferrial_drive.rendering.gl_program import ShaderProgram
        from ferrial_drive.rendering.instanced_quads import InstancedQuads

        probe = self.probe
        # 프레임 중 컴파일은 드물다. 상세 계측 없이도 남긴다.
        probe.method(ShaderProgram, "__init__", "ShaderProgram.__init__")
        if not probe.detailed:
            return
        for target, names in ((part_painter.PartPainter, ("frame_arrays", "pose_uniforms", "upload")),
                              (TexturedQuadPass, ("draw", "submit_quad")),
                              (InstancedQuads, ("draw_instances", "draw_instance_range"))):
            for name in names:
                probe.method(target, name, f"{target.__name__}.{name}")

        def wrap(original):
            @contextmanager
            def bind(*args, **kwargs):
                if not self.recording:
                    with original(*args, **kwargs) as value:
                        yield value
                    return
                manager = original(*args, **kwargs)
                with probe.scope("bind_atlas_textures.enter"):
                    value = manager.__enter__()
                try:
                    yield value
                except BaseException as error:
                    if not manager.__exit__(type(error), error, error.__traceback__):
                        raise
                else:
                    with probe.scope("bind_atlas_textures.exit"):
                        manager.__exit__(None, None, None)
            return bind
        # 파츠 합성이 호출하는 이름만 바꾼다. 종료 시 probe.close가 복원한다.
        probe.replace(part_painter, "bind_atlas_textures", wrap)

    def _watch_live_combat_phase(self, target, name, phase):
        owner = target if isinstance(target, type) else type(target)
        function = f"{owner.__name__}.{name}"
        scope = f"live_combat.{phase}.{function}"
        probe = self.probe
        probe.scope_functions[scope] = function

        def wrap(original):
            def call(*args, **kwargs):
                if self.recording and probe.stack and self.live_combat_root in probe.stack[-1][3]:
                    with probe.scope(scope):
                        return original(*args, **kwargs)
                return original(*args, **kwargs)
            return call
        probe.replace(target, name, wrap)

    def _watch_gun(self, gun, slot, method):
        scope = f"RangedCombat.{method}"

        def wrap(original):
            def call(*args, **kwargs):
                if not self.recording:
                    return original(*args, **kwargs)
                before = gun.shots_fired
                with self.probe.scope(scope):
                    result = original(*args, **kwargs)
                shots = gun.shots_fired - before
                if shots > 0:
                    self.events.append({"type": "gun_fire", "gun_slot": slot, "count": shots,
                                        "followup": method == "fire_followup"})
                return result
            return call

        self.probe.replace(gun, method, wrap)

    def _watch_launch(self, swap):
        def wrap(original):
            def launch(*args, **kwargs):
                if not self.recording:
                    return original(*args, **kwargs)
                with self.probe.scope("SwapActions.launch"):
                    launched = original(*args, **kwargs)
                if launched:
                    self.events.append({"type": "back_weapon_fire", "count": len(launched)})
                return launched
            return launch

        self.probe.replace(swap, "launch", wrap)

    def _watch_loadout_action(self):
        def wrap(original):
            def action(name, *args, **kwargs):
                if not self.recording or name != "loadout":
                    return original(name, *args, **kwargs)
                before = getattr(self.app, "loadout_fade_seconds", 0)
                with self.probe.scope("MovementApplication.perform_hud_action"):
                    result = original(name, *args, **kwargs)
                if before <= 0 < getattr(self.app, "loadout_fade_seconds", 0):
                    self.events.append({"type": "loadout_transition_start"})
                return result
            return action

        self.probe.replace(self.app, "perform_hud_action", wrap)

    def _watch_loadout_apply(self):
        hud = self.app.hud
        if not callable(getattr(hud, "perform", None)):
            return

        def wrap(original):
            def perform(action, *args, **kwargs):
                if not self.recording or action != "loadout":
                    return original(action, *args, **kwargs)
                before = hud.state.hud.active_loadout_index
                with self.probe.scope("MovementHud.perform(loadout)"):
                    result = original(action, *args, **kwargs)
                after = hud.state.hud.active_loadout_index
                if after != before:
                    self.events.append({"type": "loadout_changed", "from": before + 1, "to": after + 1})
                return result
            return perform

        self.probe.replace(hud, "perform", wrap)
