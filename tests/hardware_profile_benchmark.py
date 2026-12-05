"""하한 사양 기능·자원 제한 벤치마크
Windows 자식 프로세스에 CPU·커밋 메모리 제한을 적용하고 FHD 최소 60FPS·권장 165FPS 예산을 측정한다.
기본은 직접 조작이며 --scenario combat으로 다수 적 교전, --scenario training으로 본편 맵 훈련을 측정한다.
UHD 630 처리량을 에뮬레이션하지 않는다.
Combat Test와 튜토리얼 플레이의 하드웨어 벤치마크 선택이 이 엔진을 호출한다. 직접 CLI 실행도 지원한다.
"""

from datetime import datetime
import argparse
import json
import os
from pathlib import Path
import platform
import sys


ROOT = Path(__file__).resolve().parents[1]
UNIT_TEST_ENTRYPOINT = "standalone"
UNIT_TEST_RUNNER_HIDDEN = True
UNIT_TEST_SUPPORTS_MUTE = True
UNIT_TEST_PRESETS = (
    {"id": "combat_180", "label": "180기", "cli_only": True,
     "args": ["--scenario", "combat", "--enemy-count", "180", "--player-hp", "100000",
              "--quality", "medium", "--upscale-aa", "off", "--detail", "--memory-paths"]},
    {"id": "crowd_1000", "label": "1,000기 · 제한 없음", "cli_only": True,
     "args": ["--scenario", "combat", "--enemy-count", "1000", "--enemy-spacing-m", "24", "--player-hp", "100000",
              "--gpu-profile", "none", "--no-resource-limits", "--detail", "--memory-paths"]},
    {"id": "mesh_full_180", "label": "180기 · 원본 256²", "cli_only": True,
     "args": ["--scenario", "combat", "--enemy-count", "180", "--player-hp", "100000",
              "--quality", "medium", "--upscale-aa", "off", "--detail",
              "--mesh-catalog", "data/runtime/player_mesh/r01/catalog.json", "--mesh-texture-size", "256"]},
    {"id": "combat", "label": "30기 · 2 GiB 제한", "cli_only": True,
     "args": ["--scenario", "combat", "--detail"]},
    {"id": "movement", "label": "이동·검 훈련장", "cli_only": True,
     "args": ["--scenario", "sword", "--detail"]},
    {"id": "combat_native", "label": "30기 · 제한 없음", "cli_only": True,
     "args": ["--scenario", "combat", "--detail", "--gpu-profile", "none", "--no-resource-limits"]},
)


def split_instrumentation(options):
    """테스트가 넘긴 인자에서 계측 선택을 떼어 (남은 인자, 기본 계측 인자)로 돌려준다."""
    if "--no-instrumentation" not in options:
        return list(options), ["--detail", "--memory-paths"]
    # 상세 함수·메모리 계측을 끈다. CPU·GPU를 나눠 보도록 프레임당 GPU 질의 하나는 유지한다.
    options = [option for option in options if option != "--no-instrumentation"]
    if {"--detail", "--memory-paths"} & set(options):
        raise SystemExit("--no-instrumentation은 --detail·--memory-paths와 함께 사용할 수 없다.")
    return options, []


def prepare_auto_cycle(program, *, weapon="sword", overdrive=False, dash=False):
    """게임의 초기화·무장 전환·강제 발동 경로로 반복 입력을 준비한다."""
    program.reset()
    program.set_energy_level(3)
    if weapon == "smg":
        program.perform_hud_action("swap")
    if overdrive:
        program.perform_hud_action("overdrive")
    program.mouse = (program.window_size[0] * .8, program.window_size[1] * .5)
    program.attack_held = True
    if dash:
        program.keys.update(("d", "left_shift"))


def aim_at_enemy(program):
    """실제 살아 있는 적 중 가장 가까운 적을 마우스 조준점으로 선택한다."""
    encounter = getattr(program, "encounter", None)
    if encounter is None:
        return
    alive = [enemy for enemy in encounter.enemies.values() if enemy.alive]
    if alive:
        px, py = program.controller.position_m
        enemy = min(alive, key=lambda row: (row.position_m.x - px)**2 + (row.position_m.y - py)**2)
        x, y = program.projection.project((enemy.position_m.x, enemy.position_m.y))
        program.mouse = program.camera.world_to_screen((x, y - enemy.profile.height_pixels))


def step_combat_cycle(program, frame, fps):
    from math import cos, sin, tau

    seconds = max(0, frame) / fps
    angle = seconds * tau / 2
    width, height = program.window_size
    program.mouse = (width / 2 + cos(angle) * width * .28, height / 2 + sin(angle) * height * .28)
    period = max(1, round(fps * 2))
    phase = max(frame, 0) % period
    if frame >= period and phase <= round(fps * .5):
        desired = "ranged" if frame // period % 2 else "melee"
        if program.hud.state.hud.active_weapon_kind != desired:
            program.perform_hud_action("swap")
    program.keys.discard("d")
    if frame >= 0 and round(fps * .55) <= phase < round(fps * 1.3):
        program.keys.add("d")


