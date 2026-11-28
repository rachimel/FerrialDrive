"""훈련장 HUD·월드의 선택적 계측과 진단용 표시 생략. 정상 표현은 수정하지 않는다."""

from collections import Counter, defaultdict
from contextlib import contextmanager, nullcontext
import sys
import os
from time import perf_counter_ns

from .timing import TimingRecorder
from .scope_memory import MEMORY_SCOPES, ScopeMemory


VARIANTS = ("baseline", "individual_crowd_atlas", "no_hud", "no_world", "no_ui_blur", "no_camera_blur",
            "no_auxiliary", "no_body_wind", "no_trail", "no_echoes", "no_ground_effects", "no_shadow",
            "no_radar", "no_dialogue", "no_resources", "no_rings", "cpu_trail", "compute_trail", "no_hud_batch",
            "no_filtered_batch", "shared_hud_panel_atlas",
            "collision_polygon", "collision_capsule", "ground_individual", "ground_batched",
            "cpu_gun_effects", "full_hud_probe", "separate_hud_panel_layout", "previous_render_paths", "no_hit_shockwaves",
            "no_overdrive_shake", "no_overdrive_afterimage", "no_overdrive_screen", "no_overdrive_blend",
            "baked_ui_colors", "individual_enemy_parts", "individual_enemy_shadows",
            "no_enemy_labels", "debug_enemy_labels", "deferred_enemies", "deferred_enemy_depth",
            "deferred_enemy_depth_uniforms", "deferred_enemy_depth_cached_samples",
            "deferred_enemy_depth_cached_samples_fp16", "deferred_enemy_depth_cached_samples_fp16_offsets")


class GroundParticleClock:
    """입자 루프를 함수로 쪼개지 않고 상세 계측을 켠 동안만 구간을 기록한다."""

    def __init__(self, probe, parent):
        self.probe = probe
        self.parent = parent
        self.started = 0

    def start(self):
        self.started = perf_counter_ns()

    def mark(self, phase):
        ended = perf_counter_ns()
        elapsed = ended - self.started
        name = "ground.particle." + phase
        path = self.parent[3] + (name,)
        probe = self.probe
        probe.self_ns[name] += elapsed
        probe.stack_self_ns[path] += elapsed
        probe.ground_phase_calls[name] += 1
        if probe.frame_trace is not None:
            probe.frame_trace.timing(path, elapsed, elapsed)
        overhead = perf_counter_ns() - ended
        self.parent[2] += elapsed
        self.parent[4] += overhead
        probe.instrumentation_ns += overhead
        self.started = perf_counter_ns()