def run_worker(args, applied, profile):
    # 부모가 제한 적용을 확인한 뒤에만 게임·Pico2D 모듈을 가져온다.
    from contextlib import nullcontext
    import ctypes as ct
    from dataclasses import asdict, replace
    from time import perf_counter
    from ferrial_drive.combat.movement_application import MovementApplication
    from ferrial_drive.combat.encounter_application import EncounterApplication
    from ferrial_drive.diagnostics.render_breakdown import RenderBreakdown
    from ferrial_drive.diagnostics.frame_benchmark import benchmark_program
    from ferrial_drive.diagnostics.interactive_frame_trace import InteractiveFrameTrace
    from ferrial_drive.diagnostics.gpu_profile import Uhd630Profile
    from ferrial_drive.diagnostics.draw_api_probe import DrawApiProbe
    from ferrial_drive.diagnostics.dxgi_memory import DxgiProcessMemory, sample_if_pdh_missing
    from ferrial_drive.gl_error_check import per_call_check_active
    from ferrial_drive.diagnostics.texture_metrics import ProcessGpuMemory, bind_gl, process_memory, texture_cache_counter_status
    from ferrial_drive.rendering import PicoCanvas
    from ferrial_drive.settings import GameSettingsStore
    gpu_pass_fallback = args.gpu_passes and "FDRIVE_CROWD_BACKEND" not in os.environ
    if gpu_pass_fallback:
        # GPU 패스 계측은 Python의 CrowdComputeFrame._dispatch를 감싼다.
        os.environ["FDRIVE_CROWD_BACKEND"] = "python"
    from ferrial_drive.diagnostics.report_replay import ReportReplay
    replay = ReportReplay(args.report_replay) if args.report_replay else None
    if replay:
        args.frames = min(args.frames, len(replay.deltas))

    args.output.mkdir(parents=True, exist_ok=True)
    # 저장된 설정을 격리 복사한다. 품질 이름을 특정 해상도로 가정하지 않는다.
    settings_path = args.output / "settings.json"
    initial_settings = GameSettingsStore().load()
    if args.quality is not None:
        initial_settings = replace(initial_settings, texture_quality=args.quality)
    if args.upscale_aa is not None:
        initial_settings = replace(initial_settings, upscale_aa=args.upscale_aa)
    GameSettingsStore(settings_path).save(initial_settings)
    training = args.scenario == "training"
    use_encounter = training or args.scenario == "combat" or (
        args.scenario == "sword" and not (args.demo or args.combat_cycle))
    application_type = EncounterApplication if use_encounter else MovementApplication
    full_call_trace = None
    if args.full_call_frames is not None:
        from ferrial_drive.diagnostics import gpu_profile
        from ferrial_drive.diagnostics.exhaustive_trace import ExhaustiveTrace
        full_call_trace = ExhaustiveTrace(args.full_call_frames or None)
        bind_unnamed = gpu_profile.raw_bind_gl

        def bind_named(pico, name, restype, argtypes):
            function = bind_unnamed(pico, name, restype, argtypes)
            full_call_trace.register(function, f"[gl] {name}")
            return function

        # 주소로 만드는 GL 함수는 이름이 없다. 이 벤치마크 자식 프로세스에서만 바인딩을 감싼다.
        gpu_profile.raw_bind_gl = bind_named
    encounter_options = {}
    save_directory = None
    if training:
        # 튜토리얼 플레이와 같은 본편 실행부로 맵 훈련을 연다. 체크포인트 저장은 임시 폴더에 격리한다.
        from tempfile import TemporaryDirectory
        from game.application import GameRenderSession
        from tutorial_training_test import tutorial_application
        save_directory = TemporaryDirectory(prefix="fdrive_tutorial_")
        application_type = lambda config, **options: tutorial_application(
            args.checkpoint, adv_save_dir=Path(save_directory.name),
            render_session=GameRenderSession(args.render_driver), **options)
    elif use_encounter:
        default_encounter = (ROOT / "samples/combat_test_v1_5/encounter.json" if args.scenario == "combat"
                             else ROOT / "game/training_encounter.json")
        encounter_options = dict(encounter_path=args.encounter or default_encounter, enemy_count=args.enemy_count,
                                 enemy_spacing_m=args.enemy_spacing_m, player_hp=args.player_hp,
                                 crowd_atlas_enabled=not args.legacy_enemy_render)
    app = application_type(args.config, demo=args.demo or args.scenario == "demo", settings_file=settings_path,
                           profile=args.output / "timings.json",
                           mesh_catalog=args.mesh_catalog,
                           mesh_texture_size=args.mesh_texture_size,
                           mute=args.mute,
                           **encounter_options)
    if list(app.window_size) != profile["resolution"]:
        raise ValueError("프로필과 훈련장 설정의 출력 해상도가 다르다.")
    gpu_memory = ProcessGpuMemory()
    dxgi_memory = None
    result = {"status": "error", "scenario": args.scenario, "profile": profile, "resources_applied": applied,
              "python": sys.version, "resolution": app.window_size, "input_mode": "auto" if args.auto else "interactive",
              "measured_at": datetime.now().astimezone().isoformat(),
              "command": sys.argv[1:],
              "demo": app.demo, "render_driver": args.render_driver,
              "combat_cycle": args.combat_cycle, "player_pipeline": app.player_pipeline, "audio_muted": args.mute,
              "upscale_aa": initial_settings.upscale_aa,
              "target_backend": "columns", "training_checkpoint": args.checkpoint if training else None,
              "instrumentation": {"detailed": args.detail, "gpu_passes": args.gpu_passes,
                                  "ground_effects_detail": args.ground_effects_detail,
                                  "replay_slow_frames": args.replay_slow_frames,
                                  "full_call_frames": "all" if args.full_call_frames == [] else args.full_call_frames or []},
              "auto_input": {"weapon": args.auto_weapon, "overdrive": args.auto_overdrive, "dash": args.auto_dash,
                             "reset_seconds": 2, "aim": "nearest_alive" if use_encounter else "fixed"}
                            if args.auto else None,
              "host": {"platform": platform.platform(), "processor": platform.processor(), "logical_cpus": os.cpu_count()},
              "limitations": "실기 성능 보정 없음. 현재 설정의 적 수만 측정하며 UHD 630 처리량·메모리 대역폭 재현 없음."}
    if args.combat_cycle:
        result["auto_input"] = {"cycle": "movement_swap", "aim": "circle", "reset_seconds": None}
    if replay is not None:
        result.update(input_mode="report_replay", auto_input=None)
    if os.name == "nt":
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            result["host"]["processor_name"] = winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
    draw_api_probe = DrawApiProbe() if os.environ.get("FDRIVE_DRAW_API_PROBE") == "1" else None
    if draw_api_probe and (os.environ.get("FDRIVE_CROWD_BACKEND", "python") != "python"
                           or args.full_call_frames is not None or args.compare):
        raise ValueError("Draw API 진단은 Python 경로의 단일 실행에서 사용한다. 전수 호출 추적과 분리한다.")
    try:
        with draw_api_probe if draw_api_probe else nullcontext(), PicoCanvas(*app.window_size, "Ferrial Drive | Hardware benchmark",
                        driver=args.render_driver, vsync=False) as canvas:
            native = getattr(canvas.pico, "fdrive_native_gl", None)
            if native is not None:
                result["native_vertex_submission"] = "vbo"
            guard = None if args.gpu_profile == "none" else Uhd630Profile(canvas.pico)
            with guard if guard else nullcontext():
                query = bind_gl(canvas.pico, "glGetString", ct.c_char_p, [ct.c_uint])
                result["actual_gl"] = {name: query(enum).decode(errors="replace") for name, enum in
                                       (("vendor", 0x1F00), ("renderer", 0x1F01), ("version", 0x1F02))}
                result["renderer"] = asdict(canvas.info)
                dxgi_memory = DxgiProcessMemory(result["actual_gl"]["vendor"])
                result["gpu_hardware_texture_cache"] = texture_cache_counter_status(canvas.pico)
                result["resource_samples"] = samples = []
                result["dxgi_sampling"] = "outside_frames_or_pdh_missing"
                result["pyopengl_per_call_error_check"] = per_call_check_active()

                def sample_resources(frame, phase):
                    ram, vram = process_memory(), gpu_memory.sample()
                    # 프레임 중의 DXGI 조회는 직접 조작을 멈추게 한다. 로딩 직후와 측정 종료 후는 항상 조회한다.
                    dxgi = sample_if_pdh_missing(dxgi_memory, vram,
                                                 always=phase in ("after_load", "after_benchmark"))
                    samples.append({"frame": frame, "phase": phase, "ram": ram, "vram": vram, "dxgi": dxgi,
                                    "weapon": app.weapon_animation.kind, "switching_weapon": app.weapon_animation.switching,
                                    "atlas_gpu_storage_bytes": 0,
                                    "player_mesh_gpu_storage_bytes": app.player_mesh.storage_bytes if app.player_mesh else 0})

                enemy_samples = []

                def sample_enemy_textures(frame, phase):
                    view = getattr(app, "encounter_view", None)
                    if view is None:
                        return
                    sprites = view.sprites.values()
                    caches = [sprite.resource.cache for sprite in sprites if sprite.part_counts]
                    enemy_samples.append({"frame": frame, "phase": phase,
                        "enemy_pbr_gpu_allocated_bytes": sum(cache.gpu_storage_bytes + cache.pooled_bytes for cache in caches),
                        "enemy_pbr_uploaded_bytes": sum(cache.uploaded_bytes for cache in caches),
                        "enemy_pbr_resident_directions": sum(len(sprite.resource.residency.resources)
                                                             for sprite in sprites if sprite.part_counts),
                        "enemy_pose_cache_bytes": sum(sprite.pose_cache.bytes for sprite in sprites if sprite.pose_cache),
                        "enemy_crowd_atlas_bytes": view.crowd_atlas.bytes if view.crowd_atlas else 0,
                        "pbr_pose_requests": view.primitives.stats.get("pbr_pose_requests", 0),
                        "fallback_poses": view.primitives.stats.get("fallback_poses", 0)})

                commit_limit = applied.get("process_memory_limit_bytes", 0)
                reserve = min(128 * 1024**2, commit_limit // 16)

                def within_commit_budget(frame):
                    committed = process_memory().get("private_bytes")
                    if committed is None or committed < commit_limit - reserve:
                        return True
                    result["memory_stop"] = {"frame": frame, "commit_bytes": committed,
                                             "limit_bytes": commit_limit, "reserve_bytes": reserve}
                    return False

                started = perf_counter()
                probe = None
                collection = app.prepare_combat_collection() if use_encounter else None
                try:
                    app.enter()
                    width, height = ct.c_int(), ct.c_int()
                    if canvas.pico.SDL_GetRendererOutputSize(canvas.pico.renderer, ct.byref(width), ct.byref(height)) != 0:
                        raise RuntimeError("실제 출력 해상도 조회 실패")
                    result["logical_resolution"] = list(app.window_size)
                    result["resolution"] = [width.value, height.value]
                    result["resolution_initial"] = list(result["resolution"])
                    result["load_seconds"] = perf_counter() - started
                    shader_cache = getattr(canvas.pico, "fdrive_program_cache", None)
                    if shader_cache is not None:
                        result["shader_cache"] = {"after_enter": dict(shader_cache.stats)}
                    result["process_after_load"] = process_memory()
                    sample_enemy_textures(None, "after_load")
                    sample_resources(None, "after_load")
                    result["settings"] = asdict(app.game_settings)
                    result.update(baked_shadow_texture_bytes=0, player_sheet_texture_bytes=0, player_auxiliary_sheet_texture_bytes=0)
                    result["config_snapshot"] = json.loads(json.dumps({"movement": app.config, "hud": app.hud.config.data}))
                    if use_encounter:
                        app.encounter_view.upload_crowd_frame = args.crowd_frame_upload
                        if args.crowd_frame_upload:
                            app.encounter_view.compute_crowd_frame = False
                            app.encounter_view.force_crowd_layers = False
                        if args.enemy_flow_field:
                            app.encounter.enable_pursuit_flow()
                        result["player_health_initial"] = asdict(app.controller.health)
                        result["config_snapshot"]["encounter"] = app.encounter.settings
                        result["enemy_atlas_sources"] = {
                            kind: str(sprite.resource.source) for kind, sprite in app.encounter_view.sprites.items()
                            if sprite.part_counts
                        }
                    if not app.demo and app.player_mesh is None:
                        raise RuntimeError("플레이어 메시가 연결되지 않았다.")

                    def step(program, index, measurement_start):
                        probe.active = False
                        if replay and index == 0 and program.hud.particle_system is not None:
                            program.hud.particle_system.seed = replay.seed
                        if index % 30 == 0:
                            sample_enemy_textures(index, "warmup" if index < args.warmup else "measurement")
                        if replay:
                            replay.step(program, index - args.warmup)
                        elif args.combat_cycle:
                            if index == 0:
                                program.reset()
                                program.set_energy_level(3)
                            step_combat_cycle(program, index - args.warmup, args.target_fps)
                        elif args.auto and (index == 0 or measurement_start or
                                (index > args.warmup and (index-args.warmup) % round(2*args.target_fps) == 0)):
                            prepare_auto_cycle(program, weapon=args.auto_weapon, overdrive=args.auto_overdrive, dash=args.auto_dash)
                        if args.auto and not args.combat_cycle and not replay:
                            aim_at_enemy(program)
                        # 초기화·조준은 events_ms에 포함하고 update 구간 계측에서는 제외한다.
                        probe.step(index >= args.warmup)

                    def status(values=None):
                        mode = "자동 측정" if args.auto else "직접 조작"
                        title = ["Ferrial Drive", mode]
                        if values is not None:
                            title.append(f"{values['fps']:.1f}/{args.target_fps:g} FPS")
                        resource_samples = result.get("resource_samples")
                        sample = (resource_samples[-1] if resource_samples else
                                  {"ram": process_memory(), "vram": gpu_memory.sample(), "dxgi": {}})
                        ram = sample["ram"].get("working_set_bytes")
                        title.append(f"RAM {ram / 2**20:.0f} MiB" if ram is not None else "RAM 미측정")
                        dedicated = sample["vram"].get("dedicated_bytes")
                        shared = sample["vram"].get("shared_bytes")
                        local = sample["dxgi"].get("local_bytes")
                        if dedicated is not None:
                            title.append(f"GPU 전용 {dedicated / 2**20:.0f} MiB")
                        if shared is not None:
                            title.append(f"GPU 공유 {shared / 2**20:.0f} MiB")
                        if dedicated is None and shared is None:
                            title.append(f"GPU 로컬 {local / 2**20:.0f} MiB" if local is not None else "GPU 메모리 미측정")
                        if values is not None:
                            title.extend((f"HUD {probe.latest_ms.get('hud.total', 0):.2f}ms",
                                          f"World {probe.latest_ms.get('world.total', 0):.2f}ms"))
                        if values is None or values["warming_up"]:
                            title.append("준비 중")
                        title.extend((f"CPU {result['host'].get('processor_name') or result['host']['processor']}",
                                      f"GPU {result['actual_gl']['renderer']}"))
                        canvas.pico.SDL_SetWindowTitle(canvas.pico.window, " | ".join(title).encode("utf-8"))

                    status()
                    checkpoints = set(args.replay_checkpoints or ())
                    checkpoint_states = {}

                    def capture_frame(number):
                        if number in checkpoints:
                            from hashlib import sha256
                            from PIL import Image
                            from ferrial_drive.diagnostics.part_motion_check import read_pixels
                            if canvas.pico.SDL_GetRendererOutputSize(canvas.pico.renderer, ct.byref(width), ct.byref(height)):
                                raise RuntimeError("프레임 캡처 크기 조회 실패")
                            pixels = read_pixels(canvas.pico, width.value, height.value)
                            Image.fromarray(pixels).save(args.output / f"frame-{number:04}.png")
                            def digest(storage):
                                data = memoryview(storage.records).cast("B")
                                return sha256(data[:len(storage.views) * ct.sizeof(storage.record_type)]).hexdigest()
                            checkpoint_states[number] = dict(enemies=digest(app.encounter.enemies.storage),
                                projectiles=digest(app.projectile_storage), player=app.controller.position_m,
                                health=app.controller.health.current, target=app.hud.selected_target_id,
                                damage=app.hud.state.hud.total_damage_dealt)

                    comparisons = []
                    ground_random = getattr(app.ground_effects, "random", None)
                    ground_random_state = ground_random.getstate() if ground_random is not None else None
                    variants = args.compare or [args.variant]
                    rounds = args.rounds if args.compare else 1
                    for repeat in range(rounds):
                        order = list(reversed(variants)) if repeat % 2 else variants
                        for variant in order:
                            sample_start = len(samples)
                            probe = RenderBreakdown(app, detailed=args.detail or bool(draw_api_probe), variant=variant, gpu_passes=args.gpu_passes,
                                                    ground_effects_detail=args.ground_effects_detail, memory_paths=args.memory_paths)
                            if draw_api_probe:
                                draw_api_probe.owner = probe
                            try:
                                if full_call_trace is None and (not replay or args.detail or draw_api_probe
                                                                or args.gpu_passes or variant != "baseline"):
                                    probe.install()
                                if draw_api_probe:
                                    draw_api_probe.install_scopes(probe)
                                frame_trace = (InteractiveFrameTrace(probe, canvas).install()
                                               if full_call_trace is None and (not args.auto or args.replay_slow_frames)
                                               else None)
                                if args.auto:
                                    app.paused = False
                                    if ground_random is not None:
                                        ground_random.setstate(ground_random_state)
                                result["benchmark"] = benchmark_program(app, canvas, target_fps=args.target_fps,
                                    frames=args.frames, warmup=args.warmup, paced=not args.unpaced, before_step=step,
                                    interactive=not args.auto, on_status=status, on_sample=sample_resources,
                                    measure_gpu_draw=not (args.gpu_passes or args.no_gpu_timer), frame_trace=frame_trace,
                                    measure_phase_memory=args.memory_paths,
                                    should_continue=within_commit_budget if commit_limit else None,
                                    record_cost_ns=((lambda probe=probe: probe.instrumentation_ns)
                                                    if probe.originals else None),
                                    memory_read_ns=((lambda memory=probe.memory: memory.read_ns)
                                                    if probe.originals and probe.memory else None),
                                    replay_deltas=replay.deltas if replay else None,
                                    capture_frame=capture_frame if checkpoints else None,
                                    full_call_trace=full_call_trace, draw_api_probe=draw_api_probe)
                                if draw_api_probe:
                                    result["draw_api_breakdown"] = draw_api_probe.report()
                                if full_call_trace is not None:
                                    save_started = perf_counter()
                                    meta = full_call_trace.write(args.output / "full-calls")
                                    result["full_call_trace"] = {"file": "full-calls/functions.md",
                                        "frames": meta["frames"], "functions": meta["functions"],
                                        "paths": meta["path_rows"], "threads": meta["threads"],
                                        "per_frame_ms": meta["per_frame_ms"],
                                        "write_ms": (perf_counter() - save_started) * 1000}
                                if replay:
                                    tape_hash = replay.save(args.output / "combat-input.json")
                                    result["report_replay"] = dict(source=replay.source, seed=replay.seed,
                                        hud_particle_seed=app.hud.particle_system.seed if app.hud.particle_system is not None else None,
                                        input_file="combat-input.json", input_sha256=tape_hash,
                                        states=sorted(replay.seen), actions=replay.actions,
                                        finished_frame=replay.finished_frame,
                                        gun_shots=[gun.shots_fired for gun in app.guns],
                                        back_weapon_missiles=app.swap_actions.next_trail_id if app.swap_actions else 0,
                                        checkpoint_states=checkpoint_states)
                                if "memory_stop" in result:
                                    result["benchmark"].update(completed=False, target_met=False, all_work_within_budget=False)
                                if app.sword_renderer:
                                    result["trail_backend_requested"] = app.sword_renderer.trail_backend
                                    result["trail_backend"] = app.sword_renderer.last_trail_backend
                                    result["trail_fallback"] = app.sword_renderer.compute_unavailable
                                if app.sword_effects:
                                    result["hitbox_type"] = app.sword_effects.hitbox_type
                                if app.sound_player:
                                    result["audio"] = {
                                        "backend": "miniaudio", "disabled_reason": app.sound_player.disabled_reason,
                                        "play_counts": dict(app.sound_player.play_counts),
                                        "dropped_layers": app.sound_player.dropped_layers,
                                        "start_max_ms": app.sound_player.start_max_ms,
                                    }
                            finally:
                                probe.active = False
                                result["draw_breakdown"] = probe.report()
                                probe.close()
                                probe = frame_trace = None
                            if args.compare:
                                row = {"round": repeat+1, "variant": variant, "benchmark": result["benchmark"],
                                       "resource_samples": samples[sample_start:],
                                       "hitbox_type":result.get("hitbox_type"),
                                       "draw_breakdown": result["draw_breakdown"],
                                       "trail_backend": ("disabled" if variant=="no_trail" else app.sword_renderer.last_trail_backend)
                                           if app.sword_renderer else None,
                                       "trail_fallback": app.sword_renderer.compute_unavailable if app.sword_renderer else None}
                                comparisons.append(row)
                                with (args.output / "progress.jsonl").open("a", encoding="utf-8") as stream:
                                    stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                                print(json.dumps({"round": repeat+1, "variant": variant,
                                    "work_ms": result["benchmark"]["work_ms"]}, ensure_ascii=False), flush=True)
                            if not result["benchmark"]["completed"]:
                                break
                        if not result["benchmark"]["completed"]:
                            break
                    if args.compare:
                        result["comparisons"] = comparisons
                    sample_resources(None, "after_benchmark")
                    if shader_cache is not None:
                        result["shader_cache"]["after_benchmark"] = dict(shader_cache.stats)
                    result["gpu_memory"] = gpu_memory.sample()
                    sample_enemy_textures(None, "after_benchmark")
                    if enemy_samples:
                        result["enemy_texture_samples"] = enemy_samples
                    result["player_mesh"] = app.player_mesh.report() if app.player_mesh else None
                    world_smaa = getattr(app, "world_smaa", None)
                    result["world_smaa"] = world_smaa.report() if world_smaa is not None else None
                    if use_encounter:
                        humanoid = app.encounter_view.humanoid_mesh
                        result["humanoid_mesh"] = humanoid.mesh.report() if humanoid else None
                        render_stats = app.encounter_view.primitives.stats
                        result["crowd_compute_last"] = {
                            key: render_stats[key] for key in (
                                "crowd_compute_dispatches", "crowd_compute_input_bytes", "crowd_layered_body_submits")
                            if key in render_stats
                        }
                        crowd = app.encounter_view.crowd_atlas
                        frame = crowd.compute_frame if crowd is not None else None
                        result["crowd_backend"] = getattr(frame, "backend", "python")
                        result["crowd_backend_reason"] = (
                            "--gpu-passes는 Python 내부 단계를 계측한다." if gpu_pass_fallback
                            else getattr(frame, "backend_reason", None))
                        result["crowd_array_path_last"] = render_stats.get("crowd_array_path", 0)
                    result["settings_final"] = asdict(app.game_settings)
                    if canvas.pico.SDL_GetRendererOutputSize(canvas.pico.renderer, ct.byref(width), ct.byref(height)) != 0:
                        raise RuntimeError("최종 출력 해상도 조회 실패")
                    result["resolution"] = [width.value, height.value]
                    result["resolution_changed"] = result["resolution"] != result["resolution_initial"]
                    result["status"] = "completed" if result["benchmark"]["completed"] else "interrupted"
                    if "memory_stop" in result:
                        result["status"] = "memory_limit"
                finally:
                    if probe:
                        probe.active = False
                        result["draw_breakdown"] = probe.report()
                        probe.close()
                    try:
                        try:
                            app.exit()
                        finally:
                            app = surface = None
                        if collection:
                            collection.finish()
                    finally:
                        if collection:
                            collection.restore()
                    if guard:
                        result["gpu_profile"] = guard.report()
                        if guard.violations:
                            result["status"] = "feature_violation"
                            if "benchmark" in result:
                                result["benchmark"]["target_met"] = False
    except BaseException as error:
        result["error"] = f"{type(error).__name__}: {error}"
        raise
    finally:
        gpu_memory.close()
        if dxgi_memory is not None:
            dxgi_memory.close()
        if save_directory is not None:
            save_directory.cleanup()
        with (args.output / "report.json").open("w", encoding="utf-8") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
    compact = {"status": result["status"], "report": str(args.output / "report.json"),
               **{key: result["benchmark"][key] for key in
                  ("observed_fps", "work_ms", "deadline_miss_percent", "target_met")}}
    print(json.dumps(compact, ensure_ascii=False), flush=True)
    if result["status"] == "memory_limit":
        stop = result["memory_stop"]
        print(f"커밋 메모리 상한에 가까워 측정을 중단했다. "
              f"{stop['commit_bytes'] / 2**20:.0f}/{stop['limit_bytes'] / 2**20:.0f} MiB · 보고서 저장 완료", flush=True)
    return 0 if result["status"] == "completed" else 2


def main():
    sys.path.insert(0, str(ROOT))
    from ferrial_drive.diagnostics.resource_limits import ResourceLimits, run_gated_child, wait_for_limits
    from ferrial_drive.diagnostics.render_breakdown import VARIANTS
    from ferrial_drive.json_io import read_json
    from ferrial_drive.rendering.canvas import default_game_render_driver
    from ferrial_drive.settings import UPSCALE_AA_MODES

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, default=ROOT / "samples/hardware_profile_benchmark/profile.json")
    parser.add_argument("--config", type=Path, default=ROOT / "samples/sword_movement/movement_config.json")
    parser.add_argument("--scenario", choices=("demo", "sword", "combat", "training"), default="sword")
    parser.add_argument("--checkpoint", choices=("training_01", "training_02", "training_03"),
                        help="training 장면에서 시작할 훈련 단계. 생략하면 처음부터다.")
    parser.add_argument("--enemy-count", type=int, help="플레이어 주위에 배치할 교전 부하 시험 적 수")
    parser.add_argument("--legacy-enemy-render", action="store_true", help="고정 군집 아틀라스 이전 경로로 교전한다.")
    parser.add_argument("--enemy-spacing-m", type=float, default=12, help="부하 시험 격자의 중심 간격(m)")
    parser.add_argument("--player-hp", type=int, help="부하 시험 중 조기 패배를 방지할 시작 HP")
    parser.add_argument("--encounter", type=Path, help="이동 또는 교전 장면의 적 종류·배치·전투 설정")
    parser.add_argument("--demo", action="store_true", help="combat에서도 플레이어를 공개 도형으로 시연")
    parser.add_argument("--mute", action="store_true", help="효과음 없이 계측한다.")
    parser.add_argument("--quality", choices=("low", "medium", "high"), help="생략하면 현재 저장 설정을 격리 복사")
    parser.add_argument("--pbr-direction-arrays", action="store_true", help="선적재 PBR 방향 페이지의 배열 후보를 시험한다.")
    parser.add_argument("--upscale-aa", choices=UPSCALE_AA_MODES, help="월드 안티앨리어싱 설정을 이번 계측에만 지정한다.")
    parser.add_argument("--auto", action="store_true", help="고정 입력 반복 공격. 생략하면 직접 조작")
    parser.add_argument("--report-replay", type=Path, help="직접 조작 보고서로 입력을 복원하거나 combat-input.json을 재생한다.")
    parser.add_argument("--auto-weapon", choices=("sword", "smg"), default="sword")
    parser.add_argument("--auto-overdrive", action="store_true", help="자동 반복마다 Overdrive 강제 발동")
    parser.add_argument("--auto-dash", action="store_true", help="자동 반복에 오른쪽 대시를 유지해 지면 효과 부하 재현")
    parser.add_argument("--frames", type=int, help="측정 프레임 수. 직접 조작은 생략하면 창을 닫을 때까지 실행")
    parser.add_argument("--detail", action="store_true", help="HUD·월드의 등록된 함수·구간 시간 계측")
    parser.add_argument("--memory-paths", action="store_true", help="직접 조작 교전에서 함수별 Working Set·Private Bytes 증감을 계측")
    parser.add_argument("--ground-effects-detail", action="store_true", help="지면 효과의 입자별·GL 호출별 상세 계측")
    parser.add_argument("--gpu-passes", action="store_true", help="전체 draw 대신 파츠·그림자 제출의 GPU 경과 시간을 기록")
    parser.add_argument("--no-gpu-timer", action="store_true", help="전체 draw GPU 질의를 끄고 기본 프레임 시간을 비교한다.")
    parser.add_argument("--variant", choices=VARIANTS, default="baseline", help="진단 프로세스에만 적용하는 표시 생략 대조")
    parser.add_argument("--compare", choices=VARIANTS, nargs="+", help="한 번 불러온 같은 장면에서 조건별 자동 대조")
    parser.add_argument("--rounds", type=int, default=2, help="조건 대조 반복 횟수. 회차마다 역순으로 실행")
    parser.add_argument("--full-call-frames", type=int, nargs="*", metavar="FRAME",
                        help="전수 호출 추적. 번호를 생략하면 모든 측정 프레임, 지정하면 해당 프레임을 기록한다.")
    parser.add_argument("--warmup", type=int, default=120)
    parser.add_argument("--target-fps", type=float)
    parser.add_argument("--cpu-percent", type=float)
    parser.add_argument("--logical-cpus", type=int)
    parser.add_argument("--memory-mib", type=int)
    parser.add_argument("--gpu-profile", choices=("none", "uhd630_gl45_conservative"))
    parser.add_argument("--render-driver", choices=("opengl", "native_gl"), default=default_game_render_driver(),
                        help="기본은 직접 OpenGL이다. 비교용 SDL 렌더러는 opengl로 선택한다.")
    parser.add_argument("--no-resource-limits", action="store_true")
    parser.add_argument("--crowd-frame-upload", action="store_true", help="native GL 군집 인스턴스 일괄 업로드 비교")
    parser.add_argument("--enemy-flow-field", action="store_true", help="원거리 추적에 공유 방향장 사용")
    parser.add_argument("--unpaced", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--mesh-catalog", type=Path, help="비교할 플레이어 메시 카탈로그")
    parser.add_argument("--mesh-texture-size", type=int, choices=(256, 512), help="다른 품질 설정을 고정해 텍스처 해상도를 비교한다.")
    parser.add_argument("--combat-cycle", action="store_true", help="고정 입력으로 방향 전환, 이동과 무기 스왑을 반복한다.")
    parser.add_argument("--replay-checkpoints", type=int, nargs="+", metavar="FRAME",
                        help="입력 재생의 지정 프레임을 PNG로 보존한다. 화질 대조 전용 실행이다.")
    parser.add_argument("--replay-slow-frames", action="store_true",
                        help="고정 입력 재생에서 예산을 넘긴 프레임의 함수 시간과 전투 이벤트를 기록한다.")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.report_replay:
        args.auto = True
        if args.scenario != "combat" or args.compare or args.combat_cycle:
            parser.error("--report-replay는 단일 combat 실행에 사용한다.")
        args.report_replay = args.report_replay.resolve()
        from ferrial_drive.diagnostics.report_replay import ReportReplay
        try:
            replay_frames = len(ReportReplay(args.report_replay).deltas)
        except (ValueError, KeyError) as error:
            parser.error(str(error))
        if args.frames is None:
            args.frames = replay_frames
        if not 1 <= args.frames <= replay_frames:
            parser.error("--frames는 보고서의 프레임 수 이하여야 한다.")
    if args.replay_checkpoints and (not args.report_replay or any(
            frame < 1 or frame > args.frames for frame in args.replay_checkpoints)):
        parser.error("--replay-checkpoints에는 재생 범위 안의 프레임 번호가 필요하다.")
    if args.replay_slow_frames and not args.report_replay:
        parser.error("--replay-slow-frames에는 --report-replay가 필요하다.")
    if args.full_call_frames is not None:
        trace_limit = args.frames if args.frames is not None else (600 if args.auto else None)
        if not args.full_call_frames and trace_limit is None:
            parser.error("전체 프레임 추적에는 --auto, --report-replay 또는 --frames가 필요하다.")
        if any(frame < 1 or (trace_limit is not None and frame > trace_limit) for frame in args.full_call_frames):
            parser.error("--full-call-frames는 측정 범위의 1부터 시작하는 프레임 번호가 필요하다.")
        if (args.detail or args.memory_paths or args.ground_effects_detail or args.gpu_passes
                or args.compare or args.replay_slow_frames or args.variant != "baseline"):
            parser.error("--full-call-frames는 다른 상세 계측·표시 대조와 별도로 실행한다.")
    args.detail |= args.ground_effects_detail or args.memory_paths or args.replay_slow_frames
    if args.memory_paths and (args.auto or args.scenario not in ("combat", "training")):
        parser.error("--memory-paths는 직접 조작 combat·training 장면에서 사용한다.")
    if args.scenario == "training" and (args.auto or args.config != parser.get_default("config") or args.encounter):
        parser.error("training 장면은 본편 설정의 직접 조작만 지원한다. --auto·--config·--encounter를 쓸 수 없다.")
    if args.checkpoint and args.scenario != "training":
        parser.error("--checkpoint에는 training 장면이 필요하다.")
    if args.combat_cycle and not args.auto:
        parser.error("--combat-cycle에는 --auto가 필요하다.")
    if args.gpu_passes and not args.auto:
        parser.error("--gpu-passes에는 프레임이 제한된 --auto가 필요하다.")
    from math import isfinite
    crowd_experiment = args.crowd_frame_upload
    if (args.enemy_flow_field or crowd_experiment) and args.scenario != "combat":
        parser.error("적 방향장과 군집 실험은 combat 장면에서 사용한다.")
    if crowd_experiment and (args.render_driver != "native_gl" or args.legacy_enemy_render):
        parser.error("군집 실험에는 native_gl과 군집 아틀라스가 필요하다.")
    if args.enemy_count is not None and (args.scenario != "combat" or args.enemy_count < 1):
        parser.error("--enemy-count에는 combat 장면과 양수 적 수가 필요하다.")
    if not isfinite(args.enemy_spacing_m) or args.enemy_spacing_m <= 0:
        parser.error("--enemy-spacing-m는 양수 유한 거리여야 한다.")
    if args.player_hp is not None and (args.scenario != "combat" or args.player_hp < 1):
        parser.error("--player-hp에는 combat 장면과 양수 HP가 필요하다.")
    if not args.auto and (args.auto_weapon != "sword" or args.auto_overdrive or args.auto_dash):
        parser.error("--auto-weapon과 --auto-overdrive에는 --auto가 필요하다.")
    if args.compare and (not args.auto or args.rounds < 1):
        parser.error("--compare는 --auto와 양수 --rounds가 필요하다.")
    applied = wait_for_limits() if args.worker else None
    if args.auto and args.frames is None:
        args.frames = 600
    profile = read_json(args.profile)
    args.target_fps = profile["target_fps"] if args.target_fps is None else args.target_fps
    args.gpu_profile = profile["gpu_profile"] if args.gpu_profile is None else args.gpu_profile
    if args.gpu_profile not in ("none", "uhd630_gl45_conservative"):
        parser.error("지원하지 않는 GPU 프로필")
    values = dict(profile["resource_limits"])
    for key in ("cpu_percent", "logical_cpus", "memory_mib"):
        if getattr(args, key) is not None:
            values[key] = getattr(args, key)
    limits = None if args.no_resource_limits else ResourceLimits(**values)
    profile.update(resource_limits=values, resource_limits_enabled=not args.no_resource_limits,
                   target_fps=args.target_fps, gpu_profile=args.gpu_profile)
    if args.worker:
        if args.pbr_direction_arrays:
            from ferrial_drive.rendering.atlas_texture_cache import AtlasTextureCache

            AtlasTextureCache.use_direction_arrays = True
        return run_worker(args, applied, profile)
    if (args.frames is not None and args.frames < 1) or args.warmup < 0 or not 0 < args.target_fps <= 10000:
        parser.error("프레임 수·목표 FPS 범위 오류")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    from ferrial_drive.diagnostics.benchmark_archive import default_benchmark_output, write_interactive_index
    args.output = (args.output or default_benchmark_output(ROOT, stamp, interactive=not args.auto)).resolve()
    # 기존 결과가 있으면 덮어쓰지 않는다.
    args.output.mkdir(parents=True, exist_ok=False)
    command = [sys.executable, str(Path(__file__).resolve()), *sys.argv[1:], "--worker", "--output", str(args.output)]
    if args.report_replay:
        command.extend(("--report-replay", str(args.report_replay)))
    code, final = run_gated_child(command, cwd=ROOT, limits=limits, timeout_seconds=(1800 if args.full_call_frames is not None else 300) if args.auto else None)
    (args.output / "limits_final.json").write_text(json.dumps(final, ensure_ascii=False, indent=2), encoding="utf-8")
    if not (args.output / "report.json").is_file():
        (args.output / "report.json").write_text(json.dumps({"status": "error", "child_exit_code": code,
            "error": "측정을 시작하기 전에 자식 실행이 실패했다. 콘솔 오류를 확인한다."}, ensure_ascii=False, indent=2), encoding="utf-8")
    from ferrial_drive.diagnostics.benchmark_report import write_report
    write_report(args.output / "report.json", destination=args.output / f"{stamp}.md")
    if not args.auto and args.output.is_relative_to(ROOT / "report"):
        write_interactive_index(ROOT)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