class RenderBreakdown:
    def __init__(self, app, *, detailed=False, variant="baseline", gpu_passes=False, ground_effects_detail=False,
                 memory_paths=False):
        if variant not in VARIANTS:
            raise ValueError("지원하지 않는 진단 조건이다.")
        self.app, self.detailed, self.variant = app, detailed or ground_effects_detail or memory_paths, variant
        self.memory = ScopeMemory() if memory_paths else None
        self.recorder = TimingRecorder(enabled=True, session="render-breakdown")
        self.active, self.frames = False, 0
        self.stack, self.originals = [], []
        self.calls = defaultdict(Counter)
        self.noop_calls = Counter()
        self.hud_submit_triggers = defaultdict(Counter)
        self.self_ns = Counter()
        self.stack_self_ns = Counter()
        self.instrumentation_ns = 0
        self.blur_requests = Counter()
        self.latest_ms = {}
        self.hooked = set()
        self.frame_trace = None
        self.scope_functions = {}
        self.collision_checks = self.collision_hits = 0
        self.combat_samples = Counter()
        self.combat_peaks = Counter()
        self.combat_alive_min = None
        self.ground_counts = Counter()
        self.ground_phase_calls = Counter()
        self.contact_shadow = None
        self.gpu_passes = gpu_passes
        self.ground_effects_detail = ground_effects_detail
        self.pass_timers = {}
        self.enemy_probe = None
        self.surface_draws = Counter()
        self.surface_angle_draws = 0

    def step(self, measuring):
        self.active = measuring
        self.frames += int(measuring)

    @contextmanager
    def scope(self, name):
        entered = perf_counter_ns() if self.active else 0
        parent_path = self.stack[-1][3] if self.stack else ()
        if not self.active:
            self.stack.append([name, 0, 0, parent_path, 0])
            try:
                yield
            finally:
                self.stack.pop()
            return
        path = parent_path + (name,)
        entry = [name, 0, 0, path, 0]
        self.stack.append(entry)
        started = entry[1] = perf_counter_ns()
        failed = False
        try:
            yield
        except BaseException:
            failed = True
            raise
        finally:
            ended = perf_counter_ns()
            elapsed = max(0, ended - started - entry[4])
            self.stack.pop()
            self.latest_ms[name] = elapsed/1e6
            own = max(0, elapsed-entry[2])
            self.self_ns[name] += own
            self.stack_self_ns[path] += own
            if self.frame_trace is not None:
                self.frame_trace.timing(path, elapsed, own)
            self.recorder._record(name, elapsed, failed)
            overhead = started - entered + perf_counter_ns() - ended
            self.instrumentation_ns += overhead
            if self.stack:
                self.stack[-1][2] += elapsed
                self.stack[-1][4] += entry[4] + overhead

    def replace(self, target, name, function):
        original = getattr(target, name)
        own = (hasattr(target, "__dict__") and name in target.__dict__
               or isinstance(getattr(type(target), name, None), property))
        self.originals.append((target, name, original, own))
        setattr(target, name, function(original))

    def method(self, target, name, label, *, skip=None, hud_phase=False, ground_phase=False):
        key = id(target), name
        if key in self.hooked:
            return
        self.hooked.add(key)
        def wrap(original):
            function = getattr(original, "__qualname__", label)
            if self.memory is not None and label in MEMORY_SCOPES:
                unmeasured = original
                def original(*args, **kwargs):
                    if not self.memory.active:
                        return unmeasured(*args, **kwargs)
                    with self.memory.scope(self.stack[-1][3]):
                        return unmeasured(*args, **kwargs)
            for scope in (("hud.probe." + label, "hud.draw." + label) if hud_phase else (label,)):
                self.scope_functions[scope] = function
            def measured(*args, **kwargs):
                if self.variant == skip:
                    return None
                if ground_phase:
                    return self._ground_sample(label, original, args, kwargs)
                actual = label
                if hud_phase:
                    phase = "probe" if self.app.hud.view._panel_probe is not None else "draw"
                    actual = "hud." + phase + "." + label
                if self.detailed or self.frame_trace is not None or label in ("world.total", "hud.total", "update.total"):
                    with self.scope(actual):
                        result = original(*args, **kwargs)
                else:
                    result = original(*args, **kwargs)
                if self.active and label == "world.ground_effects":
                    self.ground_counts.update(getattr(target, "stats", {}))
                if self.active and label == "world.surface":
                    self.surface_draws[args[0].split("/")[0]] += 1
                    self.surface_angle_draws += int(kwargs.get("angular_span") is not None)
                return result
            return measured
        self.replace(target, name, wrap)

    def _ground_sample(self, name, function, args, kwargs):
        if not self.active or not self.stack:
            return function(*args, **kwargs)
        entered = perf_counter_ns()
        parent = self.stack[-1]
        path = parent[3] + (name,)
        entry = [name, 0, 0, path, 0]
        self.stack.append(entry)
        started = perf_counter_ns()
        try:
            return function(*args, **kwargs)
        finally:
            ended = perf_counter_ns()
            elapsed = max(0, ended - started - entry[4])
            self.stack.pop()
            own = max(0, elapsed - entry[2])
            self.self_ns[name] += own
            self.stack_self_ns[path] += own
            self.ground_phase_calls[name] += 1
            if self.frame_trace is not None:
                self.frame_trace.timing(path, elapsed, own)
            overhead = started - entered + perf_counter_ns() - ended
            parent[2] += elapsed
            parent[4] += entry[4] + overhead
            self.instrumentation_ns += overhead

    def install_dialogue(self):
        view, renderer = self.app.hud.view, self.app.hud.renderer
        for name in ("dialogue", "panel_scanlines"):
            if callable(getattr(view, name, None)):
                self.method(view, name, name, skip="no_" + name, hud_phase=True)
        for name in ("text", "rich_text", "filtered_polygons"):
            if callable(getattr(renderer, name, None)):
                self.method(renderer, name, "renderer." + name)

    def install(self):
        view = getattr(self.app, "encounter_view", None)
        if view is not None and os.environ.get("FDRIVE_ENEMY_RENDER_PROBE") == "1":
            from .enemy_render_probe import EnemyRenderProbe
            self.enemy_probe = EnemyRenderProbe(self, view)
            self.enemy_probe.install()
        cached_samples = self.variant in ("deferred_enemy_depth_cached_samples",
            "deferred_enemy_depth_cached_samples_fp16", "deferred_enemy_depth_cached_samples_fp16_offsets")
        if cached_samples or self.variant in ("deferred_enemies", "deferred_enemy_depth", "deferred_enemy_depth_uniforms"):
            if view is None:
                raise ValueError("Deferred 적 비교에는 교전 장면이 필요하다.")
            self.replace(view, "deferred_enemy_enabled", lambda old: True)
            if self.variant != "deferred_enemies":
                self.replace(view, "deferred_enemy_screen_depth", lambda old: True)
            if self.variant == "deferred_enemy_depth_uniforms":
                self.replace(view, "deferred_enemy_batch_upload", lambda old: False)
            if cached_samples:
                self.replace(view, "deferred_enemy_cache_keypose_samples", lambda old: True)
            if self.variant in ("deferred_enemy_depth_cached_samples_fp16", "deferred_enemy_depth_cached_samples_fp16_offsets"):
                self.replace(view, "deferred_enemy_keypose_samples_fp16", lambda old: True)
            if self.variant == "deferred_enemy_depth_cached_samples_fp16_offsets":
                self.replace(view, "deferred_enemy_keypose_samples_offsets", lambda old: True)
        if view is not None and getattr(self, "gpu_passes", False) and self.enemy_probe is None:
            self.time_sampler("enemy_render", view, "_draw")
        app = self.app
        if self.gpu_passes and getattr(app, "world_smaa", None) is not None:
            self.time_sampler("world_smaa", app.world_smaa, "_resolve")
        if self.variant in ("no_enemy_labels", "debug_enemy_labels"):
            view = getattr(app, "encounter_view", None)
            if view is None:
                raise ValueError("적 이름표·체력 막대 대조에는 교전 장면이 필요하다.")
            self.replace(view, "show_enemy_labels", lambda old: self.variant == "debug_enemy_labels")
        atlas = getattr(view, "crowd_atlas", None)
        if self.variant == "individual_crowd_atlas":
            if atlas is None:
                raise ValueError("군집 아틀라스 비교에는 고정 아틀라스가 연결된 교전 장면이 필요하다.")
            self.replace(view, "batch_crowd_atlas", lambda old: False)
        if self.detailed and atlas is not None:
            self.method(atlas, "draw", "world.crowd_atlas.body_copy")
            self.method(atlas, "draw_bodies", "world.crowd_atlas.body_batch")
            self.method(atlas, "draw_shadows", "world.crowd_atlas.shadows")
        if self.variant in ("individual_enemy_parts", "individual_enemy_shadows"):
            view = getattr(app, "encounter_view", None)
            if view is None:
                raise ValueError("적 묶음 제출 대조에는 교전 장면이 필요하다.")
            self.replace(view, "batch_enemy_shadows", lambda old: False)
            if self.variant == "individual_enemy_parts":
                self.replace(view, "batch_enemy_parts", lambda old: False)
        if self.variant == "no_shadow":
            self.replace(app, "show_shadow", lambda old: False)
        player_mesh = getattr(app, "player_mesh", None)
        if self.gpu_passes and player_mesh is not None:
            self.time_sampler("player_mesh", player_mesh, "paint")
            self.time_sampler("player_mesh_shadow", player_mesh, "draw_shadow")
        if self.variant == "baked_ui_colors":
            self.replace(app.hud.renderer, "mask_tint_cache", lambda old: False)
        if self.variant == "shared_hud_panel_atlas":
            self.replace(app.hud.renderer, "panel_atlas_enabled", lambda old: True)
        feedback = getattr(app.hud, "overdrive_feedback", None)
        if feedback is not None:
            if self.variant == "no_overdrive_shake":
                self.replace(feedback, "shake_pixels", lambda old: 0)
            elif self.variant == "no_overdrive_afterimage":
                self.replace(feedback, "afterimage_opacity", lambda old: 0)
        if self.variant == "no_overdrive_screen":
            from ferrial_drive.rendering.pico_overdrive_feedback import PicoOverdriveFeedback
            self.replace(PicoOverdriveFeedback, "frame", lambda old: lambda *args, **kwargs: nullcontext())
        if self.variant == "no_overdrive_blend":
            view = app.hud.view
            self.replace(view, "transform_ui_colors", lambda old: lambda colors:
                dict(view._cached_overdrive_colors(colors)) if view.overdrive_palette else colors)
        if self.variant in ("cpu_gun_effects", "previous_render_paths") and getattr(app, "gun_renderer", None):
            self.replace(app.gun_renderer, "contact_instances", lambda old: None)
        if self.variant in ("full_hud_probe", "previous_render_paths"):
            self.replace(app.hud.view, "panel_layout_optimized", lambda old: False)
        if self.variant == "separate_hud_panel_layout":
            self.replace(app.hud.view, "merge_combat_panel_layout", lambda old: False)
        if self.variant in ("ground_individual", "ground_batched") and app.ground_effect_renderer is not None:
            self.replace(app.ground_effect_renderer, "backend", lambda old: self.variant.removeprefix("ground_"))
        self.method(app, "update", "update.total")
        for name, label in (("bind_hud_world", "update.targets"), ("update_guns", "update.guns"),
                            ("update_hud", "update.hud"), ("advance_encounter", "update.encounter")):
            if self.detailed and hasattr(app, name):
                self.method(app, name, label)
        if self.detailed:
            from ferrial_drive.rendering.part_atlas_residency import PartAtlasResidency
            from ferrial_drive.rendering.pico_ultimate_effects import PicoUltimateEffects
            from ferrial_drive.rendering.flash_quad_instances import FlashQuadInstances

            for target, name, label in (
                (app, "draw_mesh_player", "world.mesh_player"),
                (app, "draw_world_effects", "world.effects"),
                (app, "draw_missiles", "world.missiles"),
                (getattr(app, "action_effects", None), "draw", "world.action_effects"),
                (app, "draw_ultimate_effects", "world.ultimate_effects"),
                (PicoUltimateEffects, "_reserve", "world.ultimate_effects.reserve"),
                (PicoUltimateEffects, "_write_hit_quads", "world.ultimate_effects.hit_vertices"),
                (PicoUltimateEffects, "_submit", "world.ultimate_effects.submit"),
                (FlashQuadInstances, "draw", "world.ultimate_effects.instances"),
                (FlashQuadInstances, "_submit", "world.ultimate_effects.instance_submit"),
                (app, "apply_preview_control", "update.preview_control"),
                (app, "update_ground_effects", "update.ground_effects"),
                (app, "move_ultimate", "update.ultimate_move"),
                (app, "apply_ultimate_hits", "update.ultimate_hits"),
                (app, "emit_ultimate_hit_accents", "update.ultimate_hit_accents"),
                (getattr(app, "hit_shockwaves", None), "emit_energy_particles", "update.effects.spawn_energy_orbs"),
                (getattr(getattr(app, "sword_effects", None), "contact_effects", None),
                 "emit_metal_sparks", "update.effects.spawn_metal_sparks"),
                (getattr(app, "ultimate_effects", None), "emit_hit", "update.effects.spawn_hit_flash"),
                (app, "apply_action_hit", "update.action_hit"),
                (app.hud, "damage_target", "update.hud.damage_target"),
                (app.hud, "damage_targets", "update.hud.damage_batch"),
                (app.hud, "absorb", "update.hud.absorb"),
                (app, "update_part_angles", "update.part_angles"),
                (app, "sync_overdrive_modifiers", "update.overdrive"),
                (getattr(app, "controller", None), "update", "update.controller"),
                (getattr(app, "combat", None), "update", "update.player_combat"),
                (getattr(app, "camera", None), "update", "update.camera"),
                (getattr(app, "sound_cues", None), "update", "update.audio"),
                (getattr(app, "sound_player", None), "stop", "update.audio_stop"),
                (getattr(app, "hit_shockwaves", None), "update", "update.hit_shockwaves"),
                (getattr(app, "action_effects", None), "update", "update.action_effects"),
                (getattr(app, "ultimate_effects", None), "update", "update.ultimate_effects"),
                (app.hud, "update_world_view", "update.hud.world_view"),
                (app.hud, "update_break_feedback", "update.hud.break_feedback"),
                (app.hud, "emit_boundary_particles", "update.hud.emit_boundary_particles"),
                (getattr(app.hud, "damage_numbers", None), "update", "update.hud.damage_numbers"),
                (getattr(app.hud, "particle_system", None), "update", "update.hud.particles"),
                (getattr(app.hud, "absorption", None), "update", "update.hud.absorption"),
                (getattr(getattr(app.hud, "renderer", None), "compute_particles", None),
                 "poll_arrivals", "update.hud.poll_arrivals"),
                (PartAtlasResidency, "_upload_stream_pages", "atlas.stream.ready_uploads"),
            ):
                if target is not None and hasattr(target, name):
                    self.method(target, name, label)
        encounter = getattr(app, "encounter", None)
        if encounter is not None:
            for name in ("advance", "_think", "_move", "sync_health", "advance_reactions"):
                if self.detailed:
                    self.method(encounter, name, "update.enemies." + name)
            if self.detailed and hasattr(encounter, "_advance_enemies"):
                self.method(encounter, "_advance_enemies", "update.enemies.movement_step")
            if self.detailed and hasattr(encounter, "_advance_projectiles"):
                self.method(encounter, "_advance_projectiles", "update.enemies.projectiles")
            def sample_update(original):
                def update(*args, **kwargs):
                    result = original(*args, **kwargs)
                    if self.active:
                        alive = sum(enemy.alive for enemy in encounter.enemies.values())
                        self.combat_alive_min = alive if self.combat_alive_min is None else min(self.combat_alive_min, alive)
                        values = {"alive_enemies": alive, "enemy_projectiles": len(encounter.projectiles),
                                  "player_projectiles": sum(len(gun.projectiles) for gun in app.guns)}
                        self.combat_samples["frames"] += 1
                        for key, value in values.items():
                            self.combat_samples[key] += value
                            self.combat_peaks[key] = max(self.combat_peaks[key], value)
                        self.combat_samples["running_frames"] += encounter.result == "running"
                        self.combat_samples["overdrive_frames"] += bool(app.hud.state.overdrive)
                        self.combat_samples["paused_frames"] += bool(getattr(app, "paused", False) or getattr(app.hud, "blocking", False))
                        self.combat_samples["ranged_frames"] += app.hud.state.hud.active_weapon_kind == "ranged"
                    return result
                return update
            self.replace(app, "update", sample_update)
            if self.detailed and app.encounter_view is not None:
                from ferrial_drive.rendering.enemy_gl_sheet import EnemyGlSheet
                from ferrial_drive.rendering.crowd_instance_frame import CrowdInstanceFrame
                from ferrial_drive.rendering.enemy_crowd_atlas import EnemyCrowdAtlas
                from ferrial_drive.rendering.enemy_part_batch import EnemyPartBatch, SheetTarget
                from ferrial_drive.rendering.part_upscale import PartSheetUpscaler

                self.method(SheetTarget, "reserve", "world.enemies.sheet_reserve")
                if hasattr(EnemyCrowdAtlas, "prepare_instances"):
                    self.method(EnemyCrowdAtlas, "prepare_instances", "world.crowd_atlas.prepare_instances")
                    self.method(CrowdInstanceFrame, "upload_frame", "world.crowd_atlas.frame_upload")
                    self.method(CrowdInstanceFrame, "draw", "world.crowd_atlas.draw_range")
                self.method(EnemyCrowdAtlas, "prepare_compute", "world.crowd_atlas.compute_prepare")
                self.method(EnemyGlSheet, "_prepare_targets", "world.enemies.sheet_targets")
                self.method(PartSheetUpscaler, "draw", "world.sheet_upscale")
                self.method(EnemyPartBatch, "_paint_groups", "world.enemies.paint_groups")
                self.method(app.encounter_view, "draw", "world.enemies.draw_total")
                humanoid = getattr(app.encounter_view, "humanoid_mesh", None)
                if humanoid is not None:
                    prepare = "prepare_all" if hasattr(humanoid, "prepare_all") else "prepare"
                    self.method(humanoid, prepare, "world.enemies.humanoid.prepare_poses")
                    self.method(humanoid, "draw_bodies", "world.enemies.humanoid.bodies")
                    self.method(humanoid, "draw_shadows", "world.enemies.humanoid.shadows")
                for method in ("_draw_bodies", "_draw_crowd_bodies", "_select_shared_bodies", "_draw_test_status",
                               "_draw_attack_effects"):
                    if hasattr(app.encounter_view, method):
                        self.method(app.encounter_view, method, "world.enemies." + method.lstrip("_"))
                batch = getattr(encounter, "movement_batch", None)
                if hasattr(batch, "visible_rows"):
                    self.method(type(batch), "visible_rows", "world.enemies.cull")
                    if hasattr(batch, "visible_projectiles"):
                        self.method(type(batch), "visible_projectiles", "world.enemies.projectile_projection")
                    from ferrial_drive.combat import enemy_movement_batch
                    self.method(enemy_movement_batch, "_step", "update.enemies.compiled_step")
                for sprite in getattr(app.encounter_view, "sprites", {}).values():
                    for method in ("prepare_bodies", "draw_near_shadows", "prepare_frame"):
                        if hasattr(sprite, method):
                            self.method(sprite, method, "world.enemies." + method)
        if self.detailed and getattr(app, "gun_renderer", None) is not None:
            self.method(app.gun_renderer, "draw", "world.gun_effects")
        if getattr(app, "shockwave_renderer", None) is not None:
            shockwaves = app.shockwave_renderer
            self.method(shockwaves, "draw", "world.hit_shockwaves", skip="no_hit_shockwaves")
            if self.detailed:
                self.method(shockwaves.gun, "draw", "world.hit_shockwaves.rings")
                self.method(shockwaves.energy_particles, "draw", "world.hit_shockwaves.orbs")
        if self.variant in ("collision_polygon","collision_capsule"):
            self.replace(app.sword_effects,"hitbox_type",lambda old:self.variant.removeprefix("collision_"))
        if app.sword_effects is not None:
            def update_wrapper(original):
                def update(*a,**kw):
                    with self.scope("update.sword_effects"):
                        result = original(*a,**kw)
                    if self.active:
                        self.collision_checks += app.sword_effects.last_collision_checks
                        self.collision_hits += len(app.sword_effects.hits)
                    return result
                return update
            self.replace(app.sword_effects,"update",update_wrapper)
        if self.variant == 'no_hud_batch':
            self.replace(app.hud.renderer.batch_queue, 'enabled', lambda old: False)
        if self.variant == 'no_filtered_batch':
            self.replace(app.hud.renderer, 'filtered_polygons_batch_enabled', lambda old: False)
        if self.variant in ("cpu_trail", "compute_trail"):
            self.replace(app.sword_renderer,"trail_backend",lambda old: self.variant.removesuffix("_trail"))
        if self.detailed:
            self.method(app, "draw", "render.total")
        self.method(app, "draw_world", "world.total")
        self.method(app.hud, "draw", "hud.total", skip="no_hud")
        if self.variant == "no_world":
            self.replace(app, "draw_world", lambda original: lambda: app.camera.world_to_screen(
                app.projection.project(app.controller.position_m)))
        if self.variant in ("no_world", "no_camera_blur"):
            self.replace(app.hud.view, "world_motion_blur", lambda original: lambda *a, **kw: nullcontext())
        world = [(app.ground, "draw", "world.ground", None),
                 (app.ground_effect_renderer, "draw", "world.ground_effects", "no_ground_effects"),
                 (app.sword_renderer, "draw_echoes", "world.echoes", "no_echoes"),
                 (app.sword_renderer, "draw_trail", "world.trail", "no_trail"),
                 (app.sword_renderer, "draw_body_wind", "world.body_wind", "no_body_wind")]
        player_mesh = getattr(app, "player_mesh", None)
        if player_mesh is not None:
            if self.detailed:
                from ferrial_drive.rendering.runtime_mesh import MeshSkeleton, SkinMotion
                for target, method in ((SkinMotion, "sample"), (SkinMotion, "sample_many"),
                                       (MeshSkeleton, "world_pose"), (MeshSkeleton, "palette")):
                    if hasattr(target, method):
                        self.method(target, method, "mesh." + method)
            world.extend([(player_mesh, "body", "player.mesh.pose", None),
                          (player_mesh, "paint", "player.mesh.submit", None),
                          (player_mesh, "draw_shadow", "player.mesh.shadow", None),
                          (app, "draw_mesh_echoes", "player.mesh.echoes", "no_echoes")])
        if app.ground_effect_renderer is not None:
            self._install_ground_effects(app.ground_effect_renderer)
        for target, name, label, skip in world:
            if target is not None and hasattr(target, name):
                self.method(target, name, label, skip=skip)

        if self.detailed or self.variant in ("no_auxiliary", "no_ui_blur"):
            from ferrial_drive.ui import weapon_card
            self.method(weapon_card, "draw_auxiliary_slot", "auxiliary", skip="no_auxiliary", hud_phase=True)
        for name in ("radar", "dialogue", "resources"):
            if self.variant == "no_" + name and not self.detailed:
                self.method(app.hud.view, name, name, skip=self.variant, hud_phase=True)
        if self.variant == "no_rings" and not self.detailed:
            self.method(app.hud.renderer, "ring", "renderer.ring", skip=self.variant)
        if self.detailed:
            from ferrial_drive.ui import hud_renderer

            view = app.hud.view
            self.method(view, "prepare_panel_effects", "hud.prepare")
            if hasattr(view, "paint_combat_panel_backgrounds"):
                self.method(view, "paint_combat_panel_backgrounds", "hud.panel_backgrounds")
            for name in ("weapons", "resources", "minimap", "radar", "target", "absorption",
                         "perspective_counter", "player_health", "ultimate_icon"):
                self.method(view, name, name, skip="no_"+name, hud_phase=True)
            for name in ("film_grain", "scanline_layer", "ring", "neon_text"):
                self.method(app.hud.renderer, name, "renderer." + name, skip="no_rings" if name == "ring" else None)
            for name, label in (("_scanline_batch_polygon", "hud.scanlines.raster_transform"),
                                ("_paint_scanline_layer", "hud.scanlines.prepare_vertices"),
                                ("_filtered_texture", "hud.panel_mask.build")):
                if hasattr(app.hud.renderer, name):
                    self.method(app.hud.renderer, name, label)
            self.method(hud_renderer, "visible_panel_polygon", "hud.scanlines.clip")
            self.install_dialogue()
            self._install_text_detail(app.hud.renderer, view)
            numbers = getattr(app.hud, "damage_numbers", None)
            for name in ("_advance_popups", "_release_pending", "_prune_hit_counts", "_create_popup",
                         "_popup_metrics", "_vacant_position", "_vacant_cone_position", "create_group_popup"):
                if callable(getattr(numbers, name, None)):
                    self.method(numbers, name, "damage_numbers." + name.lstrip("_"))
            self._install_sdl_counts(app.pico)
            self._install_hud_submissions(app.hud.renderer)
            native = getattr(app.pico, "fdrive_native_gl", None)
            if native is not None:
                self.method(native, "_draw", "NativeGlRenderer._draw")
                stream = native.vertex_stream
                self.method(stream, "submit", "NativeVertexStream.submit")
                self.method(stream, "_draw_direct", "NativeVertexStream.draw_direct")
                self.method(stream, "BufferSubData", "NativeVertexStream.upload")
        self._install_blur(app.hud.renderer)
        return self

    def _install_ground_effects(self, renderer):
        batch = renderer.batch_sampler
        if self.detailed:
            self.method(renderer, "_prepare_particles", "ground.particle_processing")
            self.method(batch, "render", "ground.batch_render")
            for method, label in (("_save_upload_state", "save_gl_state"), ("_upload_instances", "upload"),
                                  ("_configure_view", "viewport_clip"), ("_submit_runs", "submit"),
                                  ("_restore_upload_state", "restore_gl_state")):
                self.method(batch, method, "ground." + label)
        if self.ground_effects_detail:
            def layer_wrapper(original):
                def draw(*args, **kwargs):
                    label = "ground.foreground" if kwargs.get("foreground", False) else "ground.background"
                    with self.scope(label):
                        return original(*args, **kwargs)
                return draw

            self.replace(renderer, "draw", layer_wrapper)
            self.replace(renderer, "phase_clock", lambda old: self._ground_particle_clock)
            for method, label in (("begin", "reset_batch"), ("append", "append_instance"),
                                  ("_grow_cpu_buffer", "grow_cpu_buffer"), ("_pack_instance", "pack_instance"),
                                  ("_bind_artwork", "bind_atlas"), ("glGenTextures", "glGenTextures"),
                                  ("glTexImage2D", "glTexImage2D"), ("glTexSubImage2D", "glTexSubImage2D"),
                                  ("glDrawArraysInstanced", "glDrawArraysInstanced")):
                self.method(batch, method, "ground." + label, ground_phase=True)
        if self.gpu_passes and renderer.backend == "batched":
            self.time_sampler("ground_effects_upload", batch, "glTexSubImage2D")
            self.time_sampler("ground_effects_draw", batch, "glDrawArraysInstanced")

    def _ground_particle_clock(self):
        return GroundParticleClock(self, self.stack[-1]) if self.active and self.stack else None

    def _install_sdl_counts(self, pico):
        native = getattr(pico, "fdrive_native_gl", None) is not None
        for name in ("SDL_RenderGeometry", "SDL_RenderCopy", "SDL_RenderCopyEx", "SDL_RenderCopyF",
                     "SDL_RenderCopyExF", "SDL_RenderDrawLine", "SDL_RenderDrawLines", "SDL_RenderFillRect", "SDL_RenderFillRects",
                     "SDL_SetRenderTarget", "SDL_RenderFlush", "SDL_CreateTexture", "SDL_CreateTextureFromSurface"):
            if not hasattr(pico, name):
                continue

            label = "NativeGlRenderer.flush" if native and name == "SDL_RenderFlush" else name

            def wrapper(original, api=label):
                def counted(*args):
                    if self.active:
                        if native and api == "SDL_SetRenderTarget":
                            backend = pico.fdrive_native_gl
                            if backend.texture_for(args[1]) is backend.target:
                                self.noop_calls["same_render_target"] += 1
                        owner = self.stack[-1][0] if self.stack else "outside"
                        domain = next((entry[0] for entry in self.stack if entry[0] in ("hud.total", "world.total")), "outside")
                        self.calls[domain][api] += 1
                        if owner == "renderer.scanline_layer" and api == "SDL_RenderGeometry":
                            owner = "hud.submit.scanlines"
                        if owner != domain:
                            self.calls[owner][api] += 1
                    return original(*args)
                return counted
            self.replace(pico, name, wrapper)

    def _install_text_detail(self, renderer, view):
        atlas = getattr(renderer, "text_atlas", None)
        atlas_phases = (("get", "atlas_lookup"), ("_allocate", "atlas_allocate"),
                        ("_padded_pixels", "atlas_pack"), ("_upload", "atlas_upload"))
        for target, phases in (
            (renderer, (("_measure", "measure"), ("_text_texture", "texture_cache"),
                        ("_text_surface", "surface"), ("_draw_neon_glow", "glow"),
                        ("_neon_glow_surface", "glow_surface"), ("_draw_neon_core", "core"),
                        ("_neon_core_surface", "core_surface"), ("_submit_atlas_text", "enqueue"),
                        ("_queue_damage_quad", "enqueue"))),
            (atlas, atlas_phases),
            (getattr(renderer, "damage_text_atlas", None), atlas_phases),
            (getattr(renderer, "dynamic_text_atlas", None), atlas_phases),
        ):
            for name, phase in phases:
                if callable(getattr(target, name, None)):
                    self.method(target, name, "text." + phase)
        if callable(getattr(view, "draw_damage_popups", None)):
            self.method(view, "draw_damage_popups", "hud.draw.damage_popups")
        elif callable(getattr(view, "damage_number", None)):
            self.method(view, "damage_number", "hud.draw.damage_number")

    def _install_hud_submissions(self, renderer):
        queue = getattr(renderer, "batch_queue", None)
        if queue is None:
            return

        def wrap(original):
            def flush():
                if self.active and queue.kind is None:
                    self.noop_calls["empty_batch_flush"] += 1
                if not self.active or queue.kind is None or not any(row[0] == "hud.total" for row in self.stack):
                    return original()
                texture = queue.texture
                if queue.kind == "rectangles":
                    label = "rectangles"
                elif queue.contains_text:
                    label = "text_atlas"
                elif texture is None:
                    label = "untextured"
                elif any(texture is item for item in renderer.scanline_textures.values()):
                    label = "scanlines"
                else:
                    label = "other_textured"
                # 호출 위치와 관계없이 큐에 남은 도형의 실제 제출 시간을 기록한다.
                self.hud_submit_triggers[label][self.stack[-1][0]] += 1
                with self.scope("hud.submit." + label):
                    return original()
            return flush

        self.replace(queue, "flush", wrap)

    def _install_blur(self, renderer):
        def wrapper(original):
            @contextmanager
            def blur(*args, **kwargs):
                domain = "hud" if any(entry[0] == "hud.total" for entry in self.stack) else "world"
                # 가벼운 계측에서도 바깥 HUD 범위로 카메라와 UI 필터를 구분한다.
                if self.variant == "no_ui_blur" and domain == "hud":
                    yield
                    return
                if self.active:
                    self.blur_requests[domain] += 1
                context = original(*args, **kwargs)
                if not self.detailed or not self.active:
                    with context:
                        yield
                    return
                with self.scope(domain + ".blur.setup"):
                    context.__enter__()
                try:
                    yield
                except BaseException:
                    with self.scope(domain + ".blur.composite"):
                        suppress = context.__exit__(*sys.exc_info())
                    if not suppress:
                        raise
                else:
                    with self.scope(domain + ".blur.composite"):
                        context.__exit__(None, None, None)
            return blur
        self.replace(renderer, "directional_blur", wrapper)

    def time_sampler(self, name, sampler, method="draw"):
        from .texture_metrics import GpuFrameTimer

        if name not in self.pass_timers:
            self.pass_timers[name] = GpuFrameTimer(self.app.pico)
        timer = self.pass_timers[name]

        def wrap(original):
            def draw(*args, **kwargs):
                if not self.active:
                    return original(*args, **kwargs)
                timer.begin()
                try:
                    return original(*args, **kwargs)
                finally:
                    timer.end()
            return draw
        self.replace(sampler, method, wrap)

    def report(self):
        from .frame_benchmark import distribution

        for timer in self.pass_timers.values():
            timer.collect()
        snapshot = self.recorder.snapshot()
        renderer = getattr(getattr(self.app, 'hud', None), 'renderer', None)
        queue = getattr(renderer, 'batch_queue', None)
        encounter = getattr(self.app, "encounter", None)
        view = getattr(self.app, "encounter_view", None)
        combat_frames = self.combat_samples["frames"]
        combat = None if encounter is None else {
            "sampled_frames": combat_frames, "sampling": "측정 구간 update 직후. 준비 프레임 제외.",
            "initial_enemies": getattr(encounter.enemies, "total_count", len(encounter.enemies)), "alive_min": self.combat_alive_min,
            "movement_backend": "numba" if getattr(encounter, "movement_batch", None) is not None else "python",
            "mean": {key: self.combat_samples[key] / combat_frames if combat_frames else None
                     for key in ("alive_enemies", "enemy_projectiles", "player_projectiles")},
            "peak": dict(self.combat_peaks), "running_frames": self.combat_samples["running_frames"],
            "overdrive_frames": self.combat_samples["overdrive_frames"],
            "paused_frames": self.combat_samples["paused_frames"],
            "ranged_frames": self.combat_samples["ranged_frames"],
            "final_result": encounter.result,
            "enemy_rendering_last": dict(view.primitives.stats) if view is not None else None}
        return {"detailed": self.detailed, "variant": self.variant, "frames": self.frames,
                **({"enemy_probe": self.enemy_probe.report()} if self.enemy_probe else {}),
                **({"memory_paths": self.memory.report()} if self.memory is not None else {}),
                "ground_effects_detail": self.ground_effects_detail,
                "ground_effects_detail_calls": dict(self.ground_phase_calls),
                "gpu_pass_elapsed_ms": {name: distribution(timer.samples_ms) for name, timer in self.pass_timers.items()},
                "surface_draws_by_motion": dict(self.surface_draws),
                "surface_angle_draws": self.surface_angle_draws,
                "ground_effects_backend": getattr(getattr(self.app, "ground_effect_renderer", None), "backend", None),
                "ground_effects_per_frame": {key: value / max(1, self.frames) for key, value in self.ground_counts.items()},
                "combat_activity": combat,
                "hud_batch_enabled": queue.enabled if queue is not None else False,
                "hud_batch_last": dict(queue.stats) if queue is not None and queue.enabled else None,
                "timings": snapshot,
                "scope_functions": dict(self.scope_functions),
                "flamegraph_order": "first_call",
                "flamegraph_stacks": [{"stack": list(path), "self_wall_ns": own}
                                      for path, own in self.stack_self_ns.items()],
                "self_ms_per_frame": {k: v / max(1, self.frames) / 1e6 for k, v in self.self_ns.items()},
                "instrumentation_overhead_ms_per_frame": self.instrumentation_ns / max(1, self.frames) / 1e6,
                "noop_calls": dict(self.noop_calls),
                "sdl_calls_per_frame": {k: {api: count/max(1, self.frames) for api, count in counts.items()}
                                        for k, counts in self.calls.items()},
                "hud_submit_triggers_per_frame": {
                    label: {trigger: count / max(1, self.frames) for trigger, count in counts.items()}
                    for label, counts in self.hud_submit_triggers.items()},
                "blur_requests_per_frame": {k: v/max(1, self.frames) for k, v in self.blur_requests.items()},
                "collision_checks_per_frame":self.collision_checks/max(1,self.frames),
                "collision_hits":self.collision_hits,
                "semantics": "등록한 구간의 wall 시간. 자식 계측 기록 비용은 함수 시간에서 제외하고 instrumentation_overhead에 분리한다. 자체 시간에는 미등록 하위 함수가 포함된다. cProfile 콜백과 계측 래퍼 진입 비용은 정확히 분리할 수 없으므로 전수 호출 시간은 원시 관측값이다."}

    def close(self):
        self.frame_trace = None
        if self.enemy_probe is not None:
            self.enemy_probe.close()
            self.enemy_probe = None
        for target, name, original, own in reversed(self.originals):
            if own:
                setattr(target, name, original)
            else:
                delattr(target, name)
        self.originals.clear()
        self.hooked.clear()
        for timer in self.pass_timers.values():
            timer.close()
        self.pass_timers.clear()
        if self.contact_shadow is not None:
            self.contact_shadow.close()
            self.contact_shadow = None
