"""이동·전투 훈련장의 입력·표현 연결. 실행 루프는 호출자가 소유한다."""

from ctypes import byref, memmove
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import asdict, replace
from functools import lru_cache
import json
from math import atan2, cos, degrees, dist, floor, hypot, isfinite, radians, sin
from pathlib import Path
from time import perf_counter

from ferrial_drive.audio.burst_tail import BurstTail
from ferrial_drive.audio.ricochet_gate import RicochetGate
from ferrial_drive.animation import PLAYER_MOTION_FPS
from ferrial_drive.assets.directional import SCREEN_DIRECTIONS
from ferrial_drive.combat.camera import LookAheadCamera
from ferrial_drive.combat.assault_camera import AssaultCameraRig
from ferrial_drive.combat.camera_impact import CameraImpact
from ferrial_drive.combat.cinematic_blur import CinematicBlur, CinematicBlurSettings
from ferrial_drive.combat.finisher_effects import FinisherEffects
from ferrial_drive.combat.finisher_impact import FinisherImpact
from ferrial_drive.combat.combat_clock import CombatClock
from ferrial_drive.combat.counter_feedback import CounterFeedback, CounterFeedbackSettings
from ferrial_drive.combat.alternate_loadout import TONFA_HIT_PHASE, TonfaCombo, step_progress
from ferrial_drive.combat.aim_follow import AimFollow, AimFollowSettings, interpolate_angles
from ferrial_drive.combat.locomotion import LocomotionController, LocomotionPlayback, LocomotionSettings, direction_name, unit_vector
from ferrial_drive.combat.movement_combat import MovementCombat
from ferrial_drive.combat.overdrive import OverdriveSettings
from ferrial_drive.combat.energy import EnergySettings
from ferrial_drive.combat.guard import GuardSettings, resolve_guard
from ferrial_drive.combat.guard_field import GuardField
from ferrial_drive.combat.config import CombatConfig
from ferrial_drive.combat.key_bindings import MOVE_TOKENS, KeyBindings
from ferrial_drive.combat.ranged_combat import RangedCombat, explosion_targets
from ferrial_drive.combat.entity_storage import EntityRegistry
from ferrial_drive.combat.projectile_storage import projectile_storage
from ferrial_drive.combat.gun_contact import GunContactEffects
from ferrial_drive.combat.gun_hit_reactions import GunHitReactions
from ferrial_drive.combat.player_hit_reactions import PlayerHitReactions
from ferrial_drive.combat.hit_shockwaves import HitShockwaves
from ferrial_drive.combat.weapon_animation import HELD_GUN_MOTIONS, WeaponAnimation, WeaponMotion
from ferrial_drive.combat.swap_actions import MISSILE_BLAST_HIT_COUNT, MISSILE_BLAST_SHAKE_PIXELS, SwapActions
from ferrial_drive.combat.missile_flight import MissileFlight
from ferrial_drive.combat.gun_loadout import GunSettings, ShotgunSettings
from ferrial_drive.combat.ultimate_visuals import UltimateVisuals
from ferrial_drive.combat.world_painter import draw_demo_mech, draw_training_targets, paint_sword_echoes
from ferrial_drive.combat.tonfa_strikes import resolve_tonfa_strikes, tonfa_hand_path
from ferrial_drive.combat.muzzle_tracks import MuzzleTracks
from ferrial_drive.combat.settings_session import SettingsSession
from ferrial_drive.combat import training_resources
from ferrial_drive.combat.training_ground import GroundProjection, TrainingGroundView
from ferrial_drive.combat.ground_effects import ground_effect_mode, trail_in_front
from ferrial_drive.combat.sword_effects import BladeTrajectory
from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.ultimate import UltimateCombat, UltimateLoadout
from ferrial_drive.rendering.combat_action_effects import CombatActionEffects
from ferrial_drive.rendering.pico_gun_effects import PicoGunEffects
from ferrial_drive.rendering.rim_light import standby_rim
from ferrial_drive.rendering.movement_vignette import MovementVignette
from ferrial_drive.rendering.speed_lines import SpeedLines
from ferrial_drive.diagnostics import TimingRecorder
from ferrial_drive.json_io import read_json
from ferrial_drive.rendering.motion_vectors import target_phase
from ferrial_drive.rendering.muzzle_flash import MuzzleFlashes
from ferrial_drive.settings import GameSettingsStore
from ferrial_drive.ui.components import Rect
from ferrial_drive.ui.crosshair import CrosshairState, SmoothedValue
from ferrial_drive.ui.damage import UltimateDamageGroups
from ferrial_drive.ui.energy import energy_color
from ferrial_drive.ui.pico_renderer import PicoRenderer
from ferrial_drive.ui.movement_hud import MovementHud


@lru_cache(maxsize=256)
def mesh_color(color):
    return tuple(int(color[index:index + 2], 16) / 255 for index in (1, 3, 5))


TARGET_FLASH_SECONDS = 0.18
# 카운터 구도가 따라가는 적의 최대 거리와 접촉 섬광을 놓는 최대 화면 거리
COUNTER_FOCUS_LIMIT_M = 20
COUNTER_CONTACT_PIXELS = 120


# 발검·납도 동작에서 칼 궤적 판정이 시작하는 진행률
SWAP_TRAIL_START_FRACTION = .18


# 4타 콤보의 마지막 동작 이름
FINISHING_STRIKE_CLIP = "combo_04"
# 검 필살기의 돌진 찌르기. 콤보 3타와 분리한 별칭이라 콤보를 다시 만들어도 필살기 자세는 유지된다.
ULTIMATE_THRUST_MOTION = "sword_combo_03"


class MovementApplication:
    key_bindings = KeyBindings()  # 입력과 조작 안내가 함께 읽는 키 배정표

    hud_type = MovementHud
    debug_controls = True
    mouse_captured = False

    def __init__(self, config_path, *, demo=False, capture=None, capture_frame=1, report=None, script=None, profile=None,
                 record_directory=None, record_step=2, settings_file=None, mute=False, theme_file=None,
                 preview_frame=None, preview_control=None, preview_hidden=False,
                 mesh_catalog=None, mesh_texture_size=None, balance_overrides=None, ultimate_save=None,
                 map_path=None, stream_frame=None, stream_control=None):
        self.config_path = Path(config_path).resolve()
        self.config = read_json(self.config_path)
        # 적 프로필·역할 수치는 교전 JSON을 읽는 쪽(EncounterApplication)이 적용한다.
        from .balance_csv import split_encounter_overrides
        balance_overrides, self.encounter_balance_overrides = split_encounter_overrides(balance_overrides)
        for path, value in balance_overrides.items():
            node = self.config
            for key in path[:-1]:
                node = node.setdefault(key, {}) if key in ("enemy_break", "guard") else node[key]
            node[path[-1]] = value
            if path[-1] == "damage_per_hit" and (*path[:-1], "damage_total") not in balance_overrides:
                node.pop("damage_total", None)
        self.overdrive_settings = OverdriveSettings(**self.config.get("overdrive", {}))
        self.energy_settings = EnergySettings(**self.config.get("energy", {}))
        self.guard_settings = GuardSettings(**self.config["guard"]) if "guard" in self.config else None
        self.guard_field = (GuardField(self.config.get("guard_field"),
                                       break_threshold=self.guard_settings.break_threshold)
                            if self.guard_settings else None)
        self.guard_field_renderer = None
        self.guard_enabled = True
        self.guard_broken_seconds = 0.0
        ultimate_rows = self.config.get("ultimates", ())
        self.ultimate = (UltimateCombat((UltimateLoadout.from_config(row) for row in ultimate_rows), save_path=ultimate_save)
                         if ultimate_rows else None)
        self.action_effects = CombatActionEffects()
        self.missile_effect_renderer = None
        self.ultimate_effects = None
        self.break_assault = None
        self.break_assault_settings = None
        self.assault_rig = None
        self.cinematic_blur = CinematicBlur(CinematicBlurSettings.from_config(
            self.config.get("cinematic_motion_blur")))
        self.finisher_impact = FinisherImpact()
        self.finisher_effects = FinisherEffects(self.config.get("weapons", {}).get("contact_effects"))
        self.finisher_slash_renderer = self.finisher_debris_renderer = None
        self.finisher_impact_renderer = None
        # 적 ID → 마지막 명중 원인. 처치 연출이 무기·방향을 고르는 데 쓴다.
        self.kill_causes = {}
        self.swap_actions = SwapActions(self.config["swap_actions"]) if "swap_actions" in self.config else None
        self.sword_swap_trajectory = None
        self.akimbo_muzzle_tracks = None
        self.akimbo_aim_offset = None
        self.loadout_fade_seconds = 0.0
        self.loadout_fade_swapped = False
        self.standby_trail_tint_ratio = self.config.get("sword_effects", {}).get("standby_tint_ratio", .65)
        if not isfinite(self.standby_trail_tint_ratio) or not 0 <= self.standby_trail_tint_ratio <= 1:
            raise ValueError("Standby Trail의 붉은색 혼합 비율은 0~1이어야 한다.")
        self.sword_damage_by_energy_level = tuple(self.config.get("combat", {}).get("damage_by_energy_level", (60, 80, 100)))
        if (len(self.sword_damage_by_energy_level) != 3
                or any(type(amount) is not int or amount <= 0 for amount in self.sword_damage_by_energy_level)):
            raise ValueError("검 피해량은 에너지 1~3단계별 양수 정수여야 한다.")
        movement = LocomotionSettings(**self.config["movement"])
        self.config["movement"] = asdict(movement)
        self.style = self.config["presentation"]
        self.weapons_enabled = self.config.get("weapons", {}).get("enabled", False)
        weapon_settings = self.config.get("weapons", {})
        self.gun_settings = GunSettings.from_config(weapon_settings)
        effects = weapon_settings.get("effects", {})
        fire_recoil = {"amplitude_pixels": 2, "duration_seconds": .09, **effects.get("fire_recoil", {})}
        fire_recoil.setdefault("overdrive_amplitude_pixels", fire_recoil["amplitude_pixels"] * 3)
        self.gun_recoil = CameraImpact(**fire_recoil)
        self.burst_tails = (BurstTail(), BurstTail())
        self.ricochet_gate = RicochetGate()
        self.gun_contact = GunContactEffects(weapon_settings.get("contact_effects"))
        self.gun_hit_reactions = GunHitReactions(self.config.get("gun_hit_reactions"))
        self.player_hit_reactions = PlayerHitReactions(self.config.get("player_hit_reactions"))
        self.crosshair_spread = SmoothedValue(
            self.config.get("crosshair", {}).get("spread_transition_seconds", 0.12))
        self.muzzle_flashes = MuzzleFlashes(effects.get("muzzle_flash"))
        self.drawn_player_pose = None  # (동작 이름, 이번 프레임에 그린 본 행렬)
        self.last_sword_orb_strike = None
        self.combo_punch = None  # (확대량, 경과 초)
        self.elapsed_real_seconds = 0.0
        self.last_combo_feedback = (None, -1.0)
        self.hit_shockwaves = HitShockwaves(self.config.get("hit_shockwaves"))
        self.shockwave_renderer = None
        gun_settings = CombatConfig(**self.config.get("weapons", {}).get("gun", {}))
        self.weapon_animation = WeaponAnimation(swap_speed=self.config.get("weapons", {}).get("swap_speed", 1),
                                               aim_speed=self.config.get("weapons", {}).get("aim_speed", 1))
        self.weapon_durations = {}
        self.muzzle_tracks = None
        self.single_shot_requested = False
        self.settings_store = GameSettingsStore(settings_file)
        self.settings_session = SettingsSession(self.settings_store, self.config.get("audio", {}),
                                                world_assets=self.world_asset_settings)
        self.settings_session.add_reloader(self._effects_volume_reloader)
        self.settings_session.add_reloader(self._player_mesh_reloader)
        self.settings_session.add_reloader(self._effects_reloader)
        self.theme_file = theme_file
        self.preview_frame_path = Path(preview_frame) if preview_frame else None
        self.preview_control_path = Path(preview_control) if preview_control else None
        self.preview_hidden = preview_hidden
        # 발표 페이지 실시간 화면·입력(live_stream.py). 지정하지 않으면 만들지 않는다.
        self.stream_paths = (stream_frame, stream_control) if stream_frame or stream_control else None
        self.live_stream = None
        self.preview_control_signature = None
        self.next_preview_frame = 0
        self.window_size = (self.config["window"]["width"], self.config["window"]["height"])
        self.entities = EntityRegistry()
        self.projectile_storage = projectile_storage(self.entities)
        self.controller = LocomotionController(movement, registry=self.entities)
        self.stage = None
        if map_path is not None:
            from ferrial_drive.level.combat_stage import CombatStage

            self.stage = CombatStage(map_path, player_radius_m=movement.radius_m, textured=not demo)
            self.controller.constraint = self.stage.constrain
            self.controller.spawn_m = self.stage.player_start
            self.controller.reset()
        split = self.config.get("upper_lower", {})
        self.aim_follow = (AimFollow(AimFollowSettings(**split["follow"]), yaw_degrees=45)
                           if split.get("enabled", False) else None)
        self.pose_catalog = self.pose_tracks = self.pose_sampler = None
        self.pose_events = []
        self.finishing_motion = FINISHING_STRIKE_CLIP
        self.sword_smear_settings = None
        self.smear_frames = ((None, ()), ())  # ((프레임, 이번 쓸기), 직전 쓸기)
        self.player_pipeline = "demo" if demo else "mesh"
        self.player_mesh = self.mesh_data = None
        self.world_smaa = None
        self.mesh_catalog_path = None
        if mesh_catalog is not None:
            candidate = Path(mesh_catalog)
            if not candidate.is_absolute() and not candidate.is_file():
                # Runner는 실행 대상 파일이 있는 폴더를 작업 경로로 쓴다.
                candidate = Path(__file__).resolve().parents[2] / candidate
            self.mesh_catalog_path = candidate.resolve()
        self.mesh_texture_size = mesh_texture_size
        self.player_mesh_groups = {}
        self.part_step_directions = False
        self.part_angle_remainder_seconds, self.part_angles, self.previous_part_angles = 0, None, None
        self.projection = GroundProjection(self.style["pixels_per_meter"], self.style["projection_y_scale"])
        self.missile_flight = (MissileFlight(self.swap_actions, self.projection, self.action_effects)
                               if self.swap_actions else None)
        self.ultimate_visuals = UltimateVisuals(
            (level["color"] for level in self.config.get("sword_effects", {}).get("levels", ())),
            self.projection, self.action_effects, self.hit_shockwaves, self.config)
        self.guns = [RangedCombat(gun_settings, seed=index, range_m=weapon_settings.get("range_m", 75),
                                 projection=self.projection, penetration_count=weapon_settings.get("penetration_count", 1),
                                 projectiles=self.projectile_storage, owner_eid=self.controller.eid)
                     for index in range(2)]
        self.shotgun = self.config.get("shotgun")
        self.shotgun_reload_seconds = 0.0
        self.shotgun_step = None
        self.shotgun_reload_hand = "r"
        self.tonfa = TonfaCombo(**self.config["tonfa"]) if "tonfa" in self.config else None
        self.shotgun_settings = ShotgunSettings.from_config(self.shotgun) if self.shotgun else None
        if self.shotgun:
            self.shotgun_patterns, self.shotgun_damage = self.shotgun_settings.patterns, self.shotgun_settings.damage
            self.guns[1] = RangedCombat(self.shotgun_settings.combat_config(gun_settings), seed=1, projection=self.projection,
                                       range_m=weapon_settings.get("range_m", 75),
                                       projectiles=self.projectile_storage, owner_eid=self.controller.eid,
                                       recovery_interval_seconds=self.shotgun["reload_interval_seconds"])
        self.camera = LookAheadCamera(*self.window_size, max_offset_units=100,
                                      response_seconds=0.15,
                                      zoom_transition_seconds=self.config.get("camera_zoom", {}).get("transition_seconds", 0.2))
        self.camera.reset(self.projection.project(self.controller.position_m), self.state_zoom("idle"))
        self.camera_impact = CameraImpact(**self.config.get("camera_impact", {}))
        self.combat_clock = CombatClock()
        self.counter_feedback = CounterFeedback(CounterFeedbackSettings.from_config(self.config.get("counter_feedback")))
        self.dash_camera_kick = CameraImpact(**{"enabled": self.camera_impact.enabled, "amplitude_pixels": 0,
                                              **self.config.get("camera_dash_kick", {})})
        self.movement_vignette = MovementVignette(self.config.get("movement_vignette"))
        self.speed_lines = SpeedLines(self.config.get("speed_lines"))
        self.movement_blur_direction = (0.0, 0.0)
        self.timings = TimingRecorder(enabled=profile is not None)
        self.profile_path = Path(profile) if profile else None
        self.demo, self.running, self.paused, self.grid = demo, True, False, True
        self.show_shadow = True
        self.interpolation_enabled = self.config.get("interpolation", {}).get("enabled", False)
        self.keys = set()
        self.attack_held = False
        self.mouse = (self.window_size[0] * 0.7, self.window_size[1] * 0.65)
        self.capture_path = Path(capture) if capture else None
        self.capture_frame = capture_frame
        self.report_path = Path(report) if report else None
        self.script = tuple(json.loads(Path(script).read_text(encoding="utf-8-sig"))) if script else ()
        self._script_source = self.script
        self._script_frames = {}
        for entry in self.script:
            self._script_frames.setdefault(entry["frame"], []).append(entry)
        self.frame = 0
        self.trace = []
        self.frame_times = []
        self.renderer = self.ground = self.playback = None
        self.clip_resources = {}
        self._clip_bounds_cache = None
        self.combat = self.hud = None
        self.last_lock_sound_target_id = None
        self.attack_resources = {}
        self.pending_capture = None
        self.ground_effects = self.ground_effect_renderer = None
        self.sword_effects = self.sword_renderer = None
        self.gun_renderer = None
        self.overdrive_screen = None
        self.energy_level = self.config.get("sword_effects", {}).get("energy_level", 1)
        self.rim_elapsed_seconds = 0
        self.sword_targets = []
        self.target_hits, self.target_flash = {}, {}
        self.effect_mode = None
        self.loading = None
        self.loading_trace = []
        self.sound_player = self.sound_cues = None
        self.mute = mute
        self.record_directory = Path(record_directory) if record_directory else None
        if type(record_step) is not int or record_step < 1:
            raise ValueError("기록 간격은 양수 프레임 수여야 한다.")
        self.record_step = record_step

    def relative_path(self, value):
        return (self.config_path.parent / value).resolve()

    def path(self, name):
        return (self.config_path.parent / self.style[name]).resolve()

    def create_loading_screen(self, pico, settings):
        from ferrial_drive.ui.loading import LoadingScreen
        logo = self.relative_path(settings["logo"])
        return LoadingScreen(pico, self.window_size, self.path("font"), settings,
                             logo if logo.is_file() else None)

    def enter(self):
        from ferrial_drive.ui.loading import LoadingCancelled
        from ferrial_drive.rendering.canvas import apply_output_resolution
        import pico2d.pico2d as pico
        self.pico = pico
        if getattr(pico, "fdrive_native_gl", None) is not None:
            from ferrial_drive.rendering.smaa import WorldSmaa

            self.world_smaa = WorldSmaa(pico, self.timings)
        apply_output_resolution(self.game_settings.screen_resolution, self.window_size)
        self.apply_effect_preferences(self.game_settings.effects)
        self.load_started_seconds = perf_counter()
        settings = self.config.get("loading")
        if settings:
            self.loading = self.create_loading_screen(pico, settings)
        try:
            self.loading_progress(0, "준비 중")
            self._enter_resources()
            self.loading_progress(1, "준비 완료")
        except LoadingCancelled:
            self.running = False
        finally:
            if self.loading is not None:
                self.loading.close()
                self.loading = None

    def loading_progress(self, progress, label):
        if self.loading is None:
            return
        capture = (lambda: self.capture(self.report_path.parent / "loading" / f"{int(progress * 100):03d}.png")) if self.report_path and progress in (0, 1) else None
        self.loading.show(progress, label, before_present=capture)
        self.loading_trace.append({"progress": progress, "stage": label,
                                   "elapsed_seconds": perf_counter() - self.load_started_seconds})

    def _enter_ui_resources(self):
        font = self.path("font")
        if not font.is_file():
            raise FileNotFoundError(f"훈련장 글꼴이 없다: {font}")
        hud = self.config.get("hud")
        self.loading_progress(0.03, "화면 준비")
        if hud:
            self.hud = self.hud_type(self.relative_path(hud["config"]), self.relative_path(hud["preset"]),
                                   camera_motion_blur=hud.get("camera_motion_blur"), settings_store=self.settings_store,
                                   theme_file=self.theme_file, overdrive_settings=self.overdrive_settings,
                                   energy_settings=self.energy_settings, targeting=self.config.get("targeting"),
                                   player=self.controller)
            levels = self.config.get("sword_effects", {}).get("levels")
            if levels:
                self.hud.config.data["v2"]["style"]["energy_level_colors"] = [level["color"] for level in levels]
            if self.shotgun and len(self.hud.preset["loadouts"]) > 1:
                loadout = self.hud.preset["loadouts"][1]
                loadout["melee"]["name"] = "톤파"
                loadout["ranged"]["name"] = "아킴보 샷건"
                loadout["ranged"]["rounds"] = self.shotgun["magazine_rounds"]
                self.hud.reset_training()
            if not self.demo and hud.get("icon_manifest"):
                self.hud.load_icon_manifest(self.relative_path(hud["icon_manifest"]))
            self.hud.enter()
            self.last_lock_sound_target_id = self.hud.selected_target_id
            self.hud.graphics_settings.prepare_apply = self.prepare_settings
            self.renderer = self.hud.renderer
            if self.swap_actions:
                slot_images = self.hud.view.style.get("shared_swap_slot", {}).get("images", {})
                with self.timings.scope("loading.back_weapon_hud.prepare"):
                    for kind in ("back_weapon", "counter", "empty"):
                        if kind in slot_images:
                            self.renderer.preload_image(self.hud.view.config.path.parent / slot_images[kind])
        else:
            self.renderer = PicoRenderer({"body": font, "small": font}, {"body": 20, "small": 15})

    def _enter_resources(self):
        import pico2d.pico2d as pico
        self.pico = pico
        if not self.demo:
            from ferrial_drive.combat.player_mesh_data import PlayerMeshData
            self.mesh_data = PlayerMeshData(self.relative_path(self.config["upper_lower"]["mesh_gameplay"]))
        if self.renderer is None:
            self._enter_ui_resources()
        if self.swap_actions:
            self.missile_effect_renderer = training_resources.missile_effects(
                self.renderer, self.swap_actions.settings, self.relative_path)
        if self.ultimate:
            from ferrial_drive.rendering.pico_ultimate_effects import PicoUltimateEffects
            with self.timings.scope("loading.ultimate_effects.prepare"):
                self.ultimate_effects = PicoUltimateEffects(self.renderer)
        if self.hit_shockwaves.enabled:
            from ferrial_drive.rendering.pico_hit_shockwaves import PicoHitShockwaves
            self.shockwave_renderer = PicoHitShockwaves(self.renderer)
        if self.guard_field and self.guard_field.settings.enabled:
            from ferrial_drive.rendering.pico_guard_field import PicoGuardField
            with self.timings.scope("loading.guard_field.prepare"):
                self.guard_field_renderer = PicoGuardField(self.renderer)
        if self.weapons_enabled:
            self.loading_progress(0.10, "총탄·총구 화염 준비")
            with self.timings.scope('loading.projectile_contacts.prepare'):
                self.guns[0].warm_collision()
            with self.timings.scope('loading.gun_effects.prepare'):
                self.gun_renderer = PicoGunEffects(self.renderer, self.config.get("weapons", {}).get("effects", {}))
        if self.demo:
            clips, attack_clips = training_resources.demo_clips(self.config.get("weapons", {}), self.weapons_enabled)
            self.combat = MovementCombat(self.controller, attack_clips,
                                          speed=self.config.get("combat", {}).get("playback_speed", 1.25),
                                          acceleration=self.config.get("combat", {}).get("acceleration", "smoothstep"),
                                          link_wait_seconds=self.config.get("combat", {}).get("link_wait_seconds"))
        else:
            clips = self.mesh_data.movement.clips
            self.pose_sampler = self.load_pose_sampler()
            if self.pose_sampler is not None:
                overrides = self.pose_sampler.combat_overrides
                self.finishing_motion = overrides.get("finishing_motion", FINISHING_STRIKE_CLIP)
                sword = {key: value for key, value in overrides.items() if key != "finishing_motion"}
                if sword and "sword_effects" in self.config:
                    # 판정 구간·찌르기 표현은 동작의 속성이다. 카탈로그 값이 전투 설정보다 우선한다.
                    self.config["sword_effects"] = {**self.config["sword_effects"], **sword}
                # 타격 길이는 실제로 그리는 메시 동작의 길이를 따른다. 동작을 다시 만들어도 판정·재생이 잘리지 않는다.
                motions = {name.split("/")[0] for name in self.mesh_data.attacks.clips}
                self.mesh_data.attacks = self.mesh_data.attacks.retimed(
                    {name: self.pose_sampler.motion(name).duration_seconds
                     for name in motions if self.pose_sampler.has_motion(name)})
            self.clip_resources = self.mesh_data.movement.lookup()
            self.attack_resources = self.mesh_data.attacks.lookup()
            settings = self.config["combat"]
            self.combat = MovementCombat(self.controller, self.mesh_data.attacks.clips,
                speed=settings["playback_speed"], acceleration=settings.get("acceleration", "smoothstep"),
                link_wait_seconds=settings.get("link_wait_seconds"))
        if not self.demo:
            self.loading_progress(0.87, "효과 준비")
            self.renderer.prepare_effect_shapes()
            self.ground_effects, self.ground_effect_renderer = training_resources.ground_effects(
                pico, self.config.get("ground_effects"), self.mesh_data, self.relative_path)
            self.apply_effect_preferences(self.game_settings.effects)
        sword_settings = self.config.get("sword_effects")
        if sword_settings and sword_settings.get("enabled", True):
            self.sword_effects, self.sword_renderer, self.sword_targets = training_resources.sword_effects(
                sword_settings, demo=self.demo, mesh_data=self.mesh_data, relative_path=self.relative_path,
                style=self.style, projection=self.projection, easing=self.config["combat"].get("easing", "accelerate"),
                renderer=self.renderer, timings=self.timings, progress=self.loading_progress)
            self.target_hits = {target.target_id: 0 for target in self.sword_targets}
            smear = sword_settings.get("smear")
            if smear and smear.get("enabled", True):
                from ferrial_drive.combat.sword_smear import SmearSettings

                self.sword_smear_settings = SmearSettings.load({k: v for k, v in smear.items() if k != "enabled"})
        self.bind_hud_world()
        self.playback = LocomotionPlayback(clips, transition_seconds=self.style["transition_seconds"])
        self.weapon_durations = {name.rsplit("/", 1)[0]: clip.duration_ms / 1000 for name, clip in clips.items()}
        if self.weapons_enabled and not self.demo:
            source = self.mesh_data.path("muzzle.json")
            self.muzzle_tracks = MuzzleTracks.load(source)
        if self.mesh_data is not None:
            from ferrial_drive.combat.upper_lower import PoseAttachments, PoseBladeTrajectory

            self.pose_catalog = self.mesh_data.poses
            if self.pose_sampler is not None:
                from ferrial_drive.combat.player_pose import LivePoseAttachments

                display = self.mesh_data.projection
                self.pose_tracks = LivePoseAttachments(
                    self.pose_catalog, self.pose_sampler, self.mesh_held_bones, smooth=True,
                    display_pixels_per_cm=(display["size"][0] / display["surface_camera"]["width_cm"]
                                           * display["pixel_scale"]))
            else:
                self.pose_tracks = PoseAttachments(self.pose_catalog, smooth=True)
            self.pose_tracks.easing = self.config.get("combat", {}).get("easing", "linear")
            if self.sword_effects:
                self.sword_effects.trajectory = PoseBladeTrajectory(self.pose_tracks, self.sword_effects.trajectory)
        self.loading_progress(0.93, "훈련장 준비")
        if self.stage:
            self.stage.open(self.renderer, self.projection, self.controller)
            if self.hud:
                self.stage.bind_minimap(self.hud)
            self.ground = self.stage
        else:
            self.ground = TrainingGroundView(self.renderer, self.projection, self.style,
                                            None if self.demo else self.path("ground"),
                                            sample_colors=self.ground_effects is not None or bool(self.sword_effects))
        if self.mesh_data is not None:
            self.weapon_durations.update({name: row["duration_seconds"] for name, row in self.mesh_data.combat_motions.items()})
            self.sword_swap_trajectory = BladeTrajectory.load(self.mesh_data.path("sword_swap.json"))
            self.akimbo_muzzle_tracks = MuzzleTracks.load(self.mesh_data.path("akimbo_muzzle.json"))
            self.akimbo_aim_offset = sum((self.akimbo_muzzle_tracks.aim_plane_offset(f"shotgun_fire_{side}", 0)
                                          for side in ("l", "r")), Vec2()) * self.style["sprite_scale"] * 2
            self.loading_progress(0.95, "플레이어 메시 준비")
            self.player_mesh = self.load_player_mesh(self.game_settings)
        audio = self.config.get("audio", {})
        if audio.get("enabled", False) and not self.mute:
            self.loading_progress(0.98, "효과음 준비")
            self.sound_player, self.sound_cues = training_resources.movement_audio(
                audio, demo=self.demo, relative_path=self.relative_path,
                volume=self.effects_volume(self.game_settings),
                phase_windows=self.config.get("sword_effects", {}).get("active_phase_windows", [[0, 1]] * 4),
                easing=self.config.get("combat", {}).get("easing", "accelerate"))
        self.update = self.timings.wrap(self.update, name="movement.update")
        self.draw = self.timings.wrap(self.draw, name="movement.draw")

    def required_part_motions(self):
        return {name.split("/")[0] for name in (*self.clip_resources, *self.attack_resources)}

    @property
    def game_settings(self):
        return self.settings_session.current

    @game_settings.setter
    def game_settings(self, settings):
        self.settings_session.current = settings

    @property
    def frame_rate_limit(self):
        return self.game_settings.fps_limit

    @property
    def vsync_enabled(self):
        return self.game_settings.vsync

    def world_asset_settings(self, settings):
        return replace(settings, upscale_aa="off") if self.world_smaa is not None else settings

    def load_pose_sampler(self):
        """본 앵커가 있으면 판정·이펙트·렌더가 공유할 실시간 포즈 샘플러를 만든다."""
        anchors = self.mesh_data.path("bone_anchors.json")
        if self.demo or not anchors.exists():
            return None
        from ferrial_drive.combat.player_pose import PlayerPoseSampler

        config = self.config["upper_lower"]
        source = self.mesh_catalog_path or self.relative_path(config["runtime_mesh"])
        sampler = PlayerPoseSampler(source, anchors)
        for hand, row in config.get("shotgun_muzzles", {}).items():
            sampler.add_anchor(f"muzzle_shotgun_{hand}", row)
        if config.get("pose_dynamics"):
            sampler.configure(read_json(self.relative_path(config["pose_dynamics"])))
        return sampler

    def observe_pose(self, delta_seconds, previous_position_m):
        """화면에 그릴 동작과 이동 속도로 크로스페이드·스프링 보정을 한 프레임 진행한다."""
        events, self.pose_events = self.pose_events, []
        if self.pose_sampler is None or delta_seconds <= 0:
            return
        name = self.mesh_motion_pose(self.current_weapon_motion())[0]
        velocity = tuple((b - a) / delta_seconds for a, b in zip(previous_position_m, self.controller.position_m))
        self.pose_sampler.observe(name, delta_seconds, velocity[:2], self.part_render_angles()[1], events)

    def mesh_held_bones(self, name):
        """상체 yaw를 따라 돌릴 손에 쥔 무기 본. 렌더·판정이 같은 규칙을 쓴다."""
        if self.second_loadout:
            return ("weapon_sword", "weapon_gun")
        if name in HELD_GUN_MOTIONS:
            return ("weapon_gun",)
        return ("weapon_sword",) if name.startswith("combo_") else ()

    def load_player_mesh(self, settings):
        if not getattr(self.pico, "fdrive_native_gl", None):
            raise RuntimeError("플레이어 메시에는 직접 OpenGL이 필요하다.")
        from ferrial_drive.rendering.pico_runtime_mesh import PicoRuntimeMesh

        settings = self.world_asset_settings(settings)
        config = self.config["upper_lower"]
        source = self.mesh_catalog_path or self.relative_path(config["runtime_mesh"])
        renderer = PicoRuntimeMesh(self.pico, source, self.mesh_data.path("lighting.json"),
                                   self.mesh_data.projection, settings.texture_quality, self.timings,
                                   texture_size=self.mesh_texture_size, upscale_aa=settings.upscale_aa,
                                   bicubic_upscale=self.world_smaa is not None,
                                   render_scale=config.get("mesh_render_scale", 1.0))
        required = self.required_part_motions() | self.mesh_data.combat_motions.keys()
        missing = sorted(name for name in required if not renderer.has_body_motion(name))
        if missing:
            renderer.close()
            raise ValueError("플레이어 메시 동작 누락 " + ", ".join(missing))
        return renderer

    def effects_volume(self, settings):
        return self.settings_session.effects_volume(settings)

    def prepare_settings(self, settings):
        """설정 메뉴의 저장 트랜잭션. 교체 대상은 settings_session의 교체기가 소유한다."""
        return self.settings_session.prepare(settings)

    @contextmanager
    def _effects_volume_reloader(self, settings, quality_changed):
        def commit():
            if (self.sound_player is not None
                    and self.effects_volume(settings) != self.effects_volume(self.game_settings)):
                self.sound_player.set_volume(self.effects_volume(settings))
        yield commit

    @property
    def effect_preferences(self):
        return self.game_settings.effects

    def apply_effect_preferences(self, effects):
        """상태를 가진 효과에 사용자 연출 설정을 넣는다. 그리기 쪽은 매 프레임 설정을 읽는다."""
        density = effects.particle_percent / 100
        self.camera_impact.scale = self.dash_camera_kick.scale = effects.screen_shake_percent / 100
        self.combat_clock.hold_enabled = effects.hit_stop
        if not effects.hit_stop:
            self.combat_clock.reset()
        self.hit_shockwaves.set_preferences(density, effects.impact_effects)
        self.finisher_effects.debris.density = self.finisher_effects.contact.density = density
        self.finisher_effects.slashes_visible = effects.impact_effects
        self.gun_contact.density = self.action_effects.density = self.gun_hit_reactions.density = density
        self.player_hit_reactions.density = density
        if self.ground_effects is not None:
            self.ground_effects.density = density

    @contextmanager
    def _effects_reloader(self, settings, quality_changed):
        yield lambda: self.apply_effect_preferences(settings.effects)

    def state_zoom(self, state):
        if not self.effect_preferences.camera_zoom:
            return 1
        return self.config.get("camera_zoom", {}).get("scale_by_state", {}).get(state, 1)

    @contextmanager
    def _player_mesh_reloader(self, settings, quality_changed):
        """품질이 바뀌면 후보 메시를 먼저 만들고, 저장 성공 때만 현재 메시와 바꾼다."""
        candidate = self.load_player_mesh(settings) if self.player_mesh is not None and quality_changed else None
        old = None

        def commit():
            nonlocal candidate, old
            if candidate is not None:
                old, self.player_mesh, candidate = self.player_mesh, candidate, None

        try:
            yield commit
        finally:
            if candidate is not None:
                candidate.close()
            if old is not None:
                old.close()

    def draw_settings_progress(self):
        self.draw()
        self.pico.SDL_RenderPresent(self.pico.renderer)

    def reset(self):
        self.guard_enabled = True
        self.guard_broken_seconds = 0.0
        if self.guard_field:
            self.guard_field.reset()
        self.break_assault = None
        self.last_sword_orb_strike = None
        self.combo_punch = None
        self.last_combo_feedback = (None, -1.0)
        self.camera.punch_zoom = 1.0
        if self.ultimate:
            self.ultimate.reset_cast()
        self.action_effects.reset()
        self.finisher_impact.reset()
        self.finisher_effects.reset()
        self.cinematic_blur.reset()
        self.assault_rig = None
        if self.ultimate_effects:
            self.ultimate_effects.reset()
        self.ultimate_impact_frame = None
        self.loadout_fade_seconds = 0.0
        self.loadout_fade_swapped = False
        if self.swap_actions:
            self.swap_actions.reset()
        self.hit_shockwaves.reset()
        self.kill_causes.clear()
        self.weapon_animation.reset()
        self.gun_contact.reset()
        self.gun_hit_reactions.reset()
        self.player_hit_reactions.reset()
        self.muzzle_flashes.reset()
        self.gun_recoil.reset()
        for gun, tail in zip(self.guns, self.burst_tails):
            gun.reset()
            tail.reset()
        self.shotgun_reload_seconds = 0.0
        self.shotgun_step = None
        if self.tonfa:
            self.tonfa.reset()
        self.single_shot_requested = False
        if self.sound_cues:
            self.sound_cues.reset()
        self.rim_elapsed_seconds = 0
        if self.stage:
            self.stage.reset()
        self.controller.reset()
        if self.aim_follow:
            self.aim_follow.reset(45)
        self.part_angle_remainder_seconds, self.part_angles, self.previous_part_angles = 0, None, None
        self.playback.reset()
        if self.combat:
            self.combat.combo.reset()
        self.camera.reset(self.projection.project(self.controller.position_m), self.state_zoom("idle"))
        self.camera_impact.reset()
        self.combat_clock.reset()
        self.counter_feedback.reset()
        if self.pose_sampler is not None:
            self.pose_sampler.reset()
        self.pose_events = []
        self.dash_camera_kick.reset()
        self.movement_vignette.reset()
        self.speed_lines.reset()
        self.keys.clear()
        self.release_attack()
        if self.ground_effects:
            self.ground_effects.reset()

        if self.sword_effects:
            self.sword_effects.reset()
        if self.player_mesh:
            self.player_mesh.clear_echo_cache()
        self.target_hits = dict.fromkeys(self.target_hits, 0)
        self.target_flash.clear()
        if self.hud:
            self.hud.reset_training()
            self.last_lock_sound_target_id = self.hud.selected_target_id
            self.bind_hud_world()
            self.set_energy_level(self.config.get("sword_effects", {}).get("energy_level", 1))

    def set_energy_level(self, level):
        if type(level) is not int or not 1 <= level <= 3:
            raise ValueError("에너지 레벨은 1~3 정수여야 한다.")
        self.energy_level = level
        if self.hud:
            from ferrial_drive.ui.energy import EnergyCharge
            self.hud.set_energy_charge(EnergyCharge(level - 1))

    def movement(self):
        horizontal = int("d" in self.keys) - int("a" in self.keys)
        vertical = int("s" in self.keys) - int("w" in self.keys)
        return unit_vector((horizontal, vertical))

    def locked_target_position(self):
        if self.hud and self.hud.targets_enabled:
            target = self.hud.enemies.get(self.hud.selected_target_id)
            if target and target["health"].current > 0:
                return Vec2(*self.hud.target_position(self.hud.selected_target_id))
        return None

    def ranged_aim_position(self):
        locked = self.locked_target_position()
        return locked if locked is not None else Vec2(*self.camera.screen_to_world(self.mouse, include_feedback=False))

    def aim(self):
        ranged = self.weapons_enabled and self.weapon_animation.kind == "ranged"
        target = self.ranged_aim_position() if ranged else Vec2(*self.camera.screen_to_world(self.mouse, include_feedback=False))
        root = Vec2(*self.projection.project(self.controller.position_m))
        if ranged:
            if self.demo:
                root += Vec2(0, -48)
            elif self.second_loadout and self.akimbo_aim_offset is not None:
                root += self.akimbo_aim_offset
            elif self.muzzle_tracks is not None:
                selection = self.current_weapon_motion(special=False)
                if self.pose_tracks and selection.name in self.pose_catalog.motions:
                    offset = self.pose_tracks.aim_plane_offset(selection.name, selection.elapsed_seconds)
                else:
                    offset = self.muzzle_tracks.aim_plane_offset(selection.name, selection.elapsed_seconds, loop=selection.loop)
                root += offset * self.style["sprite_scale"]
        delta = target - root
        return self.projection.unproject((delta.x, delta.y))

    def crosshair_state(self):
        """현재 무기의 탄퍼짐·조준 거리·남은 탄약을 크로스헤어 표현에 넘긴다."""
        ranged = (self.weapon_animation.kind == "ranged" if self.weapons_enabled
                  else self.hud.state.hud.active_weapon_kind == "ranged")
        if not ranged or not self.weapons_enabled:
            self.crosshair_spread.reset()
            return CrosshairState("smg" if ranged else "melee")
        gun = self.gun
        aiming = self.hud.aiming
        if self.shotgun and gun is self.guns[1]:
            kind = "shotgun"
            spread = self.shotgun_settings.fire_plan(self.energy_level, aiming=aiming,
                                                     overdrive=self.hud.state.overdrive).pattern.spread_degrees
        else:
            kind = "smg"
            spread = gun.settings.aim_spread_degrees if aiming else gun.settings.hip_spread_degrees
        # 위치는 마우스에 그대로 두고, 조준·교체로 단번에 바뀌는 탄퍼짐만 보간한다.
        spread = self.crosshair_spread.set_target(spread)
        target = self.ranged_aim_position()
        x, y = self.camera.world_to_screen((target.x, target.y))
        root_x, root_y = self.camera.world_to_screen(self.projection.project(self.controller.position_m))
        return CrosshairState(kind, spread, hypot(x - root_x, y - root_y),
                              (gun.ammo + gun.recovery_fraction) / gun.settings.magazine_rounds)

    def find_sword_target(self, target_id):
        return next((target for target in self.sword_targets if target.target_id == target_id), None)

    def sync_camera_feedback(self):
        hit_x, hit_y = self.camera_impact.offset_pixels
        recoil_x, recoil_y = self.gun_recoil.offset_pixels
        dash_x, dash_y = self.dash_camera_kick.offset_pixels
        assault_x, assault_y = (self.assault_rig.offset_pixels(self.break_assault.elapsed_seconds)
                              if self.break_assault and self.assault_rig else (0, 0))
        shake = self.effect_preferences.screen_shake_percent / 100
        # 타격·대시 충격은 각 객체의 scale에 이미 비율이 들어 있다.
        self.camera.feedback_offset_pixels = (hit_x + dash_x + (recoil_x + assault_x) * shake,
                                              hit_y + dash_y + (recoil_y + assault_y) * shake)

    def trigger_camera_hit(self, strike_id, target_id, *, shake_scale=1.0):
        """표적 가까이의 실제 검끝 이동 방향을 화면 충격으로 전달한다."""
        target = self.find_sword_target(target_id)
        if target is None:
            return
        if self.hud and self.hud.enemies[target_id]["health"].current <= 0:
            return
        sections = [section for section in getattr(self.sword_effects, "sections", ())
                    if section.strike_id == strike_id]
        direction = self.projection.project(self.controller.facing)
        if sections:
            section = min(sections, key=lambda item: ((item.tip_a + item.tip_b) * 0.5 - target.center).length)
            movement = section.tip_b - section.tip_a
            if movement.length > 1e-6:
                direction = (movement.x, movement.y)
        overdrive = bool(self.hud and self.hud.state.overdrive)
        base = self.camera_impact.overdrive_amplitude_pixels if overdrive else self.camera_impact.amplitude_pixels
        self.camera_impact.trigger(strike_id, direction, overdrive=overdrive, amplitude_pixels=base * shake_scale)
        self.sync_camera_feedback()
        return target, direction

    def speed_line_direction(self, movement):
        """속도선의 화면 진행 방향. 부스트 중이면 고정된 부스트 방향, 아니면 현재 이동 입력을 쓴다."""
        world = self.controller.boost_direction if self.controller.boost_remaining_seconds > 0 else movement
        return self.projection.project(world) if any(world) else (0.0, 0.0)

    def start_boost_feedback(self):
        """부스트 추진이 시작되는 프레임에 진행 반대로 카메라를 밀고 짧게 확대한다. 설정이 없으면 하지 않는다."""
        settings = self.config.get("boost_feedback")
        if not settings:
            return
        kick, zoom, seconds = (settings.get(key, 0) for key in ("kick_pixels", "punch_zoom", "punch_seconds"))
        if not all(isfinite(value) and value >= 0 for value in (kick, zoom, seconds)):
            raise ValueError("부스트 연출 값은 0 이상의 유한값이다.")
        dx, dy = self.projection.project(self.controller.boost_direction)
        if kick and self.dash_camera_kick.enabled:
            self.dash_camera_kick.trigger(("boost", self.frame), (-dx, -dy), amplitude_pixels=kick)
        # 타격 펀치가 진행 중이면 더 큰 쪽을 유지한다.
        if zoom and seconds and (self.combo_punch is None or self.combo_punch[0] < zoom):
            self.combo_punch = (zoom, 0.0, seconds)

    def start_combo_feedback(self, strike_id):
        """타수가 뒤로 갈수록 타격 정지·카메라 펀치를 키운다. 같은 유효 구간의 다중 명중은 한 번만 반응한다."""
        settings = self.config.get("combo_feedback")
        steps = self.combat.attack_steps if self.combat else ()
        step = next((item for item in steps if item.strike_id == strike_id), None)
        if not settings or step is None or not step.clip_name.startswith("combo_0"):
            return 1.0
        index = int(step.clip_name[6:8]) - 1
        last_strike, last_seconds = self.last_combo_feedback
        now = self.elapsed_real_seconds
        if last_strike == strike_id and now - last_seconds < settings["repeat_after_seconds"]:
            return settings["shake_scale"][index]
        self.last_combo_feedback = (strike_id, now)
        self.combat_clock.hold(settings["hit_stop_seconds"][index])
        if self.effect_preferences.camera_zoom:
            self.combo_punch = (settings["punch_zoom"][index], 0.0, settings["punch_seconds"])
        return settings["shake_scale"][index]

    def start_kill_punch(self):
        """검으로 적을 쓰러뜨리면 지금 펀치보다 크고 긴 펀치로 바꾼다."""
        settings = self.config.get("combo_feedback")
        if not settings or not self.effect_preferences.camera_zoom:
            return
        amount = settings["kill_punch_zoom"]
        if self.combo_punch is not None:
            current, elapsed, duration = self.combo_punch
            amount = max(amount, current * (1 - elapsed / duration) ** 2)
        self.combo_punch = (amount, 0.0, settings["kill_punch_seconds"])

    def update_combo_punch(self, real_seconds):
        """카메라 펀치를 실제 시간으로 줄인다. 타격 정지 중에도 진행한다."""
        self.elapsed_real_seconds += real_seconds
        if self.combo_punch is not None:
            amount, elapsed, duration = self.combo_punch
            elapsed += real_seconds
            if elapsed >= duration:
                self.combo_punch = None
            else:
                self.combo_punch = amount, elapsed, duration
        extra = 0. if self.combo_punch is None else self.combo_punch[0] * (1 - self.combo_punch[1] / self.combo_punch[2]) ** 2
        self.camera.punch_zoom = 1 + extra
        # 펀치로 늘어난 확대량만큼 화면 가장자리를 어둡게 하고 방사형으로 번지게 한다.
        settings = self.config.get("combo_feedback", {})
        self.movement_vignette.kick = min(1., extra * settings.get("vignette_per_zoom", 0))
        self.punch_blur_amount = extra * settings.get("blur_zoom_per_zoom", 0)

    def on_sword_hit(self, strike_id, target_id):
        """검 명중 사건을 표현·교전에 전달한다. 피해 적용은 기존 흐름에서 수행한다."""
        shake = self.start_combo_feedback(strike_id)
        camera_hit = self.trigger_camera_hit(strike_id, target_id, shake_scale=shake)
        if camera_hit is None:
            return
        target, direction = camera_hit
        contacts = getattr(self.sword_effects, "hit_contacts", {})
        origin, movement = contacts.get((strike_id, target_id), (target.center, Vec2()))
        if movement.length > 1e-6:
            direction = (movement.x, movement.y)
        self.note_kill_cause(target_id, "sword", direction, self.slash_axis(strike_id, target_id),
                             finishing=self.is_finishing_strike(strike_id))
        color = self.shockwave_color()
        carriers = ()
        if strike_id != self.last_sword_orb_strike:
            self.last_sword_orb_strike = strike_id
            carriers = self.hit_shockwaves.emit_energy_particles(
                (origin.x, origin.y), color, sword=True, collect=bool(self.hud and not self.hud.state.overdrive))
        self.hit_shockwaves.emit((origin.x, origin.y), source="sword", direction=direction,
                                 energy_level=self.hud.state.energy_level if self.hud else self.energy_level,
                                 overdrive=bool(self.hud and self.hud.state.overdrive),
                                 color=color, key=("enemy", target_id),
                                 heavy=self.is_finishing_strike(strike_id),
                                 cut_axis=self.slash_axis(strike_id, target_id))

        return carriers

    def note_kill_cause(self, target_id, source, direction, cut_axis=None, *, finishing=False):
        """source는 sword·gun·finisher다. 방향과 베인 선은 화면 방향이다."""
        self.kill_causes[target_id] = (source, tuple(direction), None if cut_axis is None else tuple(cut_axis),
                                       finishing)

    def is_finishing_strike(self, strike_id):
        """콤보 마지막 타의 명중만 강한 충격파를 낸다."""
        steps = self.combat.attack_steps if self.combat else ()
        return any(step.strike_id == strike_id and step.clip_name.startswith(self.finishing_motion) for step in steps)

    def slash_axis(self, strike_id, target_id):
        """화면에 그리는 베임선의 방향. 없으면 충격파는 검의 이동 방향을 쓴다."""
        contact = getattr(self.sword_effects, "contact_effects", None)
        for mark in reversed(contact.slashes if contact else ()):
            if mark.strike_id == strike_id and mark.target_id == target_id:
                axis = mark.points[-1] - mark.points[0]
                return axis.x, axis.y
        return None

    def on_gun_hit(self, target_id, impact):
        """실제 총탄 명중을 교전에 전달한다. 정지 표적에는 추가 이동 반응이 없다."""
        if not self.hud or self.hud.enemies[target_id]["health"].current > 0:
            color = self.shockwave_color()
            overdrive_active = bool(self.hud and self.hud.state.overdrive)
            carriers = self.hit_shockwaves.emit_energy_particles((impact.position.x, impact.position.y), color,
                                                                 sword=False, collect=bool(self.hud) and not overdrive_active)
            self.hit_shockwaves.emit((impact.position.x, impact.position.y), source="gun",
                                    energy_level=self.hud.state.energy_level if self.hud else self.energy_level,
                                    overdrive=overdrive_active or impact.explosion_damage > 0,
                                    direction=(impact.direction.x, impact.direction.y), color=color, key=("enemy", target_id))

            return carriers

    def shockwave_color(self):
        if self.hud and self.hud.view is not None:
            return self.current_energy_color()
        levels = self.config.get("sword_effects", {}).get("levels", ())
        return levels[self.energy_level - 1]["color"] if levels else "#9DDFEA"

    def apply_player_damage(self, amount, direction=None, attack_kind="melee"):
        """실제 HP가 줄어든 피격만 몸통 위치의 충격파와 장갑 파편으로 연결한다."""
        if self.casting_ultimate and self.ultimate.slot.invulnerable:
            return
        if self.break_assault:
            # 피니셔 연출 중에는 무적이다.
            return
        before = self.hud.state.hud.player_health.current
        if self.guard_settings and before > 0:
            amount = self.guard_player_damage(amount, direction)
        self.hud.perform("damage_player", damage_amount=amount)
        if self.hud.state.hud.player_health.current < before:
            contact = self.emit_player_shockwave(direction)
            incoming = Vec2(*(direction or (1, 0))).normalized(Vec2(1, 0))
            foot = Vec2(*self.projection.project(self.controller.position_m))
            self.player_hit_reactions.impact(attack_kind, contact, incoming, foot, y_scale=self.projection.y_scale)
            return contact

    def guard_free(self):
        """Overdrive 대기·발동 중에는 가드의 에너지 비용만 면제한다."""
        controller = self.hud.overdrive_controller
        return controller.ready or controller.active

    def guard_player_damage(self, amount, direction=None):
        """자동 가드를 적용한 HP 피해를 돌려주고 경감한 만큼 에너지를 쓴다."""
        energy = self.hud.energy_amount
        result = resolve_guard(self.guard_settings, amount, level=energy.level, energy=energy.amount,
                               enabled=self.guard_enabled and self.guard_broken_seconds <= 0,
                               free=self.guard_free())
        # 고갈 상태에서는 깨질 방벽이 없으므로 파손을 표시하지 않는다.
        if result.broken and self.guard_active():
            self.guard_broken_seconds = self.guard_settings.restore_seconds
            self.guard_field.shatter(direction, amount)
            self.play_guard_sound("guard_break")
        elif result.reduced > 0:
            self.guard_field.absorb(direction, amount)
            self.play_guard_sound("guard_heavy" if amount >= self.guard_field.settings.heavy_sound_damage
                                  else "guard_light")
        if result.energy_cost > 0:
            self.hud.set_energy_amount(energy.consume(result.energy_cost))
        self.sync_guard_status()
        return result.damage

    def play_guard_sound(self, name):
        if self.sound_player:
            self.sound_player.play(name)

    def advance_guard(self, delta_seconds):
        """돌파 뒤 재가동 대기를 흘린다. 토글·에너지 때문에 돌아오지 않으면 재가동음을 내지 않는다."""
        if self.guard_broken_seconds <= 0:
            return
        self.guard_broken_seconds = max(0.0, self.guard_broken_seconds - delta_seconds)
        if self.guard_broken_seconds <= 0 and self.guard_active():
            self.play_guard_sound("guard_restore")

    def toggle_guard(self):
        if self.guard_settings:
            # 토글로는 돌파 뒤의 재가동 대기를 건너뛸 수 없다.
            self.guard_enabled = not self.guard_enabled
            self.sync_guard_status()

    def guard_active(self):
        """토글이 켜져 있고, 재가동 대기가 아니며, 비용이 면제되거나 낼 에너지가 있는 상태."""
        return self.guard_enabled and self.guard_broken_seconds <= 0 and (
            self.guard_free() or self.hud.energy_amount.amount >= self.guard_settings.energy_cost_per_damage)

    def sync_guard_status(self):
        """토글만 저장한다. 고갈 표시는 에너지가 돌아오면 자동으로 풀린다."""
        if not self.hud:
            return
        if not self.guard_settings:
            status = ""
        elif not self.guard_enabled:
            status = "off"
        elif self.guard_broken_seconds > 0:
            status = "broken"
        elif self.guard_active():
            status = "on"
        else:
            status = "depleted"
        if self.hud.state.guard_status != status:
            self.hud.state = replace(self.hud.state, guard_status=status)

    def emit_player_shockwave(self, direction=None):
        _, top, _, height = self.player_world_bounds()
        x, _ = self.projection.project(self.controller.position_m)
        # 무기를 포함한 전체 이미지 폭이 충격파 중심을 몸통 옆으로 밀지 않게 한다.
        incoming = Vec2(*(direction or (1, 0))).normalized(Vec2(1, 0))
        contact = Vec2(x, top + height * self.hit_shockwaves.player_height_ratio)
        if direction is not None:
            contact -= incoming * (self.controller.settings.radius_m * self.projection.pixels_per_meter)
        self.hit_shockwaves.emit((contact.x, contact.y), direction=(incoming.x, incoming.y),
                                source="player", key="player")
        return contact

    def release_attack(self, *, discard_requested=True):
        self.attack_held = False
        if discard_requested:
            self.single_shot_requested = False
        if self.combat:
            self.combat.stop_auto_swing()

    @property
    def casting_ultimate(self):
        return bool(self.ultimate and self.ultimate.cast)

    @property
    def ultimate_colors(self):
        return self.ultimate_visuals.colors

    @property
    def ultimate_effect_color(self):
        return self.ultimate_visuals.effect_color

    @property
    def ultimate_accent_color(self):
        return self.ultimate_visuals.accent_color

    @property
    def ultimate_impact_frame(self):
        return self.ultimate_visuals.impact_frame

    @ultimate_impact_frame.setter
    def ultimate_impact_frame(self, frame):
        self.ultimate_visuals.impact_frame = frame

    def mark_target_hit(self, target_id):
        """명중 수를 세고 훈련 표적을 0.18초 밝힌다. 피해 적용은 호출자가 한다."""
        self.target_hits[target_id] += 1
        self.target_flash[target_id] = TARGET_FLASH_SECONDS

    def start_ultimate(self):
        if (self.paused or self.hud.blocking or self.hud.state.ultimate_cooldown_seconds > 0
                or self.break_assault or self.encounter_finished()
                or self.weapon_animation.switching or self.loadout_fade_seconds > 0):
            return False
        index = self.hud.state.hud.active_loadout_index
        origin = Vec2(*self.controller.position_m)
        direction = Vec2(*self.aim()).normalized(Vec2(*self.controller.facing))
        locked = self.locked_target_position()
        if locked is not None:
            position = self.hud.target_position_m(self.hud.selected_target_id)
            if position is None:
                position = self.projection.unproject((locked.x, locked.y))
            direction = (Vec2(*position) - origin).normalized(direction)
        targets = ((position, radius) for _, position, radius in self.ultimate_targets())
        if not self.ultimate.start(index, self.hud.energy_amount, origin, direction, targets=targets,
                                   overdrive=self.hud.state.overdrive):
            return False
        sword_cast = bool(self.ultimate.cast.attack.travel_m)
        red = self.hud.config.data["v2"]["style"]["overdrive_red"] if self.hud.state.overdrive else None
        self.ultimate_visuals.begin(self.ultimate.level(index), sword_cast=sword_cast, overdrive_red=red)
        if sword_cast:
            self.camera_impact.reset()
            self.gun_recoil.reset()
            self.dash_camera_kick.reset()
        self.release_attack()
        if self.combat:
            self.combat.combo.reset()
            self.combat.attack_steps = []
        if self.tonfa:
            self.tonfa.reset()
        self.controller.cancel_motion()
        self.sync_ultimate_hud()
        if self.sound_player:
            self.sound_player.play("ultimate")
        return True

    def sync_ultimate_hud(self):
        if not self.hud or not self.ultimate:
            return
        index = self.hud.state.hud.active_loadout_index
        self.hud.ultimate_cast_active = self.casting_ultimate
        self.hud.state = replace(self.hud.state, ultimate_level=self.ultimate.level(index),
                                 ultimate_available=self.ultimate.can_cast(index, self.hud.energy_amount))

    def move_ultimate(self, seconds):
        cast = self.ultimate.cast
        previous = cast.elapsed_seconds
        hits = cast.update(seconds)
        if (self.sound_player and cast.attack.travel_m
                and previous < cast.timing.action_start_seconds <= cast.elapsed_seconds):
            self.sound_player.play("sword_ultimate_dash")
        self.controller.facing = (cast.direction.x, cast.direction.y)
        position = cast.position
        self.controller.move_action((position.x, position.y), seconds)
        return hits

    def apply_ultimate_hits(self, hits):
        cast = self.ultimate.cast
        if hits and cast.target_ids is None:
            targets = [(target, position) for target, position, radius in self.ultimate_targets()
                       if cast.touches_target(position, radius)]
            cast.capture_hit_targets([(target.target_id, position) for target, position in targets])
            positions = {key: self.hud.target_position(key) for key in cast.target_ids}
            damage_per_enemy = sum(cast.attack.damage_at(i) for i in range(cast.attack.hit_count))
            self.sync_damage_display()
            cast.damage_groups = (None if self.game_settings.damage_number_single else
                                  UltimateDamageGroups(positions, damage_per_enemy=damage_per_enemy))
            if cast.attack.travel_m:
                self.ultimate_impact_frame = self.frame_ultimate_impact(target for target, _ in targets)
            else:
                start, end = self.ultimate_visuals.rail_beam(cast, self.akimbo_muzzle_tracks,
                                                             self.weapon_durations.get("ultimate_rail", 8 / PLAYER_MOTION_FPS),
                                                             self.style["sprite_scale"])
                self.action_effects.emit("rail_ultimate", start, end)
        due_hits = cast.take_target_hits()
        effects = self.ultimate_effects if due_hits and cast.attack.travel_m else None
        audible_hits = set() if due_hits and cast.attack.travel_m and self.sound_cues else None
        shake = False
        if effects:
            cut_angle, (dx, dy) = self.ultimate_visuals.cut_angle(cast)
            repeated_intensity = min(1., (5 / cast.attack.hit_count) ** .5)
        damage_hits = []
        damage_by_index = {}
        effect_hits = []
        for index, target_id, hit_index in due_hits:
            entry = self.hud.enemies.get(target_id)
            if entry is None or (entry["health"].current == 0 and not entry.get("defeat_deferred")):
                continue
            if hit_index not in damage_by_index:
                damage_by_index[hit_index] = cast.attack.damage_at(hit_index)
            damage = damage_by_index[hit_index]
            self.mark_target_hit(target_id)
            damage_hits.append((target_id, damage))
            if audible_hits is not None:
                audible_hits.add(target_id)
            if effects:
                intensity = 1.0 if hit_index == 0 else repeated_intensity
                position = Vec2(*self.hud.target_position(target_id))
                angle = cut_angle + .37 * (index % 3 - 1) + .29 * hit_index
                effect_hits.append((target_id, position, angle, intensity, hit_index == 0))
                shake = True
        if effect_hits:
            # 효과는 프레임 단위로 모아 생성 수를 제한한다. 피해·소리는 모든 타격에 적용한다.
            contact = self.sword_effects.contact_effects if self.sword_effects else None
            lifetime = self.ultimate_visuals.emit_frame(
                effects, effect_hits, cast.elapsed_seconds, accent=self.emit_ultimate_hit_accents,
                contact=contact, level=self.ultimate.level(self.hud.state.hud.active_loadout_index),
                priority_id=self.hud.selected_target_id)
            cast.hit_effect_end_seconds = max(cast.hit_effect_end_seconds, cast.elapsed_seconds + lifetime)
        if damage_hits:
            cast.killed |= self.hud.damage_targets(damage_hits, overkill=True, groups=cast.damage_groups,
                                                       absorb_energy=False)
        if cast.damage_groups is not None and not cast.target_hit_schedule:
            cast.damage_groups.finish()
            cast.damage_groups = None
        if audible_hits:
            index = self.hud.state.hud.active_loadout_index
            level = min(self.ultimate.level(index), 3)
            metal_hit = any(target.target_id in audible_hits and target.material == "metal"
                            for target in self.sword_targets)
            self.sound_cues.play_sword_impact(level, metal_hit=metal_hit)
            if not cast.target_hit_schedule and self.sound_player:
                self.sound_player.play("ultimate_finisher")
        if shake:
            sign = -1 if cast.shake_count % 2 else 1
            cast.shake_count += 1
            self.camera_impact.trigger(("ultimate", self.frame), (-dy * sign, dx * sign),
                                       amplitude_pixels=self.ultimate_visuals.impact_shake_pixels)
        if cast.finished:
            duration = self.ultimate.slot.cooldown_seconds
            self.resolve_ultimate_defeats(cast.target_ids or ())
            result = self.ultimate.settle(self.hud.energy_amount)
            self.ultimate_impact_frame = None
            self.hud.set_energy_amount(result.energy)
            self.hud.state = replace(self.hud.state, ultimate_cooldown_seconds=duration,
                                     ultimate_cooldown_duration_seconds=duration)
            self.sync_ultimate_hud()

    def emit_ultimate_hit_accents(self, position, angle, target_id, *, energy=True, sparks=True):
        contact = self.sword_effects.contact_effects if self.sword_effects else None
        level = self.ultimate.level(self.hud.state.hud.active_loadout_index)
        return self.ultimate_visuals.emit_accents(position, angle, target_id, contact, level,
                                                  energy=energy, sparks=sparks)

    def resolve_ultimate_defeats(self, target_ids):
        self.hud.resolve_ultimate_defeats(target_ids)

    def frame_ultimate_impact(self, targets):
        bounds = [self.player_world_bounds()]
        for target in targets:
            radius = target.radius_pixels
            fallback = (target.center.x - radius, target.center.y - radius, radius * 2, radius * 2)
            bounds.append(self.hud.target_bounds(target.target_id, fallback))
        return self.ultimate_visuals.frame_impact(bounds, self.window_size)

    def ultimate_targets(self):
        for target in self.sword_targets:
            entry = self.hud.enemies.get(target.target_id)
            if entry is None or entry["health"].current <= 0:
                continue
            position = target.position_m
            if position is None:
                position = self.projection.unproject((target.center.x, target.center.y))
            yield target, Vec2(*position), target.radius_pixels / self.projection.pixels_per_meter

    def draw_ultimate_effects(self, yaw, sprite_scale):
        renderer = self.ultimate_effects
        if renderer is None:
            return
        cast = self.ultimate.cast if self.casting_ultimate else None
        anchor = self.player_mesh.anchor("weapon_sword") if self.player_mesh is not None else None
        self.ultimate_visuals.draw(renderer, self.camera, cast,
                                   player_root=Vec2(*self.projection.project(self.controller.position_m)),
                                   sword_anchor=anchor, sprite_scale=sprite_scale, yaw=yaw)

    def sync_damage_display(self):
        if self.hud:
            self.hud.damage_numbers.set_single(self.game_settings.damage_number_single)

    def apply_action_hit(self, target_id, amount, *, overkill=False, popup_group=None):
        target = self.hud.enemies.get(target_id)
        if target is None or (target["health"].current <= 0 and not overkill):
            return False
        self.mark_target_hit(target_id)
        if popup_group is None:
            self.hud.damage_target(target_id, amount, overkill=overkill)
        else:
            self.hud.damage_target(target_id, amount, overkill=overkill, popup_group=popup_group)
        return target["health"].current <= 0

    def can_step_for_attack(self):
        return self.controller.state == "idle" and not self.controller.boost_preparing

    def advance_attack(self, direction, distance_m, seconds):
        destination = Vec2(*self.controller.position_m) + direction * distance_m
        self.controller.move_action((destination.x, destination.y), seconds)
        return Vec2(*self.controller.position_m)

    def advance_shotgun_step(self, seconds):
        if self.shotgun_step is None:
            return
        if not (self.second_loadout and self.weapon_animation.kind == "ranged"
                and not self.weapon_animation.switching and self.can_step_for_attack()):
            self.shotgun_step = None
            return
        direction, duration, elapsed = self.shotgun_step
        following = min(duration, elapsed + seconds)
        distance = self.shotgun.get("step_distance_m", 1.0)
        distance *= step_progress(following / duration) - step_progress(elapsed / duration)
        self.advance_attack(direction, distance, seconds)
        self.shotgun_step = (direction, duration, following) if following < duration else None

    def update_tonfa(self, seconds, overdrive):
        def advance(direction, distance):
            return self.advance_attack(direction, distance, seconds)

        return self.tonfa.update(seconds, Vec2(*self.aim()), held=self.attack_held, overdrive=overdrive,
                                 moved=bool(any(self.movement())),
                                 advance=advance if self.can_step_for_attack() else None)

    def apply_tonfa_strikes(self, strikes):
        followups = []
        for result in resolve_tonfa_strikes(self.tonfa, strikes, self.controller.position_m,
                                            self.sword_targets, self.projection.project):
            self.action_effects.emit_tonfa(result.center, result.edge, self.current_energy_color())
            for target_id in result.hit_target_ids:
                self.apply_action_hit(target_id, self.tonfa.damage)
            if result.followup is not None:
                followups.append(result.followup)
        return followups

    def counter_draw_speed(self, action, kind):
        """카운터할 수 있는 총→검 전환이면 칼 판정 시작 시각에 맞춘 발검 배율을 반환한다."""
        if (action != "swap" or kind != "melee" or self.second_loadout or not self.swap_actions
                or self.swap_actions.cooldown > 0):
            return None
        first_blade_seconds = self.swap_actions.settings.get("counter_draw_first_blade_seconds")
        if not first_blade_seconds:
            return None
        return self.weapon_durations.get("sword_draw", .5) * SWAP_TRAIL_START_FRACTION / first_blade_seconds

    def update_swap_trail(self, seconds, overdrive):
        if not self.swap_actions:
            return
        had_success = self.swap_actions.success_seconds > 0
        self.swap_actions.update(seconds, cooldown_rate=self.overdrive_settings.cooldown_speed if overdrive else 1,
                                 animation_rate=self.overdrive_settings.animation_speed if overdrive else 1)
        if had_success and self.swap_actions.success_seconds == 0:
            self.hud.state = replace(self.hud.state, counter=False)
        if not self.sword_effects or not self.weapon_animation.switching:
            return
        animation = self.weapon_animation
        name = animation.queue[0]
        if name not in ("sword_draw", "sword_sheath"):
            return
        duration = self.weapon_durations.get(name, .5)
        speed = animation.switch_speed * (self.overdrive_settings.animation_speed if overdrive else 1)
        start = max(duration * SWAP_TRAIL_START_FRACTION, animation.elapsed_seconds)
        end = min(duration * .86, animation.elapsed_seconds + seconds * speed)
        if start >= end:
            return
        direction = self.controller.direction
        clip_name = f"{name}/{direction}"
        if self.demo:
            clip_name = f"combo_04/{direction}"
            duration_scale = self.combat.combo.clips[clip_name].duration_ms / 1000 / duration
            start, end = start * duration_scale, end * duration_scale
        hull = self.sword_effects.swap_trail(clip_name, start, end, self.controller.position_m,
            self.energy_level, self.current_trail_color(),
            trajectory=self.sword_swap_trajectory)
        self.swap_actions.blade_swept(hull, name)

    def resolve_swap_counter(self, hit):
        if not self.swap_actions or hit.attack_start is None or hit.attack_end is None:
            return False
        if not self.swap_actions.counter(hit.attack_start - hit.attack_end, Vec2(*self.controller.facing)):
            return False
        self.hud.state = replace(self.hud.state, counter=True)
        self.start_counter_feedback(hit)
        if self.sound_player:
            self.sound_player.play("counter")
            self.sound_player.play("hit_metal", energy_level=self.energy_level)
        return True

    def missile_targets(self):
        return {target.target_id: Vec2(*target.position_m) for target in self.sword_targets
                if target.position_m is not None and self.hud.enemies[target.target_id]["health"].current > 0}

    def update_back_weapon(self, seconds):
        flight = self.missile_flight
        if flight is None or not self.hud or not flight.busy():
            return
        locked = self.hud.selected_target_id if self.hud.targets_enabled else None
        return flight.update(seconds, self.missile_targets(), Vec2(*self.controller.position_m),
                             Vec2(*self.controller.facing).normalized(Vec2(1, 0)), locked_target_id=locked,
                             energy_level=self.energy_level, overdrive=self.hud.state.overdrive,
                             hit=self.apply_missile_hit,
                             sound=self.sound_player.play if self.sound_player else None)

    def scale_ranged_damage(self, target_id, amount):
        """총탄·관통 폭발 피해. 교전 화면이 가디언 막 배율을 적용한다. 검·미사일 피해에는 쓰지 않는다."""
        return amount

    def apply_missile_hit(self, target_id, damage):
        """폭발 한 번의 피해를 생존 적에게만 적용한다. 폭발 피해는 여러 틱으로 나눠 Break에 반영한다."""
        enemy = self.hud.enemies.get(target_id)
        if enemy is not None and enemy["health"].current > 0:
            self.apply_action_hit(target_id, damage)
            self.apply_break_impact(target_id, "missile_impact", scale=1 / MISSILE_BLAST_HIT_COUNT)

    def mesh_angles(self, angles):
        if self.interpolation_enabled and not self.part_step_directions:
            return angles
        from ferrial_drive.combat.upper_lower import direction_index

        return tuple(direction_index(yaw) * 45 for yaw in angles)

    def tonfa_ribbon_phase(self):
        if (self.second_loadout and self.tonfa and self.tonfa.active and not self.tonfa.combo.waiting_for_input
                and self.weapon_animation.kind == "melee" and not self.weapon_animation.switching
                and not self.casting_ultimate):
            return self.tonfa.combo.elapsed_seconds / self.tonfa.hit_interval_seconds
        return None

    def draw_fallback_tonfa_ribbon(self, x, y, scale):
        phase = self.tonfa_ribbon_phase()
        if phase is None:
            return
        direction = self.tonfa.direction
        facing = Vec2(*self.projection.project((direction.x, direction.y))).normalized(Vec2(1, 0))
        hand_at = tonfa_hand_path(self.tonfa, Vec2(x, y), scale, facing, self.akimbo_muzzle_tracks)
        self.action_effects.draw_tonfa_ribbon(self.renderer, hand_at, phase, self.camera.zoom,
                                            self.current_energy_color())

    def draw_missiles(self):
        if self.missile_flight is None:
            return
        self.missile_flight.draw(self.renderer, self.camera, smoke_renderer=self.missile_effect_renderer,
                                 player_mesh=self.player_mesh, sprite_scale=self.style["sprite_scale"],
                                 ground_particles=self.ground_effect_renderer is not None)

    def action_fade_opacity(self):
        if not self.effect_preferences.screen_shade:
            return 0
        if self.break_assault:
            return self.break_assault.settings.fade_at(self.break_assault.elapsed_seconds)
        if self.casting_ultimate:
            cast = self.ultimate.cast
            enter = min(1, cast.elapsed_seconds / cast.timing.intro_seconds)
            fade_seconds = cast.timing.fade_out_seconds or cast.timing.recovery_seconds
            leave = 1 - min(1, max(0, cast.elapsed_seconds - cast.fade_out_start_seconds) / fade_seconds)
            return self.config.get("ultimate_fade_opacity", .62) * min(enter, leave)
        if self.swap_actions and self.swap_actions.success_seconds > 0:
            remaining = self.swap_actions.success_seconds
            weight = min(1, (.32 - remaining) / .075, remaining / .12)
            return self.swap_actions.settings["counter_fade_opacity"] * weight
        return 0

    def ultimate_screen_flash_opacity(self):
        return self.ultimate_visuals.screen_flash_opacity(self.ultimate.cast if self.casting_ultimate else None)

    def update_loadout_fade(self, seconds):
        if self.loadout_fade_seconds <= 0:
            return
        self.loadout_fade_seconds = max(0, self.loadout_fade_seconds - seconds)
        if self.loadout_fade_seconds <= .14 and not self.loadout_fade_swapped:
            self.loadout_fade_swapped = True
            self.hud.perform("loadout")

    def weapon_fade(self):
        if self.casting_ultimate:
            cast = self.ultimate.cast
            if cast.attack.travel_m and cast.elapsed_seconds < cast.timing.action_start_seconds:
                color = self.ultimate_effect_color
                energy = tuple(int(color[index:index + 2], 16) / 255 for index in (1, 3, 5))
                intensity = min(1, cast.elapsed_seconds / (cast.timing.intro_seconds * .72))
                return energy, intensity, 1, ("sword",)
        remaining = self.loadout_fade_seconds
        if remaining <= 0:
            return None
        weight = max(0, min(1, (remaining - .14) / .14))
        if self.loadout_fade_swapped:
            return (1, 1, 1), min(1, remaining / .14), 1
        color = self.current_energy_color()
        energy = tuple(int(color[index:index + 2], 16) / 255 for index in (1, 3, 5))
        return energy, 1 - weight, weight

    @property
    def gun(self):
        index = self.hud.state.hud.active_loadout_index if self.hud else 0
        return self.guns[index]

    @property
    def second_loadout(self):
        return bool(self.hud and self.hud.state.hud.active_loadout_index == 1)

    def request_primary_attack(self):
        if (self.encounter_finished() or self.casting_ultimate or self.break_assault or self.loadout_fade_seconds > 0
                or (self.swap_actions and self.swap_actions.success_seconds > 0)):
            return False
        if self.weapons_enabled:
            if self.weapon_animation.switching:
                return False
            if self.weapon_animation.kind == "ranged":
                self.single_shot_requested = True
                return True
            if self.second_loadout and self.tonfa:
                return self.tonfa.request(Vec2(*self.aim()))
        if not self.combat:
            return False
        started = not self.combat.active
        accepted = self.combat.request_attack(self.aim())
        if accepted and started:
            self.playback.reset()
        return accepted

    def current_weapon_motion(self, *, predict_fire=False, special=True):
        if not self.weapons_enabled:
            return None
        if special and self.break_assault:
            cast = self.break_assault
            direction = direction_name((cast.direction.x, cast.direction.y))
            return WeaponMotion(cast.motion, cast.motion_seconds, direction=direction)
        if special and self.casting_ultimate and not predict_fire:
            cast = self.ultimate.cast
            direction = direction_name((cast.direction.x, cast.direction.y))
            name = self.ultimate.slot.weapon_motion
            timing = cast.timing
            elapsed = cast.elapsed_seconds
            sheath_progress = cast.sheath_progress
            if sheath_progress is not None and "sword_sheath" in self.weapon_durations:
                duration = self.weapon_durations["sword_sheath"]
                return WeaponMotion("sword_sheath", sheath_progress * duration, direction=direction)
            if cast.attack.travel_m and name == ULTIMATE_THRUST_MOTION and f"{name}/{direction}" in self.attack_resources:
                # 12fps 원본의 0, 2, 4, 5번 키를 준비, 돌진, 찌르기 유지, 회수에 쓴다.
                if elapsed < timing.action_start_seconds:
                    frame = 2 * elapsed / timing.action_start_seconds
                elif elapsed < timing.action_end_seconds:
                    frame = 2 + 2 * cast.action_progress
                elif elapsed < timing.impact_start_seconds:
                    frame = 4
                else:
                    impact_span = cast.impact_end_seconds - timing.impact_start_seconds
                    frame = 4 + min(1, (elapsed - timing.impact_start_seconds) / impact_span)
                return WeaponMotion(name, frame / PLAYER_MOTION_FPS, direction=direction)
            if name not in self.weapon_durations:
                name = "sword_draw" if cast.attack.travel_m else "gun_aim_fire"
            if name in self.weapon_durations:
                duration = self.weapon_durations[name]
                action = timing.action_start_seconds
                if cast.attack.travel_m:
                    phase = .42 * elapsed / action if elapsed < action else .42 + .58 * cast.action_progress
                else:
                    phase = (.5 * elapsed / action if elapsed < action else
                             .5 + .5 * (elapsed - action) / (timing.duration_seconds - action))
                return WeaponMotion(name, min(duration, phase * duration), direction=direction)
        if special and self.swap_actions and self.swap_actions.success_seconds > 0 and not predict_fire:
            name = self.swap_actions.counter_motion
            if name not in self.weapon_durations:
                name = "sword_combo_04"
            if name in self.weapon_durations:
                elapsed = (1 - self.swap_actions.success_seconds / .32) * self.weapon_durations[name]
                return WeaponMotion(name, elapsed, direction=self.controller.direction)
        if special and self.second_loadout and not self.weapon_animation.switching and not predict_fire:
            if (self.tonfa and self.tonfa.active and not self.tonfa.combo.waiting_for_input
                    and self.weapon_animation.kind == "melee"):
                combo = self.tonfa.combo
                name = combo.clip_name.split("/")[0]
                followup_motion = f"tonfa_fire_{self.tonfa.off_hand}"
                if self.hud and self.hud.state.overdrive and followup_motion in self.weapon_durations:
                    name = followup_motion
                if name in self.weapon_durations:
                    speed = self.weapon_durations[name] / self.tonfa.hit_interval_seconds
                    return WeaponMotion(name, combo.elapsed_seconds * speed, playback_speed=speed,
                                        direction=combo.direction)
            if self.weapon_animation.kind == "ranged":
                reload_motion = f"shotgun_reload_{self.shotgun_reload_hand}"
                fire_hand = "r" if self.gun.shots_fired % 2 else "l"
                fire_motion = f"shotgun_fire_{fire_hand}"
                pan_motion = f"shotgun_pan_{fire_hand}"
                if self.hud and (self.hud.aiming or self.hud.state.overdrive) and pan_motion in self.weapon_durations:
                    fire_motion = pan_motion
                if self.shotgun_reload_seconds > 0 and reload_motion in self.weapon_durations:
                    duration = min(.32, self.shotgun["reload_interval_seconds"])
                    elapsed = self.weapon_durations[reload_motion] * (1 - self.shotgun_reload_seconds / duration)
                    return WeaponMotion(reload_motion, max(0, elapsed), direction=self.controller.direction)
                if self.gun.shot_age_seconds < self.gun.interval_seconds and fire_motion in self.weapon_durations:
                    elapsed = self.weapon_durations[fire_motion] * self.gun.shot_age_seconds / self.gun.interval_seconds
                    return WeaponMotion(fire_motion, elapsed, direction=self.controller.direction)
                name = "shotgun_ready"
            else:
                name = "tonfa_ready"
            if name in self.weapon_durations:
                return WeaponMotion(name, self.playback.elapsed_seconds, loop=True, direction=self.controller.direction)
        state = "boost" if self.controller.boost_preparing else self.controller.state
        selection = self.weapon_animation.select(state,
            shot_age_seconds=0 if predict_fire else self.gun.shot_age_seconds,
            shot_interval_seconds=self.gun.interval_seconds, durations=self.weapon_durations)
        return replace(selection, direction=self.controller.direction) if selection else None

    def update_guns(self, seconds, previous_root, *, allow_fire=True, tonfa_followups=()):
        overdrive = bool(self.hud and self.hud.state.overdrive)
        fire_rate = self.overdrive_settings.cooldown_speed if overdrive else 1
        damage = self.gun_settings.damage(self.energy_level, overdrive)
        self.shotgun_reload_seconds = max(0, self.shotgun_reload_seconds - seconds)
        firing = (allow_fire and (self.attack_held or self.single_shot_requested)
                  and self.weapon_animation.kind == "ranged" and not self.weapon_animation.switching)
        selection = self.current_weapon_motion(predict_fire=firing and (self.gun.ammo > 0 or overdrive), special=False)
        root = Vec2(*self.projection.project(self.controller.position_m))
        previous = Vec2(*previous_root)
        def position_at(offset):
            return previous + (root - previous) * (offset / seconds if seconds else 1)

        def muzzle_at(offset):
            position = position_at(offset)
            time = max(0, selection.elapsed_seconds - (seconds-offset) * selection.playback_speed)
            return self.muzzle_position(selection, position, time)

        def barrel_at(offset, motion, label, events):
            """발사 프레임에 그릴 자세의 총신 끝을 탄 시작점으로 삼는다. 읽을 수 없으면 None이다."""
            live = self.shot_barrel_offset(motion, label, [*self.pose_events, *events], seconds, root - previous)
            return None if live is None else position_at(offset) + live

        def smg_muzzle(offset):
            state = "boost" if self.controller.boost_preparing else self.controller.state
            shown = self.weapon_animation.select(state, shot_age_seconds=seconds - offset,
                shot_interval_seconds=self.gun.interval_seconds, durations=self.weapon_durations)
            barrel = None
            if shown and shown.name in HELD_GUN_MOTIONS:
                barrel = barrel_at(offset, replace(shown, direction=self.controller.direction), "muzzle", ("gun_fire",))
            return muzzle_at(offset) if barrel is None else barrel
        targets = ()
        if firing or tonfa_followups or any(gun.projectiles for gun in self.guns):
            targets = [t for t in self.sword_targets
                       if not self.hud or self.hud.enemies[t.target_id]["health"].current > 0]
        for gun in self.guns:
            previous_shots = gun.shots_fired
            impact_kind = "shotgun_pellet_impact" if self.shotgun and gun is self.guns[1] else "pdw_impact"
            aiming = bool(self.hud and self.hud.aiming)
            if self.shotgun and gun is self.guns[1]:
                plan = self.shotgun_settings.fire_plan(self.energy_level, aiming=aiming, overdrive=overdrive)
                pattern = plan.pattern

                def akimbo_muzzle(offset):
                    hand = "l" if gun.shots_fired % 2 else "r"
                    motion = f"shotgun_fire_{hand}"
                    if self.hud and (aiming or overdrive) and f"shotgun_pan_{hand}" in self.weapon_durations:
                        motion = f"shotgun_pan_{hand}"
                    if motion in self.weapon_durations:
                        phase = min(1, (seconds - offset) / gun.interval_seconds)
                        shown = WeaponMotion(motion, self.weapon_durations[motion] * phase,
                                             direction=self.controller.direction)
                        barrel = barrel_at(offset, shown, f"muzzle_shotgun_{hand}",
                                           ("shotgun_fire", f"shotgun_fire_{hand}"))
                        if barrel is not None:
                            return barrel
                    live = self.shotgun_barrel_offset(hand, aiming or overdrive)
                    if live is not None:
                        return position_at(offset) + live
                    if self.akimbo_muzzle_tracks:
                        position = position_at(offset)
                        clip = f"shotgun_fire_{hand}/{self.controller.direction}"
                        return position + self.akimbo_muzzle_tracks.sample(clip, 0) * self.style["sprite_scale"] * 2
                    muzzle = muzzle_at(offset)
                    facing = (self.ranged_aim_position() - muzzle).normalized(Vec2(1, 0))
                    side = -1 if gun.shots_fired % 2 else 1
                    return muzzle + Vec2(-facing.y, facing.x) * (side * 16)
                gun.update(seconds, akimbo_muzzle, self.ranged_aim_position(), targets,
                           firing=firing and gun is self.gun and (plan.panning or self.single_shot_requested),
                           aiming=aiming, rate=plan.rate, pattern=pattern, damage=plan.damage,
                           max_shots=plan.max_shots, consume_ammo=not overdrive,
                           penetration_count=plan.penetration_count)
                if gun.shot_events and gun is self.gun and self.can_step_for_attack():
                    self.shotgun_step = (Vec2(*self.aim()).normalized(Vec2(1, 0)), min(.11, gun.interval_seconds * .5), 0.)
                for strike in tonfa_followups:
                    position = (Vec2(*self.projection.project((strike.origin_m.x, strike.origin_m.y)))
                                if strike.origin_m is not None else position_at(strike.offset_seconds))
                    facing = Vec2(*self.projection.project((strike.direction.x, strike.direction.y)))
                    direction = facing.normalized(Vec2(1, 0))
                    side = 1 if strike.shotgun_hand == "r" else -1
                    muzzle = position + Vec2(0, -50) + Vec2(-direction.y, direction.x) * (side * 16)
                    motion = f"tonfa_fire_{strike.shotgun_hand}"
                    clip = f"{motion}/{direction_name((strike.direction.x, strike.direction.y))}"
                    if self.akimbo_muzzle_tracks and motion in self.weapon_durations and clip in self.akimbo_muzzle_tracks.tracks:
                        time = self.weapon_durations[motion] * TONFA_HIT_PHASE
                        muzzle = position + self.akimbo_muzzle_tracks.sample(clip, time) * self.style["sprite_scale"] * 2
                    direction = (position + facing * pattern.range_m - muzzle).normalized(direction)
                    gun.fire_followup(muzzle, direction, targets, range_m=pattern.range_m,
                                      damage=self.tonfa.shotgun_damage, seconds=max(0, seconds - strike.offset_seconds))
                if gun.shot_events:
                    self.shotgun_reload_seconds = 0
                elif gun.reloaded_rounds and gun is self.gun and self.weapon_animation.kind == "ranged":
                    self.shotgun_reload_hand = "l" if self.shotgun_reload_hand == "r" else "r"
                    self.shotgun_reload_seconds = min(.32, self.shotgun["reload_interval_seconds"])
                first_shot = gun.shots_fired - len(gun.shot_events)
                for shot, (muzzle, direction) in enumerate(gun.shot_events, first_shot):
                    # 탄 시작점과 같은 규칙으로 쏜 손의 총신을 정한다.
                    self.emit_muzzle("shotgun", muzzle, direction, f"muzzle_shotgun_{'l' if shot % 2 else 'r'}")
            else:
                gun.update(seconds, smg_muzzle, self.ranged_aim_position(), targets,
                           firing=firing and gun is self.gun, aiming=aiming, rate=fire_rate,
                           damage=damage, consume_ammo=not overdrive,
                           explosion_radius_m=self.gun_settings.explosion_radius_m if overdrive else 0,
                           explosion_damage=self.gun_settings.explosion_damage if overdrive else 0,
                           max_shots=1 if self.single_shot_requested and not self.attack_held else None)
            if gun.shots_fired != previous_shots:
                self.gun_recoil.trigger((self.guns.index(gun), gun.shots_fired),
                                       (-gun.shot_direction.x, -gun.shot_direction.y), overdrive=overdrive)
                if self.shotgun and gun is self.guns[1]:
                    # 발사 직후의 발 수로 방금 쏜 손을 고른다. 발사 동작 선택과 같은 규칙이다.
                    self.pose_events += ["shotgun_fire", f"shotgun_fire_{'r' if gun.shots_fired % 2 else 'l'}"]
                else:
                    self.pose_events.append("gun_fire")
                    self.emit_muzzle("smg", gun.muzzle, gun.shot_direction, "muzzle")
            if self.sound_player:
                shotgun_gun = bool(self.shotgun) and gun is self.guns[1]
                for event in gun.trigger_events:
                    self.sound_player.play(("shotgun_fire" if shotgun_gun else "gun_fire")
                                           if event == "shot" else "gun_empty")
                if not shotgun_gun and self.burst_tails[self.guns.index(gun)].update(
                        gun.shots_fired, gun.shot_age_seconds, gun.interval_seconds):
                    self.sound_player.play("gun_fire_tail")
                if not shotgun_gun and self.ricochet_gate.update(gun.shots_fired - previous_shots):
                    self.sound_player.play("gun_ricochet")
            for shot_id, target_id, impact in gun.impact_events:
                # 관통마다 독립 명중점을 보존하며 이미 생성된 폭발은 직격 적 사망 뒤에도 처리한다.
                if self.hud and self.hud.enemies[target_id]["health"].current <= 0 and not impact.explosion_damage:
                    continue
                self.mark_target_hit(target_id)
                target = self.find_sword_target(target_id)
                self.gun_contact.emit(impact.position, impact.direction, target.material, seed=shot_id,
                                      overdrive=overdrive or impact.explosion_damage > 0)
                self.react_to_gun_hit(target, impact.position, impact.direction,
                                      strength=.8 if impact_kind == "shotgun_pellet_impact" else 1.,
                                      overdrive=overdrive or impact.explosion_damage > 0)
                if self.sound_player and not impact.explosion_damage:
                    self.sound_player.play("gun_hit")
                    if target.material in ("metal", "steel"):
                        self.sound_player.play("gun_hit_metal")
                carriers = self.on_gun_hit(target_id, impact)
                self.note_kill_cause(target_id, "gun", (impact.direction.x, impact.direction.y))
                self.camera_impact.trigger(("gun", self.guns.index(gun), shot_id),
                    (impact.direction.x, impact.direction.y), amplitude_pixels=(self.gun_settings.overdrive_hit_camera_pixels
                    if overdrive else self.gun_settings.hit_camera_pixels))
                if self.hud:
                    self.hud.damage_target(target_id, self.scale_ranged_damage(target_id, impact.damage),
                                           carriers=carriers)
                    self.apply_break_impact(target_id, impact_kind)
                if impact.explosion_damage:
                    if self.sound_player:
                        self.sound_player.play("gun_explosion")
                    for nearby in explosion_targets(impact, target, targets, self.projection):
                        if self.hud and self.hud.enemies[nearby.target_id]["health"].current > 0:
                            self.mark_target_hit(nearby.target_id)
                            self.hud.damage_target(nearby.target_id,
                                                   self.scale_ranged_damage(nearby.target_id, impact.explosion_damage))
                            self.apply_break_impact(nearby.target_id, impact_kind)
                            blast = (nearby.center - impact.position).normalized(impact.direction)
                            if nearby.target_id != target_id:
                                self.react_to_gun_hit(nearby, nearby.center, blast, strength=1.4, overdrive=True)
                            self.note_kill_cause(nearby.target_id, "gun", (blast.x, blast.y))
                            self.hit_shockwaves.emit((nearby.center.x, nearby.center.y), direction=(blast.x, blast.y),
                                color=self.shockwave_color(), key=("enemy", nearby.target_id))
        self.single_shot_requested = False
        if self.hud:
            loadouts = tuple(replace(loadout, ranged=replace(loadout.ranged, rounds=self.guns[i].ammo,
                                                             capacity_rounds=self.guns[i].settings.magazine_rounds))
                             for i, loadout in enumerate(self.hud.state.hud.loadouts))
            if loadouts != self.hud.state.hud.loadouts:
                self.hud.set_hud(loadouts=loadouts)

    def react_to_gun_hit(self, target, contact, direction, *, strength, overdrive):
        """맞은 적의 점멸·튕김과 관통 파편을 시작한다."""
        position = getattr(target, "position_m", None)
        foot = Vec2(*self.projection.project(position)) if position is not None else target.center
        self.gun_hit_reactions.impact(target.target_id, contact, direction, foot, strength=strength,
                                      y_scale=self.projection.y_scale, overdrive=overdrive)

    def muzzle_position(self, selection, root, source_seconds=None):
        if self.demo:
            facing = Vec2(*self.projection.project(self.controller.facing)).normalized(Vec2(1, 0))
            return root + facing * 65 + Vec2(0, -48)
        if selection is None or self.muzzle_tracks is None:
            raise ValueError("실제 총구 추적과 선택한 총 모션이 필요하다.")
        time = selection.elapsed_seconds if source_seconds is None else source_seconds
        if self.pose_tracks and selection.name in self.pose_tracks.tracks:
            return root + self.pose_tracks.projected(selection.name, time, "muzzle") * self.style["sprite_scale"]
        return root + self.muzzle_tracks.sample(selection.clip_name, time, loop=selection.loop) * self.style["sprite_scale"]

    def shotgun_barrel_offset(self, hand, panning):
        """화면의 몸과 같은 각도에서 발사 동작 첫 자세의 총신 끝을 읽는다. 메시 자세가 없으면 None이다."""
        label = f"muzzle_shotgun_{hand}"
        sampler = self.pose_sampler
        if sampler is None or label not in sampler.anchors:
            return None
        motion = f"shotgun_pan_{hand}" if panning and sampler.has_motion(f"shotgun_pan_{hand}") else f"shotgun_fire_{hand}"
        if not sampler.has_motion(motion):
            return None
        matrices = sampler.matrices(motion, 0, False, *self.mesh_angles(self.part_render_angles(motion)),
                                    upper_held=self.mesh_held_bones(motion))
        return self.pose_tracks.project_matrices(matrices, label) * self.style["sprite_scale"]

    def shot_barrel_offset(self, weapon_motion, label, events, seconds, root_delta):
        """이번 프레임의 갱신 끝에 그릴 자세(전환·기울기·반동 포함)의 총신 끝을 root 기준 투영 픽셀로 읽는다."""
        sampler = self.pose_sampler
        if sampler is None or seconds <= 0 or label not in sampler.anchors:
            return None
        name, elapsed, loop, angles, lower = self.mesh_motion_pose(weapon_motion)
        if not sampler.has_motion(name):
            return None
        velocity = tuple(value / seconds for value in self.projection.unproject((root_delta.x, root_delta.y)))
        matrices = sampler.preview(name, elapsed, loop, *angles, lower=lower, upper_held=self.mesh_held_bones(name),
                                   delta_seconds=seconds, velocity_mps=velocity[:2],
                                   observed_yaw_degrees=self.part_render_angles()[1], events=events)
        return self.pose_tracks.project_matrices(matrices, label) * self.style["sprite_scale"]

    def emit_muzzle(self, kind, muzzle, direction, barrel):
        """총구 화염·불똥과 그 아래 바닥의 먼지를 함께 낸다."""
        shooter = Vec2(*self.projection.project(self.controller.position_m))
        dust = (self.renderer.rgba(self.ground.color_at((shooter.x, shooter.y), blend=1))[:3]
                if getattr(self.ground, "colors", None) else None)
        self.muzzle_flashes.emit(kind, muzzle, direction, shooter=shooter, y_scale=self.projection.y_scale,
                                 density=self.action_effects.density, dust_rgb=dust, anchor=barrel)

    def muzzle_anchor(self, flash):
        """총구 화염이 따라갈, 이번 프레임에 그린 자세의 총신 끝. 읽을 수 없으면 None(발사 위치 유지)."""
        root = Vec2(*self.projection.project(self.controller.position_m))
        if self.drawn_player_pose is None:
            selection = self.current_weapon_motion()
            if flash.kind != "smg" or self.muzzle_tracks is None or not selection or selection.name not in HELD_GUN_MOTIONS:
                return None
            return self.muzzle_position(selection, root)
        name, matrices = self.drawn_player_pose
        if flash.anchor == "muzzle":
            shown = name in HELD_GUN_MOTIONS
        else:
            shown = self.second_loadout
        if not shown or flash.anchor not in self.pose_sampler.anchors:
            return None
        root_offset = self.pose_tracks.project_matrices(matrices, flash.anchor)
        return root + root_offset * self.style["sprite_scale"]

    def muzzle_body_light(self, color):
        """가장 밝은 총구 화염을 기체 메시의 점광원으로 바꾼다. 화염이나 총신을 읽을 수 없으면 None."""
        flash = self.muzzle_flashes.strongest()
        if (flash is None or self.casting_ultimate or self.drawn_player_pose is None
                or self.muzzle_anchor(flash) is None):
            return None
        style = self.muzzle_flashes.styles[flash.kind]
        return (self.pose_sampler.anchor_cm(self.drawn_player_pose[1], flash.anchor),
                style["body_light_radius_m"] * 100, color,
                style["body_light_strength"] * self.muzzle_flashes.light_level(flash))

    def draw_muzzle_ground_light(self):
        if self.gun_renderer is not None:
            energy = self.renderer.rgba(self.current_energy_color())[:3]
            self.gun_renderer.hit_reactions.draw_ground(
                self.camera, self.gun_hit_reactions, energy, self.projection.y_scale)
            for reactions in self.player_hit_reactions.kinds.values():
                self.gun_renderer.hit_reactions.draw_ground(self.camera, reactions, energy, self.projection.y_scale)
        if self.weapons_enabled and self.gun_renderer is not None and not self.casting_ultimate:
            self.gun_renderer.muzzle_renderer.draw_ground(
                self.camera, self.muzzle_flashes, self.renderer.rgba(self.current_energy_color())[:3],
                Vec2(*self.projection.project(self.controller.position_m)), self.projection.y_scale)

    def upper_lower_angles(self):
        if self.aim_follow:
            return self.aim_follow.upper_yaw_degrees, self.aim_follow.lower_yaw_degrees
        yaw = degrees(atan2(self.controller.facing[1], self.controller.facing[0]))
        return yaw, yaw

    def update_part_angles(self, previous_angles, delta_seconds):
        fps = self.config["upper_lower"].get("direction_sample_fps", 24) if self.mesh_data is not None else None
        if not fps or delta_seconds <= 0:
            return
        total = self.part_angle_remainder_seconds + delta_seconds
        ticks = floor(total * fps + 1e-9)
        self.part_angle_remainder_seconds = max(0, total - ticks / fps)
        if self.part_angles is None:
            self.previous_part_angles = self.part_angles = previous_angles
        if ticks:
            angles = self.upper_lower_angles()
            weight = 1 - self.part_angle_remainder_seconds / delta_seconds
            self.previous_part_angles = (self.part_angles if ticks == 1 else
                                         interpolate_angles(previous_angles, angles, weight - 1 / (fps * delta_seconds)))
            self.part_angles = interpolate_angles(previous_angles, angles, weight)

    def part_render_angles(self, motion=None):
        if motion == ULTIMATE_THRUST_MOTION and self.casting_ultimate:
            direction = self.ultimate.cast.direction
            yaw = degrees(atan2(direction.y, direction.x))
            return yaw, yaw
        if (self.mesh_data is not None and self.part_angles is not None and self.interpolation_enabled
                and not self.part_step_directions):
            fps = self.config["upper_lower"].get("direction_sample_fps", 24)
            return interpolate_angles(self.previous_part_angles, self.part_angles,
                                      self.part_angle_remainder_seconds * fps)
        return self.upper_lower_angles()

    def perform_hud_action(self, action):
        """시연 동작의 실제 피해·발동 결과만 충격파·소리로 전달한다."""
        if action == "counter":
            return
        if action == "ultimate" and self.ultimate:
            self.start_ultimate()
            return
        if self.casting_ultimate and action in ("swap", "loadout", "damage_player", "activate_overdrive", "overdrive"):
            return
        if self.break_assault and action in ("swap", "loadout", "activate_overdrive", "overdrive"):
            return
        ultimate_before = self.hud.state.ultimate_cooldown_seconds
        audible = not self.paused and not self.hud.blocking
        player_health_before = self.hud.state.hud.player_health.current
        target_damage_before = self.hud.state.hud.total_damage_dealt
        target_id = self.hud.selected_target_id
        target_position = self.hud.target_position(target_id) if target_id is not None else None
        if self.weapons_enabled and action in ("swap", "loadout"):
            if (self.loadout_fade_seconds > 0 or self.weapon_animation.switching
                    or (self.combat and self.combat.active and not self.combat.boosting
                        and not self.combat.combo.waiting_for_input)
                    or (self.tonfa and self.tonfa.active and not self.tonfa.combo.waiting_for_input)):
                return
            if self.tonfa:
                self.tonfa.reset()
            if self.combat:
                self.combat.combo.reset()
                self.combat.attack_steps = []
                self.combat.stop_auto_swing()
            if action == "loadout" and self.shotgun:
                self.release_attack()
                self.loadout_fade_seconds = .28
                self.loadout_fade_swapped = False
                return
        self.hud.perform(action)
        if action == "damage_player" and self.hud.state.hud.player_health.current < player_health_before:
            self.emit_player_shockwave()
        elif action == "damage_target" and self.hud.state.hud.total_damage_dealt > target_damage_before:
            self.hit_shockwaves.emit(target_position, color=self.shockwave_color(), key=("enemy", target_id))
        if self.weapons_enabled and action in ("swap", "loadout"):
            kind = self.hud.state.hud.active_weapon_kind
            if kind == "melee":
                self.hud.aiming = False
            self.weapon_animation.request(kind, force=action == "loadout",
                                          draw_only_speed=self.counter_draw_speed(action, kind))
            if action == "swap" and self.second_loadout:
                name = "shotgun_to_tonfa" if kind == "melee" else "tonfa_to_shotgun"
                if name in self.weapon_durations:
                    self.weapon_animation.queue = [name]
            if self.swap_actions:
                self.swap_actions.swapped(self.hud.state.hud.active_loadout_index,
                    sword_transition=action == "swap" and not self.second_loadout,
                    back_weapon_equipped=kind == "ranged")
        if not self.sound_player or not audible:
            return
        if action == "ultimate" and ultimate_before == 0 and self.hud.state.ultimate_cooldown_seconds > 0:
            self.sound_player.play("ultimate")

    def handle_event(self, event):
        p = self.pico
        if not self.script and event.type == p.SDL_MOUSEBUTTONUP and event.button == p.SDL_BUTTON_LEFT:
            self.release_attack(discard_requested=False)
        if event.type == p.SDL_KEYDOWN and event.key == p.SDLK_F10:
            self.running = False
            return
        if self.hud and self.hud.graphics_settings.opened:
            if event.type == p.SDL_KEYDOWN and event.key == p.SDLK_ESCAPE:
                self.hud.graphics_settings.cancel()
            else:
                self.hud.pointer(event, p, self.paused)
            return
        if self.script:
            # 지정 입력의 조준·상태가 실제 데스크톱 입력에 덮이지 않게 한다.
            if event.type == p.SDL_KEYDOWN and event.key == p.SDLK_F10:
                self.running = False
            return
        if self.hud:
            action = self.hud.pointer(event, p, self.paused)
            if action == "settings_opened":
                self.keys.clear()
                self.release_attack()
                self.hud.aiming = False
                return
            if action == "quit":
                self.running = False
            elif action == "continue":
                self.hud.perform(action)
                self.paused = False
                self.keys.clear()
                self.release_attack()
                return
            elif action == "new_game":
                self.perform_hud_action(action)
                return
            elif action in ("resume", "show_hud"):
                self.paused = False
                self.hud.scene = "combat"
            elif action == "show_menu":
                self.paused = False
                self.keys.clear()
                self.hud.scene = "menu"
            if action in ("resume", "show_hud", "show_menu"):
                self.release_attack()
                return
            if self.hud.scene == "menu" or self.hud.transition.active:
                self.keys.clear()
                self.release_attack()
                return
        # 실시간 발표 화면은 숨긴 창이라 포커스가 없어도 일시정지하지 않는다.
        if (event.type == p.SDL_WINDOWEVENT and event.window_event == p.SDL_WINDOWEVENT_FOCUS_LOST
                and not getattr(self, "stream_paths", None)):
            self.keys.clear()
            self.release_attack()
            self.paused = True
            if self.hud:
                self.hud.aiming = False
        elif event.type == p.SDL_MOUSEMOTION:
            self.mouse = (event.x, event.y)
        elif event.type in (p.SDL_KEYDOWN, p.SDL_KEYUP):
            if getattr(event, "repeat", False):
                return
            if self.hud and not self.paused and not self.hud.blocking and event.type == p.SDL_KEYDOWN:
                bound = self.key_bindings.action(p, event.key)
                if bound == "guard":
                    self.toggle_guard()
                    return
                if bound == "lock":
                    self.bind_hud_world()
                    self.hud.mouse = self.mouse
                    self.hud.select_mouse_target()
                    self.sync_lock_on_sound()
                    return
                actions = {}
                hud_action = {"overdrive": "activate_overdrive", "ultimate": "ultimate", "swap": "swap",
                              "loadout": "loadout"}.get(bound)
                if hud_action:
                    actions[event.key] = hud_action
                if self.debug_controls:
                    actions.update({p.SDLK_F1: "damage_target", p.SDLK_F2: "damage_player",
                                    p.SDLK_F3: "energy_down", p.SDLK_F4: "energy_up",
                                    p.SDLK_F6: "overdrive", p.SDLK_F7: "target_size",
                                    p.SDLK_F8: "absorb", p.SDLK_F9: "dash",
                                    p.SDLK_t: "toggle_target", p.SDLK_b: "dialogue", p.SDLK_4: "level"})
                    if self.break_assault_settings:
                        actions[p.SDLK_F11] = "practice_break"
                if self.break_assault_settings and bound == "assault":
                    actions[event.key] = "break_assault"
                if event.key in actions:
                    self.perform_hud_action(actions[event.key])
                    self.energy_level = self.hud.state.energy_level
                    return
            down = event.type == p.SDL_KEYDOWN
            bound = self.key_bindings.action(p, event.key)
            key = MOVE_TOKENS.get(bound)
            if bound == "dash":
                key = "right_shift" if event.key == p.SDLK_RSHIFT else "left_shift"
            if key:
                if down and not self.paused:
                    self.keys.add(key)
                else:
                    self.keys.discard(key)
            if down:
                if event.key == p.SDLK_F10:
                    self.running = False
                elif self.debug_controls and event.key == p.SDLK_F12:
                    self.part_step_directions = not self.part_step_directions
                elif event.key == p.SDLK_ESCAPE:
                    if self.hud is None or not self.hud.pause.transitioning:
                        self.paused = not self.paused
                    self.keys.clear()
                    self.release_attack()
                    if self.hud:
                        self.hud.aiming = False
                elif event.key == p.SDLK_F5:
                    self.reset()
                elif self.debug_controls and event.key == p.SDLK_g:
                    self.grid = not self.grid
                elif self.debug_controls and event.key == p.SDLK_h:
                    self.show_shadow = not self.show_shadow
                elif self.debug_controls and event.key == p.SDLK_i:
                    self.interpolation_enabled = not self.interpolation_enabled
                elif (self.stage and self.debug_controls and not self.paused
                      and event.key in (p.SDLK_6, p.SDLK_7, p.SDLK_8, p.SDLK_9, p.SDLK_0)):
                    # 1~4는 에너지·레벨 확인 키라 맵의 게이트 1~5는 6~0을 쓴다.
                    self.stage.toggle_gate((p.SDLK_6, p.SDLK_7, p.SDLK_8, p.SDLK_9, p.SDLK_0).index(event.key))
                elif self.debug_controls and event.key in (p.SDLK_1, p.SDLK_2, p.SDLK_3) and not self.paused:
                    self.set_energy_level(event.key - p.SDLK_1 + 1)
                elif (bound == "boost" and not self.paused and not self.casting_ultimate and not self.break_assault
                      and not (self.hud and self.hud.blocking)):
                    if self.hud:
                        self.hud.dash_override = None
                    if self.combat:
                        self.combat.request_boost(self.movement(), self.aim())
                    else:
                        self.controller.request_boost(self.movement(), self.aim())
        elif (event.type == p.SDL_MOUSEBUTTONDOWN and event.button == p.SDL_BUTTON_LEFT and not self.paused
              and not self.break_assault and not (self.hud and self.hud.blocking) and self.combat):
            self.attack_held = True
            self.request_primary_attack()

    def apply_input_entry(self, entry):
        """사전 지정 입력 한 항목을 적용한다. 스크립트와 발표 실시간 연출이 함께 쓴다."""
        if entry.get("reset"):
            self.reset()
        if "keys" in entry:
            self.keys = set(entry["keys"])
        if "mouse" in entry:
            self.mouse = tuple(entry["mouse"])
        if "paused" in entry:
            self.paused = entry["paused"]
            self.keys.clear()
            self.release_attack()
        if "interpolation" in entry:
            self.interpolation_enabled = entry["interpolation"]
        if "part_renderer" in entry:
            self.part_step_directions = not bool(entry["part_renderer"])
        if "player_mesh_groups" in entry:
            self.player_mesh_groups.update(entry["player_mesh_groups"])
        # 화면 캡처용: 교전 테스트 상단의 남은 적·단축키 띠를 끄거나 켠다.
        if "test_status" in entry and getattr(self, "encounter_view", None) is not None:
            self.encounter_view.show_test_status = bool(entry["test_status"])
        if self.hud and "ui_action" in entry:
            self.perform_hud_action(entry["ui_action"])
        # 원하는 무기 종류("melee"/"ranged")가 아니면 스왑한다. 공격 중이라 막혀도 반복 지정하면 다음 시도에서 바뀐다.
        if self.hud and entry.get("weapon") in ("melee", "ranged") and self.hud.state.hud.active_weapon_kind != entry["weapon"]:
            self.perform_hud_action("swap")
        if self.hud and "scene" in entry:
            self.hud.scene = entry["scene"]
            self.keys.clear()
            self.release_attack()
        if "energy_level" in entry:
            self.set_energy_level(entry["energy_level"])
        if self.hud and "aiming" in entry:
            self.hud.aiming = bool(entry["aiming"])
        if entry.get("capture"):
            name = entry["capture"]
            if not self.report_path or Path(name).name != name:
                raise ValueError("검토 캡처에는 --report와 파일 이름이 필요하다.")
            self.pending_capture = self.report_path.parent / "frames" / name
        if "attack_held" in entry:
            self.attack_held = entry["attack_held"]
            if not self.attack_held:
                self.release_attack()
        if entry.get("boost") and not self.paused and not self.casting_ultimate and not self.break_assault:
            (self.combat or self.controller).request_boost(self.movement(), self.aim())
        if entry.get("attack") and not self.paused and not (self.hud and self.hud.blocking) and self.combat:
            self.request_primary_attack()

    def update(self, delta_seconds):
        self.apply_preview_control()
        if getattr(self, "stream_paths", None) and self.live_stream is None:
            from ferrial_drive.combat.live_stream import LiveStream
            self.live_stream = LiveStream(self.pico, *self.stream_paths)
        self.sync_damage_display()
        self.frame += 1
        scripted = (self._script_frames.get(self.frame, ()) if self.script is self._script_source
                    else (entry for entry in self.script if entry["frame"] == self.frame))
        for entry in scripted:
            self.apply_input_entry(entry)
        if getattr(self, "live_stream", None):
            self.live_stream.poll_input(self.frame)
            if self.live_stream.orphaned():
                self.running = False
                return
            for entry in self.live_stream.due_entries(self.frame):
                self.apply_input_entry(entry)
        # 사전 지정 입력 검증은 렌더 속도와 독립된 60Hz다. 일반 조작은 실제 경과 시간을 쓴다.
        dt = 1 / 60 if self.script else min(delta_seconds, 0.1)
        if not self.paused and not (self.hud and self.hud.blocking):
            self.gun_contact.update(dt)
            self.gun_hit_reactions.update(dt)
            self.player_hit_reactions.update(dt)
            self.muzzle_flashes.update(dt)
            self.hit_shockwaves.update(dt)
            if self.guard_field:
                self.guard_field.update(dt)
            self.action_effects.update(dt)
            self.finisher_impact.update(dt)
            self.finisher_effects.update(dt)
            if self.ultimate_effects:
                self.ultimate_effects.update(dt)
        casting = self.casting_ultimate
        assault = self.break_assault
        if assault and self.controller.health.current <= 0:
            self.break_assault = assault = None
        previous_cast_seconds = self.ultimate.cast.elapsed_seconds if casting else 0
        if self.paused or (self.hud and self.hud.blocking) or (self.encounter_finished() and not (casting or assault)):
            if self.sound_player:
                self.sound_player.stop()
            self.update_hud(dt)
            return
        # 여기부터 dt는 전투 시간이다. 정지·슬로 중에도 카메라와 화면 연출은 실제 시간으로 진행한다.
        real_dt = dt
        dt = self.combat_clock.advance(real_dt)
        self.counter_feedback.update(real_dt)
        if dt <= 0:
            self.update_stopped_frame(real_dt)
            return
        previous_position_m = self.controller.position_m
        previous_angles = self.upper_lower_angles()
        previous_draw_angles = self.part_render_angles()
        if self.hud:
            # 첫 획득·유효성은 사격 전에 확인하고 교체 대기 시간은 HUD 갱신에서 한 번만 더한다.
            self.bind_hud_player()
            self.hud.update_world_view(0, update_markers=False)
        previous_position = self.projection.project(previous_position_m)
        overdrive = bool(self.hud and self.hud.state.overdrive)
        self.update_loadout_fade(dt)
        animation_speed = self.sync_overdrive_modifiers()
        prepare_before_seconds = self.controller.boost_prepare_remaining_seconds
        previous_movement_state = self.controller.presentation_state
        previous_boosting = self.controller.boost_remaining_seconds > 0
        movement = (0, 0) if casting or assault else self.movement()
        options = {"dash": bool({"left_shift", "right_shift"} & self.keys)}
        if self.combat:
            options["auto_swing"] = self.attack_held
        ultimate_hits = 0
        assault_hits = ()
        tonfa_active = (self.second_loadout and self.tonfa and self.weapon_animation.kind == "melee"
                        and not self.weapon_animation.switching)
        if casting:
            ultimate_hits = self.move_ultimate(dt)
        elif assault:
            previous_assault_seconds = assault.elapsed_seconds
            assault_hits = assault.advance(dt)
            self.carry_assault_target(assault, previous_assault_seconds)
            position = assault.position_at(assault.elapsed_seconds)
            self.controller.move_action((position.x, position.y), dt)
            self.controller.facing = (assault.direction.x, assault.direction.y)
        elif self.weapons_enabled and (tonfa_active or self.weapon_animation.kind == "ranged" or self.weapon_animation.switching):
            if self.combat:
                self.combat.attack_steps = []
            self.controller.update(dt, movement, self.aim(), dash=options["dash"], face_movement=False)
        else:
            (self.combat or self.controller).update(dt, movement, self.aim(), **options)
        if self.stage:
            self.stage.update(dt)
        if self.aim_follow:
            target = self.controller.facing if casting or assault else self.aim()
            yaw = degrees(atan2(target[1],target[0])) if any(target) else self.aim_follow.upper_yaw_degrees
            self.aim_follow.update(dt,yaw)
            upper = radians(self.aim_follow.upper_yaw_degrees)
            self.controller.facing = (cos(upper), sin(upper))
        self.update_part_angles(previous_angles, dt)
        if self.pose_tracks:
            self.pose_tracks.smooth = self.interpolation_enabled and not self.part_step_directions
            self.pose_tracks.begin_frame(previous_draw_angles, self.part_render_angles(),
                                         self.combat.attack_steps if self.combat else [], dt)
        self.update_swap_trail(dt, overdrive)
        if casting or assault:
            self.shotgun_step = None
        else:
            self.advance_shotgun_step(dt)
        tonfa_strikes = self.update_tonfa(dt, overdrive) if tonfa_active and not (casting or assault) else ()
        self.advance_encounter(dt, previous_position_m)
        if assault_hits and self.controller.health.current > 0:
            self.apply_break_assault_hits(assault, assault_hits)
        missile_shake = self.update_back_weapon(dt)
        tonfa_followups = self.apply_tonfa_strikes(tonfa_strikes)
        if self.weapons_enabled:
            self.weapon_animation.update(dt, self.weapon_durations, aiming=bool(self.hud and self.hud.aiming),
                                         state=self.controller.state, animation_speed=animation_speed)
            self.update_guns(dt, previous_position, allow_fire=not (casting or assault) and self.loadout_fade_seconds <= 0,
                             tonfa_followups=tonfa_followups)
        if casting:
            if self.controller.health.current <= 0 and not self.ultimate.cast.hits_emitted:
                self.ultimate.reset_cast()
            else:
                self.apply_ultimate_hits(ultimate_hits)
        if assault:
            self.finish_assault_effects(assault)
        movement_state = self.controller.presentation_state
        self.movement_vignette.update(dt, movement_state)
        self.movement_blur_direction = self.speed_line_direction(movement)
        self.speed_lines.update(dt, movement_state, self.movement_blur_direction, self.window_size,
                                self.camera.world_to_screen(self.projection.project(self.controller.position_m)),
                                self.controller.speed_mps,
                                tuple(-value * dt for value in self.camera.velocity_pixels_per_second))
        zoom = self.state_zoom(movement_state)
        focus = None if casting else self.locked_target_position()
        cast = self.ultimate.cast if self.casting_ultimate else None
        player_world = self.projection.project(self.controller.position_m)
        if self.ultimate_impact_frame is not None:
            center, impact_zoom = self.ultimate_impact_frame
            self.camera.update(center, None, dt, target_zoom=impact_zoom, quick_frame=True)
        elif self.counter_feedback.framing and not (casting or assault):
            self.frame_counter(real_dt, zoom)
        elif assault:
            self.frame_assault(assault, real_dt)
        elif cast and cast.sheath_progress is not None:
            left, top, width, height = self.player_world_bounds()
            center = left + width / 2, top + height / 2
            self.camera.update(center, None, dt, target_zoom=1.5, quick_frame=True)
        elif cast and cast.attack.travel_m:
            follow = cast.elapsed_seconds >= cast.timing.action_end_seconds
            self.camera.update(player_world if follow else self.camera.position, None, dt,
                               target_zoom=1.2 if follow and cast.timing.sheath_seconds else 1.5, quick_frame=follow)
            if (self.dash_camera_kick.enabled
                    and previous_cast_seconds < cast.timing.action_start_seconds <= cast.elapsed_seconds):
                amplitude = self.config.get("ultimate_dash_kick_pixels", 104)
                if not isfinite(amplitude) or amplitude < 0:
                    raise ValueError("필살기 돌진 킥은 0 이상의 유한한 픽셀 값이다.")
                axis = Vec2(*self.projection.project((cast.direction.x, cast.direction.y))).normalized()
                center = Vec2(*self.camera.position) + axis * (amplitude * self.dash_camera_kick.scale
                                                              / self.camera.zoom)
                self.camera.position = (center.x, center.y)
        else:
            self.camera.update(player_world, None if casting else self.mouse, dt,
                               target_zoom=1.5 if casting else zoom,
                               focus_world=(focus.x, focus.y) if focus is not None else None)
        self.camera_impact.update(real_dt)
        self.crosshair_spread.update(real_dt)
        self.update_combo_punch(real_dt)
        if missile_shake is not None:
            self.camera_impact.trigger(("missile", self.frame), missile_shake, amplitude_pixels=MISSILE_BLAST_SHAKE_PIXELS)
        self.gun_recoil.update(dt)
        self.dash_camera_kick.update(dt)
        dash_started = ((previous_movement_state == "idle" and movement_state in ("run", "dash"))
                        or (previous_movement_state == "run" and movement_state == "dash"))
        if not casting and dash_started:
            dx, dy = self.projection.project(movement)
            amplitude = self.dash_camera_kick.amplitude_pixels * (0.65 if movement_state == "run" else 1)
            self.dash_camera_kick.trigger(self.frame, (-dx, -dy), amplitude_pixels=amplitude)
        if not casting and not previous_boosting and self.controller.boost_remaining_seconds > 0:
            self.start_boost_feedback()
        self.sync_camera_feedback()
        self.track_cinematic_blur()
        if self.sword_effects:
            steps = self.combat.attack_steps if self.combat else []
            # 공격 위상은 가속된 steps를 따르고, 효과의 생성 시각·수명은 실제 초를 쓴다.
            self.sword_effects.update(dt, steps,
                                      self.energy_level, self.sword_targets, energy_color=self.current_energy_color(),
                                      trail_color=self.current_trail_color(),
                                      reach_multiplier=self.overdrive_settings.trail_scale if overdrive else 1)
            self.target_flash = {name: max(0, value - dt) for name, value in self.target_flash.items()}
            for strike_id, target_id in self.sword_effects.hits:
                self.mark_target_hit(target_id)
                carriers = self.on_sword_hit(strike_id, target_id)
                if self.hud:
                    enemy = self.hud.enemies.get(target_id)
                    alive = enemy is not None and enemy["health"].current > 0
                    damage = self.overdrive_settings.sword_damage if overdrive else self.sword_damage_by_energy_level[self.energy_level - 1]
                    self.hud.damage_target(target_id, damage, carriers=carriers)
                    if alive and enemy["health"].current <= 0:
                        self.start_kill_punch()
        if not self.combat or not self.combat.active:
            self.playback.update("boost" if self.controller.boost_preparing else self.controller.state,
                                 self.controller.direction, dt * animation_speed)
        if previous_movement_state != movement_state and "boost" in (previous_movement_state, movement_state):
            self.pose_events.append("boost_start" if movement_state == "boost" else "boost_end")
        self.observe_pose(dt, previous_position_m)
        if self.sound_cues:
            attacking = bool(self.combat and self.combat.active)
            hits = self.sword_effects.hits if self.sword_effects else ()
            mode = ground_effect_mode(self.controller.state,
                attack_index=self.combat.combo.attack_index if attacking else None,
                waiting=self.combat.combo.waiting_for_input if attacking else False, dash=options["dash"])
            self.sound_cues.update(dt, self.controller,
                self.combat.attack_steps if self.combat else [],
                hits,
                prepare_before_seconds=prepare_before_seconds, energy_level=self.energy_level,
                scraping=mode is not None and self.controller.speed_mps > 0.05,
                dashing=mode in ("dash", "dash_attack") and self.controller.speed_mps > 0.05,
                dash_output=self.controller.dash_output if mode == "dash" else 1,
                hit_materials={target.target_id: target.material for target in self.sword_targets} if hits else None)
        self.update_hud(dt, targets_current=True)
        if self.ground_effects:
            self.update_ground_effects(dt, previous_position)
        if self.report_path:
            self.trace.append({"frame": self.frame, "position_m": self.controller.position_m,
                               "state": self.controller.state, "direction": self.controller.direction,
                               "strong_dash": self.controller.state == "dash" and self.controller.strong_dash,
                               "motion": self.playback.motion, "speed_mps": self.controller.speed_mps,
                               "movement_speed_mps": self.controller.movement_speed_mps})
            self.trace[-1]["boost_preparing"] = self.controller.boost_preparing
            self.trace[-1]["boost_remaining_seconds"] = self.controller.boost_remaining_seconds
            self.trace[-1]["camera_zoom"] = self.camera.zoom
            self.trace[-1]["camera_impact_offset_pixels"] = self.camera.feedback_offset_pixels
            if self.aim_follow:
                self.trace[-1].update(upper_yaw_degrees=self.aim_follow.upper_yaw_degrees,
                    lower_yaw_degrees=self.aim_follow.lower_yaw_degrees,
                    lower_following=self.aim_follow.lower_following,
                    pose_clip=None, pose_frame=None)
            if self.hud:
                self.trace[-1].update(radar_scale=self.hud.state.radar_scale,
                                     radar_solid_ratio=self.hud.state.radar_solid_ratio,
                                     lock_target_id=self.hud.selected_target_id,
                                     lock_pending_id=self.hud.auto_target.pending_id,
                                     lock_pending_seconds=self.hud.auto_target.pending_seconds)
                if self.ultimate:
                    self.trace[-1].update(loadout=self.hud.state.hud.active_loadout_index + 1,
                                         ultimate_level=self.hud.state.ultimate_level, casting_ultimate=self.casting_ultimate,
                                         energy_amount=self.hud.energy_amount.amount)
                    if self.casting_ultimate:
                        cast = self.ultimate.cast
                        self.trace[-1].update(ultimate_direction=(cast.direction.x, cast.direction.y),
                                             ultimate_hits_emitted=cast.hits_emitted)
                if self.swap_actions:
                    self.trace[-1].update(counter_cooldown_seconds=self.swap_actions.cooldown,
                                         missile_cooldown_seconds=self.swap_actions.missile_cooldown,
                                         missiles=len(self.swap_actions.missiles), back_weapon_stage=self.swap_actions.back_stage,
                                         back_weapon_phase=self.swap_actions.back.phase)
            if self.combat and self.combat.active:
                self.trace[-1].update(motion=self.combat.combo.clip_name, state="attack",
                    attack_index=self.combat.combo.attack_index, attack_elapsed_seconds=self.combat.combo.elapsed_seconds,
                    attack_strike_id=self.combat.strike_id, attack_queued=self.combat.combo.queued)
            self.trace[-1]["attack_held"] = self.attack_held
            if self.weapons_enabled:
                selection = self.current_weapon_motion()
                self.trace[-1].update(weapon_kind=self.weapon_animation.kind, weapon_switching=self.weapon_animation.switching,
                    gun_aiming=self.weapon_animation.aiming, gun_ammo=self.gun.ammo,
                    gun_muzzle=(self.gun.muzzle.x, self.gun.muzzle.y),
                    gun_shot_direction=(self.gun.shot_direction.x, self.gun.shot_direction.y),
                    gun_shots=sum(g.shots_fired for g in self.guns), gun_hits=[hit for g in self.guns for hit in g.hits],
                    weapon_motion=selection.clip_name if selection else None, energy_mask_color=self.current_energy_color())
            if self.sword_effects:
                self.trace[-1].update(energy_level=self.energy_level, sword_sections=len(self.sword_effects.sections),
                    attack_echoes=len(self.sword_effects.echoes), sword_hits=self.sword_effects.hits[:],
                    target_hits=self.target_hits.copy())
            if self.ground_effects:
                self.trace[-1]["ground_particles"] = len(self.ground_effects.particles)
                self.trace[-1]["ground_effect_mode"] = self.effect_mode
            if assault:
                self.trace[-1].update(break_assault_target=assault.target_id,
                    break_assault_seconds=assault.elapsed_seconds, break_assault_motion_seconds=assault.motion_seconds)
        if assault and (self.controller.health.current <= 0 or assault.elapsed_seconds >= assault.settings.duration_seconds):
            self.break_assault = None
            self.release_attack()

    def carry_assault_target(self, cast, previous_seconds):
        """피니셔가 주 대상을 옮기는 연결점. 정지 표적 훈련장에는 없다."""

    def finish_assault_effects(self, cast):
        """피니셔 여운 연출의 연결점. 정지 표적 훈련장에는 없다."""

    def encounter_finished(self):
        return False

    def advance_encounter(self, seconds, previous_position_m):
        """독립 교전 실행부가 적을 갱신하는 연결점. 기본 훈련장은 정지 표적을 유지한다."""

    def apply_break_impact(self, target_id, weapon, *, scale=1):
        """실제 적이 있는 교전 실행부가 원거리 타격의 제압치를 처리한다."""

    def current_energy_color(self):
        if self.hud and self.hud.view is not None:
            state = self.hud.state
            feedback = getattr(self.hud, "overdrive_feedback", None)
            ratio = feedback.ratio if feedback is not None else float(state.overdrive)
            standby = state.overdrive_charge_ratio * self.overdrive_settings.standby_tint_ratio
            return self.hud.view.level_energy_color(state.energy_level,
                                                   standby + (1 - standby) * ratio)
        return "#9DDFEA"

    def current_trail_color(self):
        """Standby의 검 Trail만 더 붉게 표시한다. UI·기체 마스크·잔상색은 유지한다."""
        color = self.current_energy_color()
        if not self.hud or self.hud.state.overdrive or not self.hud.state.overdrive_ready:
            return color
        return energy_color(color, self.hud.view.style["overdrive_red"], self.standby_trail_tint_ratio)

    def current_rim_light(self):
        rim = self.config.get("overdrive_rim", {})
        active = bool(self.hud and self.hud.state.overdrive)
        ready = bool(self.hud and self.hud.state.overdrive_ready)
        feedback = getattr(self.hud, "overdrive_feedback", None)
        ratio = feedback.rim_ratio if feedback is not None and feedback.enabled else (
            1 if active else self.overdrive_settings.standby_rim_strength if ready else 0)
        rim = {**rim, "strength": rim.get("strength", 1) * ratio}
        return standby_rim(rim, self.rim_elapsed_seconds, ratio > 0)

    def update_ground_effects(self, delta_seconds, previous_position):
        if delta_seconds <= 0:
            return
        custom = self.current_weapon_motion()
        attacking = self.combat and self.combat.active and custom is None
        if custom and custom.name.startswith(("shotgun_", "tonfa_")):
            custom = None
        playback = self.combat.combo if attacking else self.playback
        mode = ground_effect_mode(self.controller.state,
            attack_index=playback.attack_index if attacking else None,
            waiting=playback.waiting_for_input if attacking else False,
            dash=bool({"left_shift", "right_shift"} & self.keys))
        self.effect_mode = mode
        if mode is None and not self.ground_effects.particles:
            self.ground_effects.update(delta_seconds, center=(0, 0), velocity=(0, 0), offsets={}, active=False,
                material=self.config["ground_effects"]["material"], energy_color="",
                boost_active=self.controller.boost_remaining_seconds > 0)
            return
        clip_name = custom.clip_name if custom else playback.clip_name
        loop = custom.loop if custom else not attacking and playback.motion.endswith("_loop")
        elapsed = custom.elapsed_seconds if custom else playback.elapsed_seconds
        if attacking:
            clip = self.attack_resources[playback.clip_name].clips[playback.clip_name]
            duration = clip.duration_ms / 1000
            elapsed = target_phase(min(1, elapsed / duration), easing=self.config.get("combat", {}).get("easing", "accelerate")) * duration
        elif not loop and custom is None:
            clip = self.clip_resources[playback.clip_name].clips[playback.clip_name]
            elapsed = min(1, elapsed / playback.transition_seconds) * clip.duration_ms / 1000
        motion = clip_name.split("/")[0]
        if self.pose_tracks and motion in self.pose_tracks.tracks:
            offsets = self.pose_tracks.ground_offsets(motion, elapsed, self.style["sprite_scale"])
        else:
            offsets = self.ground_effects.attachment_offsets(clip_name, elapsed, loop=loop,
                                                            scale=self.style["sprite_scale"])
        center = self.projection.project(self.controller.position_m)
        velocity = tuple((a - b) / delta_seconds for a, b in zip(center, previous_position))
        color = self.current_energy_color()
        lower = radians(self.upper_lower_angles()[1])
        foot_facing = (cos(lower), sin(lower)) if self.mesh_data is not None else self.controller.facing
        strength = self.config["ground_effects"]["strength_by_mode"].get(mode, 1)
        effect_opacity = None
        if mode == "dash":
            strength *= self.controller.dash_output
            effect_opacity = strength * self.controller.dash_output
        self.ground_effects.update(delta_seconds, center=center, velocity=velocity, offsets=offsets,
            active=mode is not None, strength=strength,
            material=self.config["ground_effects"]["material"], energy_color=color,
            foot_contact=mode in ("dash", "boost", "dash_attack"),
            foot_facing_x=foot_facing[0],
            boost_active=self.controller.boost_remaining_seconds > 0,
            effect_opacity=effect_opacity,
            reverse_motion=sum(v * f for v, f in zip(self.projection.unproject(velocity), foot_facing)) < 0,
            ground_color=lambda point: self.ground.color_at(point, blend=self.config["ground_effects"]["ground_color_blend"]))

    def bind_hud_world(self):
        if self.hud:
            self.hud.bind_world(self.camera, self.projection, self.controller, self.sword_targets, self.mouse,
                                player_bounds=self.player_world_bounds())

    def bind_hud_player(self):
        self.hud.bind_player(self.camera, self.projection, self.controller, self.mouse,
                             player_bounds=self.player_world_bounds())

    def player_world_bounds(self):
        """그림자·잔상을 제외한 플레이어 표시 영역. 가시성 검사로 GPU 적재를 유발하지 않는다."""
        x, y = self.projection.project(self.controller.position_m)
        if self.mesh_data is not None and self.playback is not None:
            custom = self.current_weapon_motion()
            if self.mesh_data is not None and custom and custom.name in self.mesh_data.combat_motions:
                left, top, width, height = self.mesh_data.combat_motions[custom.name]["bounds"][
                    SCREEN_DIRECTIONS.index(custom.direction)]
                if self.mesh_data.reuse_lower(custom.name, self.controller.state):
                    height = max(height, -top + 9)
                scale = self.style["sprite_scale"]
                return x + left * scale, y + top * scale, width * scale, height * scale
            attacking = self.combat and self.combat.active and custom is None
            playback = custom or (self.combat.combo if attacking else self.playback)
            resource = self.attack_resources.get(playback.clip_name) or self.clip_resources.get(playback.clip_name)
            if resource is None and self.break_assault:
                playback = self.playback
                resource = self.clip_resources[playback.clip_name]
            frames = resource.clips[playback.clip_name].frames
            scale = self.style["sprite_scale"] * self.style.get("atlas_pixel_scale", 1)
            cached = self._clip_bounds_cache
            if cached is not None and cached[0] is frames:
                left, top, right, bottom = cached[1]
            else:
                left = min(-frame.pivot[0] for frame in frames)
                top = min(frame.pivot[1] - frame.rect[3] for frame in frames)
                right = max(frame.rect[2] - frame.pivot[0] for frame in frames)
                bottom = max(frame.pivot[1] for frame in frames)
                self._clip_bounds_cache = (frames, (left, top, right, bottom))
            return x + left * scale, y + top * scale, (right - left) * scale, (bottom - top) * scale
        return x - 38, y - 105, 76, 110

    def sync_overdrive_modifiers(self):
        active = bool(self.hud and self.hud.state.overdrive)
        animation_speed = self.overdrive_settings.animation_speed if active else 1
        self.controller.speed_multiplier = self.overdrive_settings.movement_speed if active else 1
        if self.combat:
            self.combat.speed = self.config.get("combat", {}).get("playback_speed", 1.25) * animation_speed
        if self.sound_player:
            self.sound_player.set_rate_multiplier(self.overdrive_settings.pitch_scale if active else 1)
        return animation_speed

    def frame_counter(self, real_seconds, base_zoom):
        """플레이어와 받아친 적의 사이를 확대해 잡는다."""
        focus = self.projection.project((self.counter_feedback.focus_m.x, self.counter_feedback.focus_m.y))
        self.camera.update(self.projection.project(self.controller.position_m), None, real_seconds,
                           target_zoom=base_zoom * (self.counter_feedback.settings.zoom_multiplier
                                                    if self.effect_preferences.camera_zoom else 1),
                           focus_world=focus, quick_frame=True)

    def frame_assault(self, assault, real_seconds):
        """피니셔 전용 시간표로 잡는다. 결정타 뒤에는 날아가는 대상을 따라간다."""
        rig = self.assault_rig
        if rig is None:
            return
        rig.advance(real_seconds)
        if not self.effect_preferences.camera_zoom:
            rig.punch_amount = 0.
        player = self.projection.project(self.controller.position_m)
        ground = assault.target_ground_m
        target = player if ground is None else self.projection.project((ground.x, ground.y))
        lead = self.projection.project((assault.direction.x, assault.direction.y))
        rig.frame(self.camera, player, target, lead, assault.elapsed_seconds, real_seconds)

    def draw_finisher_effects(self):
        """피니셔 전용 접촉 불꽃, 검광 뒤층, 금속 파편, 검광 앞층. 그리기 코드만 공용 렌더러를 쓴다."""
        effects = self.finisher_effects
        if self.gun_renderer is not None and effects.contact_active:
            self.gun_renderer.draw_contacts(self.camera, effects.contact,
                                            self.renderer.rgba(self.current_energy_color())[:3])
        if not (effects.slashes.items or effects.debris.pieces):
            return
        if self.finisher_slash_renderer is None:
            from ferrial_drive.rendering.pico_finisher_slash import PicoFinisherSlash
            from ferrial_drive.rendering.pico_metal_debris import PicoMetalDebris
            self.finisher_slash_renderer = PicoFinisherSlash(self.renderer)
            self.finisher_debris_renderer = PicoMetalDebris(self.renderer)
        slashes = self.finisher_slash_renderer
        slashes.prepare(self.camera, effects.slashes.items, effects.time_seconds)
        slashes.draw_back()
        self.finisher_debris_renderer.draw(self.camera, effects.debris, effects.time_seconds)
        slashes.draw_front()

    def track_cinematic_blur(self):
        self.cinematic_blur.track(self.camera.position, self.camera.zoom, self.camera.feedback_offset_pixels,
                                  active=bool(self.break_assault or self.casting_ultimate))

    def world_blur_filter(self):
        """연출 중에는 카메라 워킹과 충격파의 블러를, 그 밖에는 이동 블러를 월드에만 건다."""
        if not self.hud or not self.effect_preferences.motion_blur:
            return nullcontext()
        view = self.hud.view
        enabled = not self.paused and self.hud.scene == "combat"
        if enabled and view.config.data["v2"].get("camera_motion_blur", {}).get("enabled", False):
            burst = self.finisher_impact.burst
            request = self.cinematic_blur.request(
                (self.window_size[0] / 2, self.window_size[1] / 2),
                None if burst is None else self.finisher_impact.age_seconds,
                None if burst is None else self.camera.world_to_screen(burst.ground))
            if request is not None:
                displacement, zoom_amount, center = request
                return view.renderer.directional_blur(
                    Rect(0, 0, *self.window_size), displacement, 1.0, self.cinematic_blur.settings.samples,
                    zoom_amount=zoom_amount, zoom_center=center)
        amount = getattr(self, "punch_blur_amount", 0.)
        if enabled and amount > 1e-3 and self.ultimate_impact_frame is None:
            # 카메라 펀치 동안 플레이어를 중심으로 주변이 방사형으로 번진다. 중심 근처는 선명하다.
            center = self.camera.world_to_screen(self.projection.project(self.controller.position_m))
            return view.renderer.directional_blur(Rect(0, 0, *self.window_size), (0, 0), 1.0,
                                                  self.config["combo_feedback"].get("blur_samples", 25),
                                                  zoom_amount=amount, zoom_center=center)
        return view.world_motion_blur(self.camera.velocity_pixels_per_second,
                                      enabled=enabled and self.ultimate_impact_frame is None)

    def finisher_renderer(self):
        if self.finisher_impact_renderer is None:
            from ferrial_drive.rendering.pico_finisher_impact import PicoFinisherImpact
            self.finisher_impact_renderer = PicoFinisherImpact(self.renderer)
        return self.finisher_impact_renderer

    def draw_finisher_impact(self):
        """결정타 강조선은 월드의 모션 블러 밖, HUD 아래에 그린다."""
        if not self.effect_preferences.impact_effects or not self.finisher_impact.active or (self.hud and self.hud.scene != "combat"):
            return
        self.finisher_renderer().draw(self.camera, self.finisher_impact)

    def draw_assault_letterbox(self):
        """HUD 아래, 전투 화면 위의 반투명 영화식 띠."""
        cast = self.break_assault
        if cast is None or self.assault_rig is None or not self.effect_preferences.screen_shade:
            return
        settings = self.assault_rig.settings
        band = self.window_size[1] * settings.letterbox_at(cast.elapsed_seconds, cast.settings.duration_seconds)
        if band >= 1:
            self.finisher_renderer().draw_letterbox(self.window_size, band, settings.letterbox_opacity,
                                                    settings.letterbox_solid_ratio)

    def update_stopped_frame(self, real_seconds):
        """타격 정지 프레임. 전투는 그대로 두고 카메라와 화면 충격만 진행한다."""
        if self.break_assault:
            self.frame_assault(self.break_assault, real_seconds)
        elif self.counter_feedback.framing:
            zoom = self.state_zoom(self.controller.presentation_state)
            self.frame_counter(real_seconds, zoom)
        self.camera_impact.update(real_seconds)
        self.update_combo_punch(real_seconds)
        self.sync_camera_feedback()
        self.track_cinematic_blur()
        self.update_hud(0)

    def start_counter_feedback(self, hit):
        """접촉점의 섬광·불꽃·충격파·화면 흔들림과 타격 정지를 시작한다."""
        settings = self.counter_feedback.settings
        player = Vec2(*self.controller.position_m)
        toward = hit.attack_start - player
        axis_m = toward.normalized(hit.direction * -1)
        self.combat_clock.hold(settings.stop_seconds, settings.slow_seconds, settings.slow_scale,
                               settings.slow_recover_seconds)
        self.counter_feedback.start(player + axis_m * min(toward.length, COUNTER_FOCUS_LIMIT_M))
        origin = Vec2(*self.projection.project(self.controller.position_m))
        reach = Vec2(*self.projection.project((toward.x, toward.y)))
        screen_axis = Vec2(*self.projection.project((axis_m.x, axis_m.y))).normalized(Vec2(1, 0))
        contact = origin + screen_axis * min(COUNTER_CONTACT_PIXELS, reach.length * .5) + Vec2(0, -62)
        self.action_effects.emit("counter", contact, contact + screen_axis)
        end_m = axis_m * settings.capsule_length_m
        side_m = Vec2(-axis_m.y, axis_m.x) * settings.capsule_radius_m
        self.action_effects.emit_counter_wave(
            origin, origin + Vec2(*self.projection.project((end_m.x, end_m.y))),
            Vec2(*self.projection.project((side_m.x, side_m.y))))
        self.hit_shockwaves.emit((contact.x, contact.y), source="sword", direction=(screen_axis.x, screen_axis.y),
                                 color=self.shockwave_color(), energy_level=3)
        self.gun_contact.emit(contact, screen_axis, "metal", seed=self.frame)
        self.gun_contact.emit(contact, screen_axis * -1, "metal", seed=self.frame + 1)
        self.camera_impact.trigger(("counter", self.frame), (screen_axis.x, screen_axis.y),
                                   amplitude_pixels=settings.shake_pixels)

    def update_hud(self, delta_seconds, *, targets_current=False):
        if self.hud:
            if targets_current:
                self.bind_hud_player()
            else:
                self.bind_hud_world()
            self.sync_ultimate_hud()
            self.hud.update(self.controller, delta_seconds, paused=self.paused,
                            interpolation=bool(self.interpolation_enabled and self.player_mesh),
                            attack=self.combat.combo if self.combat and self.combat.active else None,
                            training_hits=sum(self.target_hits.values()))
            self.sync_lock_on_sound()
            if self.swap_actions:
                self.hud.state = replace(self.hud.state, back_weapon_cooldown_seconds=self.swap_actions.missile_cooldown,
                                         back_weapon_cooldown_duration_seconds=self.swap_actions.settings["missile_cooldown_seconds"],
                                         counter_cooldown_seconds=self.swap_actions.cooldown,
                                         counter_cooldown_duration_seconds=self.swap_actions.settings["counter_cooldown_seconds"])
            self.energy_level = self.hud.state.energy_level
            if not self.paused and not self.hud.blocking:
                self.advance_guard(delta_seconds)
            self.sync_guard_status()
            if not (self.hud.state.overdrive or self.hud.state.overdrive_ready
                    or self.hud.overdrive_feedback.rim_ratio > 0):
                self.rim_elapsed_seconds = 0
            elif not self.paused and not self.hud.blocking:
                self.rim_elapsed_seconds += delta_seconds
        self.sync_overdrive_modifiers()

    def sync_lock_on_sound(self):
        if not self.hud:
            return
        target_id = self.hud.selected_target_id
        if target_id == self.last_lock_sound_target_id:
            return
        self.last_lock_sound_target_id = target_id
        if (target_id is not None and self.sound_player and not self.paused
                and not self.hud.blocking and self.hud.scene == "combat"):
            self.sound_player.play("lock_on")

    def draw_demo(self, x, y):
        selection = self.current_weapon_motion()
        gun_point = sweep = None
        if selection and selection.name.startswith("gun_"):
            muzzle = self.muzzle_position(selection, Vec2(*self.projection.project(self.controller.position_m)))
            gun_point = self.camera.world_to_screen((muzzle.x, muzzle.y))
        elif self.combat and self.combat.active:
            clip = self.combat.combo.clips[self.combat.combo.clip_name]
            sweep = target_phase(self.combat.combo.elapsed_seconds / (clip.duration_ms / 1000),
                                 easing=self.config.get("combat", {}).get("easing", "accelerate"))
        draw_demo_mech(self.renderer, x, y, self.camera.zoom, self.current_energy_color(), self.controller.facing,
                       gun_point=gun_point, sweep_phase=sweep)

    def draw_targets(self):
        enemies = self.hud.enemies if self.hud else {}
        draw_training_targets(self.renderer, self.camera, self.sword_targets, flash=self.target_flash,
                              hits=self.target_hits,
                              defeated=lambda key: key in enemies and enemies[key]["health"].current <= 0)

    def draw_movement_effects(self, direction, *, foreground=False):
        if self.ground_effect_renderer:
            airborne = ()
            if foreground and self.missile_flight is not None:
                self.missile_flight.draw_smoke(self.missile_effect_renderer, self.camera)
                if self.swap_actions.missiles:
                    airborne = self.missile_flight.flames()
            self.ground_effect_renderer.draw(self.ground_effects, self.camera, foreground=foreground,
                                             trail_in_front=trail_in_front(direction), airborne_particles=airborne)

    def ultimate_player_filter(self):
        cast = self.ultimate.cast if self.casting_ultimate else None
        if (not self.effect_preferences.motion_blur
                or not cast or not cast.attack.travel_m or not 0 < cast.action_progress < 1):
            return None
        return self.ultimate_visuals.player_filter(cast, getattr(self.renderer, "directional_blur", None),
                                                   self.camera, self.player_world_bounds(),
                                                   self.controller.speed_mps)

    def mesh_motion_pose(self, weapon_motion):
        if self.break_assault:
            cast = self.break_assault
            yaw = degrees(atan2(cast.direction.y, cast.direction.x))
            return cast.motion, cast.elapsed_seconds, False, (yaw, yaw), None
        attacking = self.combat and self.combat.active and weapon_motion is None
        playback = weapon_motion or (self.combat.combo if attacking else self.playback)
        name = playback.clip_name.split("/")[0]
        elapsed = playback.elapsed_seconds
        loop = False
        angles = self.part_render_angles(name)
        lower = None
        if weapon_motion:
            loop = weapon_motion.loop
            if self.casting_ultimate:
                direction = self.ultimate.cast.direction
                yaw = degrees(atan2(direction.y, direction.x))
                angles = yaw, yaw
            elif name.startswith("tonfa_") and self.tonfa and self.tonfa.active and not self.tonfa.combo.waiting_for_input:
                direction = self.tonfa.direction
                angles = degrees(atan2(direction.y, direction.x)), angles[1]
            if name in self.mesh_data.combat_motions and not self.mesh_data.reuse_lower(name, self.controller.state):
                angles = angles[0], angles[0]
            if self.mesh_data.reuse_lower(name, self.controller.state):
                movement = self.playback
                lower = movement.motion, movement.elapsed_seconds, movement.motion.endswith("_loop")
        elif attacking:
            duration = playback.clips[playback.clip_name].duration_ms / 1000
            elapsed = 0 if playback.waiting_for_input else duration * target_phase(
                min(1, elapsed / duration), easing=self.config["combat"].get("easing", "accelerate"))
        else:
            loop = playback.motion.endswith("_loop")
            if not loop:
                duration = playback.clips[playback.clip_name].duration_ms / 1000
                elapsed = duration * min(1, elapsed / playback.transition_seconds)
        if not self.interpolation_enabled:
            elapsed = floor(elapsed * 24 + 1e-8) / 24
        return name, elapsed, loop, self.mesh_angles(angles), lower

    def draw_mesh_echoes(self, scale, color):
        paint_sword_echoes(self.player_mesh, self.sword_effects, self.combat.combo.clips,
                           self.config["combat"].get("easing", "accelerate"), self.camera, self.projection,
                           scale, color, back=self.swap_actions.back.phase if self.swap_actions else None,
                           groups=self.player_mesh_groups)

    def draw_mesh_player(self, weapon_motion, x, y, scale):
        fade = self.action_fade_opacity()
        if fade > 0:
            self.renderer.rect(Rect(0, 0, *self.window_size), "#000000", fade)
        color = (mesh_color(self.current_energy_color()) if self.style.get("energy_mask_enabled", True)
                 else (1., 1., 1.))
        if self.sword_effects:
            if self.effect_preferences.motion_blur:
                self.draw_mesh_echoes(scale, color)
            self.draw_sword_motion_effects()
        mesh = self.player_mesh
        name, seconds, loop, angles, lower = self.mesh_motion_pose(weapon_motion)
        held = self.mesh_held_bones(name)
        sampler = self.pose_sampler
        matrices = (sampler.matrices(name, seconds, loop, *angles, lower=lower, upper_held=held, display=True)
                    if sampler is not None and sampler.has_motion(name) else None)
        # 모션 블러가 샘플러 캐시를 덮어쓰므로 총구 화염이 읽을 표시 자세를 따로 남긴다.
        self.drawn_player_pose = None if matrices is None else (name, matrices.copy())
        draws = mesh.body(name, seconds, loop, angles, second_loadout=self.second_loadout, lower=lower,
                          upper_held=held, back=self.swap_actions.back.phase if self.swap_actions else None,
                          group_visibility=self.player_mesh_groups, matrices=matrices,
                          attachment_offset=sampler.attachment_offset if matrices is not None else None)
        if self.show_shadow:
            mesh.draw_shadow(draws, x, y, scale, self.style["shadow_opacity"],
                             self.style.get("shadow_softness_pixels", 5))
        else:
            mesh.shadowed = None
        direction = direction_name((cos(radians(angles[1])), sin(radians(angles[1]))))
        self.draw_movement_effects(direction)
        self.draw_arm_motion_blur(name, seconds, loop, angles, lower, held, x, y, scale, color)
        with (self.ultimate_player_filter() or self.spin_stretch_filter() or self.movement_stretch_filter()
              or nullcontext()):
            self.player_mesh.paint(draws, x, y, scale, energy_color=color,
                                   rim=self.current_rim_light(), fade=self.weapon_fade(),
                                   muzzle_light=self.muzzle_body_light(color))
            self.draw_arm_motion_blur(name, seconds, loop, angles, lower, held, x, y, scale, color, over_body=True)
        self.draw_sword_smear()
        self.draw_movement_effects(direction, foreground=True)
        self.draw_fallback_tonfa_ribbon(x, y, scale)
        if self.trace and self.trace[-1]["frame"] == self.frame:
            self.trace[-1].update(player_mesh_motion=name, part_lighting="mesh", part_seconds=seconds,
                                  part_angles_degrees=angles)
        return angles[0]

    def blur_samples(self, settings, name, seconds, loop, angles, lower, held, label):
        """셔터 구간 안의 직전 자세들을 최근 것부터 돌려준다."""
        count, shutter = settings["samples"], settings["shutter_seconds"]
        if type(count) is not int or count < 1 or not shutter > 0:
            raise ValueError(f"{label} 모션 블러는 1 이상의 정수 표본과 양수 셔터 시간이 필요하다.")
        poses = []
        for index in range(1, count + 1):
            moment = seconds - shutter * index / count
            if moment < 0 and not loop:
                break
            poses.append(self.pose_sampler.matrices(name, moment, loop, *angles, lower=lower, upper_held=held).copy())
        return poses, shutter / count

    @staticmethod
    def blur_strength(value, low, high):
        return min(1., max(0., (value - low) / (high - low)))

    def draw_arm_motion_blur(self, name, seconds, loop, angles, lower, held, x, y, scale, color, *, over_body=False):
        """직전 셔터 구간의 자세를 겹쳐 그린다. 몸이 빠르게 돌면 전신, 아니면 휘두르는 팔과 검만 그린다.

        설정의 over_body가 참인 블러는 몸 위(over_body=True 호출)에, 아니면 몸 아래에 그린다."""
        config = self.config["upper_lower"]
        sampler, mesh = self.pose_sampler, self.player_mesh
        if (sampler is None or mesh is None or not self.effect_preferences.motion_blur
                or not sampler.has_motion(name)):
            return
        from ferrial_drive.rendering.pico_runtime_mesh import VISIBILITY_GROUPS

        current = sampler.matrices(name, seconds, loop, *angles, lower=lower, upper_held=held).copy()
        chosen = None
        if not over_body:
            self.spin_blur_strength = 0.
        spin = config.get("spin_motion_blur")
        if spin and spin.get("enabled", True):
            poses, step = self.blur_samples(spin, name, seconds, loop, angles, lower, held, "회전")
            if poses:
                pelvis = sampler.skeleton.indices["pelvis"]
                yaw = lambda m: degrees(atan2(m[pelvis, 2, 0], m[pelvis, 0, 0]))
                turn = abs((yaw(current) - yaw(poses[0]) + 180) % 360 - 180) / step
                strength = self.blur_strength(turn, spin["min_degrees_per_second"], spin["full_degrees_per_second"])
                if strength > 0:
                    # 회전 중에는 몸 전체를 겹친다. 무장 표시 상태는 본 그림과 같다.
                    chosen = spin, poses, strength, self.player_mesh_groups
                    if not over_body:
                        self.spin_blur_strength = strength
        arm = config.get("arm_motion_blur")
        if chosen is None and arm and arm.get("enabled", True):
            poses, step = self.blur_samples(arm, name, seconds, loop, angles, lower, held, "팔")
            if poses:
                hand = sampler.skeleton.indices["hand_r"]
                speed = dist(current[hand, :3, 3].tolist(), poses[0][hand, :3, 3].tolist()) / step
                strength = self.blur_strength(speed, arm["min_hand_speed_mps"], arm["full_hand_speed_mps"])
                if strength > 0:
                    chosen = arm, poses, strength, {group: group in ("arm_r", "arm_l", "sword") for group in VISIBILITY_GROUPS}
        if chosen is None:
            return
        settings, poses, strength, visible = chosen
        if bool(settings.get("over_body", False)) != over_body:
            return
        back = self.swap_actions.back.phase if self.swap_actions else None
        saved = mesh.joint_positions
        try:
            # 오래된 자세부터 옅게 그려 현재 자세 쪽으로 진해지게 한다.
            for order, matrices in enumerate(reversed(poses), start=1):
                draws = mesh.body(name, seconds, loop, angles, lower=lower, upper_held=held, back=back,
                                  second_loadout=self.second_loadout, group_visibility=visible, matrices=matrices)
                mesh.paint(draws, x, y, scale, energy_color=color,
                           opacity=settings["opacity"] * strength * order / len(poses))
        finally:
            mesh.joint_positions = saved

    def spin_stretch_filter(self):
        """빠르게 도는 동안 기체를 타격 진행 반대 방향으로 끌어 늘어뜨린다. 조건이 아니면 None."""
        settings = (self.config["upper_lower"].get("spin_motion_blur") or {}).get("stretch")
        strength = getattr(self, "spin_blur_strength", 0.)
        blur = getattr(self.renderer, "directional_blur", None)
        if not settings or strength <= 0 or blur is None or not self.effect_preferences.motion_blur:
            return None
        direction = self.combat.strike_direction if self.combat and self.combat.active else self.controller.facing
        dx, dy = self.projection.project(direction)
        axis = hypot(dx, dy)
        if axis < 1e-6:
            return None
        zoom = self.camera.zoom
        length = settings["max_length_pixels"] * strength * zoom
        left, top, width, height = self.player_world_bounds()
        x, y = self.camera.world_to_screen((left, top))
        # 끌려 나간 꼬리가 잘리지 않도록 끄는 길이만큼 영역을 넓힌다.
        bounds = Rect(x - length, y - length, width * zoom + 2 * length, height * zoom + 2 * length)
        return blur(bounds, (-dx / axis * length, -dy / axis * length), settings["strength"], settings["samples"],
                    forward_bias=1, warp_amount=settings.get("warp_amount", 0))

    def movement_stretch_filter(self):
        """대시·부스트의 실제 속도에 비례해 기체를 진행 반대 방향으로 끌어 늘어뜨린다. 조건이 아니면 None."""
        settings = self.config["upper_lower"].get("movement_motion_blur")
        blur = getattr(self.renderer, "directional_blur", None)
        if (not settings or not settings.get("enabled", True) or blur is None or self.paused
                or not self.effect_preferences.motion_blur):
            return None
        strength = self.blur_strength(self.controller.speed_mps, settings["min_speed_mps"], settings["full_speed_mps"])
        dx, dy = self.movement_blur_direction
        axis = hypot(dx, dy)
        if strength <= 0 or axis < 1e-6:
            return None
        length = settings["max_length_pixels"] * strength * self.camera.zoom
        left, top, width, height = self.player_world_bounds()
        x, y = self.camera.world_to_screen((left, top))
        zoom = self.camera.zoom
        # 끌려 나간 꼬리가 잘리지 않도록 끄는 길이만큼 영역을 넓힌다.
        bounds = Rect(x - length, y - length, width * zoom + 2 * length, height * zoom + 2 * length)
        return blur(bounds, (-dx / axis * length, -dy / axis * length), settings["strength"], settings["samples"],
                    forward_bias=1, warp_amount=settings.get("warp_amount", 0))

    def draw_sword_smear(self):
        """이번 프레임과 직전 프레임에 칼날이 쓸고 간 면을 밝은 덩어리로 몸 위에 그린다."""
        settings = self.sword_smear_settings
        if settings is None or not self.sword_effects or not self.effect_preferences.sword_trail:
            return
        from ferrial_drive.combat.sword_smear import frame_sweep, smear_triangles

        (frame, current), previous = self.smear_frames
        if frame != self.frame:
            level = self.hud.state.energy_level if self.hud else self.energy_level
            reach = self.sword_effects.profiles[level - 1]["reach_scale"]
            previous, current = current, frame_sweep(self.sword_effects.hit_sections, length_scale=1 / reach)
            self.smear_frames = (self.frame, current), previous
        to_screen = lambda point: self.camera.world_to_screen((point.x, point.y))
        triangles = smear_triangles(previous, settings, scale=settings.previous_opacity, to_screen=to_screen)
        triangles += smear_triangles(current, settings, to_screen=to_screen)
        if triangles:
            self.renderer.triangles(triangles)

    def draw_sword_motion_effects(self):
        if not self.effect_preferences.sword_trail:
            return
        self.sword_renderer.draw_trail(self.sword_effects, self.camera, "#9DDFEA")
        self.sword_renderer.draw_body_wind(self.sword_effects, self.camera,
            ground_color=(lambda point: self.ground.color_at(point, blend=1)) if self.ground.colors else None)

    def draw_guard_field(self):
        if self.guard_field_renderer is None or not self.guard_field.active:
            return
        settings = self.guard_field.settings
        _, top, _, height = self.player_world_bounds()
        x, _ = self.projection.project(self.controller.position_m)
        self.guard_field_renderer.draw(self.camera, self.guard_field, (x, top + height * settings.center_height_ratio),
                                       height * settings.radius_height_ratio, density=self.action_effects.density)

    def draw_world(self):
        r, c = self.renderer, self.controller
        zoom = self.camera.zoom
        sprite_scale = self.style["sprite_scale"] * zoom
        self.ground.draw(self.camera, self.window_size, c.settings.map_size_m, grid=self.grid)
        self.draw_muzzle_ground_light()
        x, y = self.camera.world_to_screen(self.projection.project(c.position_m))
        if self.player_mesh is not None:
            self.draw_targets()
            yaw = self.draw_mesh_player(self.current_weapon_motion(), x, y, sprite_scale)
        else:
            self.draw_targets()
            fade = self.action_fade_opacity()
            if fade > 0:
                self.renderer.rect(Rect(0, 0, *self.window_size), "#000000", fade)
            if self.sword_effects:
                self.draw_sword_motion_effects()
            self.draw_demo(x, y)
            yaw = self.upper_lower_angles()[0]
        self.draw_world_effects(x, y, sprite_scale, yaw)
        if self.stage:
            self.stage.draw_front(self.camera, self.window_size)
        return x, y

    def draw_world_effects(self, x, y, sprite_scale, yaw):
        r, c = self.renderer, self.controller
        zoom = self.camera.zoom
        self.action_effects.draw(r, self.camera)
        self.draw_ultimate_effects(yaw, sprite_scale)
        self.draw_missiles()
        if self.casting_ultimate and not self.ultimate.cast.attack.travel_m and self.ultimate.cast.spark_visible:
            _, top, _, height_world = self.player_world_bounds()
            _, eye_y = self.camera.world_to_screen((self.projection.project(c.position_m)[0], top + height_world * .15))
            self.action_effects.spark(r, x, eye_y, 27 * zoom, 1, "#EDF9FF")
        self.draw_guard_field()
        if self.hit_shockwaves.waves or self.hit_shockwaves.particles:
            if self.shockwave_renderer is None:
                from ferrial_drive.rendering.pico_hit_shockwaves import PicoHitShockwaves
                self.shockwave_renderer = PicoHitShockwaves(self.renderer)
            self.shockwave_renderer.draw(self.camera, self.hit_shockwaves)
        if self.weapons_enabled and self.gun_renderer is not None:
            self.gun_renderer.draw(self.camera, self.guns,
                                   flashes=None if self.casting_ultimate else self.muzzle_flashes,
                                   anchor=self.muzzle_anchor, density=self.action_effects.density,
                                   color=self.current_energy_color(), contact=self.gun_contact,
                                   energy_level=self.energy_level)
        elif self.gun_renderer is not None and self.gun_contact.melee_impacts:
            self.gun_renderer.draw_contacts(self.camera, self.gun_contact, r.rgba(self.current_energy_color())[:3])
        if self.gun_renderer is not None and self.gun_hit_reactions.active:
            self.gun_renderer.hit_reactions.draw(self.camera, self.gun_hit_reactions,
                                                 r.rgba(self.current_energy_color())[:3],
                                                 overdrive=bool(self.hud and self.hud.state.overdrive))
        if self.gun_renderer is not None:
            for reactions in self.player_hit_reactions.kinds.values():
                if reactions.active:
                    self.gun_renderer.hit_reactions.draw(self.camera, reactions,
                                                         r.rgba(self.current_energy_color())[:3])
        if self.shockwave_renderer and (self.hit_shockwaves.debris.pieces or self.hit_shockwaves.sword_bursts.items):
            self.shockwave_renderer.draw_overlay(self.camera, self.hit_shockwaves)
        self.draw_finisher_effects()
        if self.sword_effects and self.effect_preferences.impact_effects:
            self.sword_renderer.draw_contacts(self.sword_effects, self.camera, self.shockwave_color())
    def draw(self):
        start = perf_counter() if self.report_path else None
        preview_due = self.preview_frame_path and perf_counter() >= self.next_preview_frame
        if self.hud and self.overdrive_screen is None:
            from ferrial_drive.rendering.pico_overdrive_feedback import PicoOverdriveFeedback
            self.overdrive_screen = PicoOverdriveFeedback(self.renderer)
            if self.hud.overdrive_feedback.enabled:
                self.overdrive_screen.prepare(self.renderer.draw_transform()[2])
        screen_filter = (self.overdrive_screen.frame(self.hud.overdrive_feedback,
                            enabled=self.effect_preferences.overdrive_screen and not self.paused and not self.hud.blocking
                            and self.hud.scene == "combat" and not self.encounter_finished())
                         if self.hud else nullcontext())
        with screen_filter:
            x, y, preview_renderer = self.draw_scene(preview_due=preview_due)
        flash = (max(self.ultimate_screen_flash_opacity(), self.counter_feedback.flash_opacity)
                 * (self.effect_preferences.screen_flash_percent / 100))
        if flash > 0:
            self.renderer.rect(Rect(0, 0, *self.window_size), "#FFFFFF", flash)
        if start is not None:
            self.frame_times.append(perf_counter() - start)
            if len(self.frame_times) > 3600:
                self.frame_times.pop(0)
        self.capture_draw(preview_due, x, y, preview_renderer)

    def draw_world_overlays(self):
        """월드 블러·AA 밖에서 그릴 월드 좌표 표시. 기본은 없다."""

    def draw_scene(self, *, preview_due=False):
        width, height = self.window_size
        preview_renderer = None
        world_filter = self.world_blur_filter()
        world_aa = (self.world_smaa.frame(self.renderer)
                    if self.world_smaa is not None and self.game_settings.upscale_aa == "smaa" else nullcontext())
        with world_aa, world_filter:
            x, y = self.draw_world()
        self.draw_world_overlays()
        if (self.effect_preferences.screen_shade and not self.paused
                and (self.hud is None or self.hud.scene == "combat")):
            self.movement_vignette.draw(self.renderer)
            self.speed_lines.draw(self.renderer)
        self.draw_finisher_impact()
        self.draw_assault_letterbox()
        if self.hud:
            if self.shockwave_renderer and self.hud.collecting_orbs and self.hud.scene == "combat":
                self.shockwave_renderer.energy_particles.draw_collecting(self.camera, self.hud.collecting_orbs)
            self.hud.crosshair = self.crosshair_state()
            if preview_due:
                from ferrial_drive.diagnostics.theme_preview import ThemePreviewRenderer
                view = self.hud.view
                original = view.renderer
                preview_renderer = ThemePreviewRenderer(original)
                view.renderer, view.theme_preview_active = preview_renderer, True
                try:
                    self.hud.draw(self.mouse, (x, y))
                finally:
                    view.renderer, view.theme_preview_active = original, False
            else:
                self.hud.draw(self.mouse, (x, y))
        elif self.paused:
            self.renderer.rect(Rect(0, 0, width, height), "#0A1016", 0.5)
            self.renderer.text("일시정지 · Esc 재개", width / 2, height / 2, "body", "#FFFFFF", align="center")
        return x, y, preview_renderer

    def capture_draw(self, preview_due, x, y, preview_renderer):
        width, height = self.window_size
        if self.capture_path and self.frame >= self.capture_frame:
            self.capture(self.capture_path)
            self.capture_path = None
        if self.pending_capture:
            self.capture(self.pending_capture)
            self.pending_capture = None
        if preview_due:
            self.next_preview_frame = perf_counter() + .2
            temporary = self.preview_frame_path.with_name(self.preview_frame_path.stem + ".writing.png")
            self.capture(temporary)
            try:
                temporary.replace(self.preview_frame_path)
                metadata = {"image_signature": self.preview_frame_path.stat().st_mtime_ns,
                            "size": list(self.window_size), "scene": self.hud.scene if self.hud else "combat",
                            "paused": self.paused,
                            "regions": preview_renderer.export() if self.hud else []}
                metadata_path = self.preview_frame_path.with_suffix(".json")
                metadata_temporary = metadata_path.with_suffix(".tmp")
                metadata_temporary.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
                metadata_temporary.replace(metadata_path)
            except PermissionError:
                pass
        if getattr(self, "live_stream", None):
            self.live_stream.submit(self.window_size)
        if self.record_directory and self.frame % self.record_step == 0:
            area = self.pico.SDL_Rect(max(0, min(width - 440, round(x) - 220)),
                                      max(0, min(height - 340, round(y) - 260)), 440, 340)
            self.capture(self.record_directory / f"{self.frame:05d}.png", area=area)

    def apply_preview_control(self):
        """외부 테마 편집기의 제한된 시연 상태 요청만 처리한다."""
        if self.preview_control_path is None or self.hud is None:
            return
        try:
            signature = self.preview_control_path.stat().st_mtime_ns
            if signature == self.preview_control_signature:
                return
            request = json.loads(self.preview_control_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.preview_control_signature = signature
        if not isinstance(request, dict):
            return
        if request.get("scene") in ("menu", "combat"):
            self.paused = False
            self.hud.scene = request["scene"]
        if type(request.get("paused")) is bool:
            self.paused = request["paused"]
        action = request.get("action")
        if action == "reset":
            self.reset()
        elif action in ("damage_target", "damage_player", "overdrive", "activate_overdrive", "swap", "loadout", "dialogue", "absorb", "ultimate", "energy_up", "energy_down"):
            self.perform_hud_action(action)

    def capture(self, path, area=None, *, output_size=None):
        p = self.pico
        surface = p.SDL_CreateRGBSurfaceWithFormat(0, *self.window_size, 32, p.SDL_PIXELFORMAT_RGBA32)
        cropped = None
        if not surface:
            raise RuntimeError("화면 저장 표면 생성 실패")
        try:
            p.SDL_RenderFlush(p.renderer)
            if p.SDL_RenderReadPixels(p.renderer, None, p.SDL_PIXELFORMAT_RGBA32,
                                     surface.contents.pixels, surface.contents.pitch) != 0:
                raise RuntimeError("화면 픽셀 읽기 실패")
            if area is not None:
                if area.x < 0 or area.y < 0 or area.w <= 0 or area.h <= 0 or (
                        area.x + area.w > self.window_size[0] or area.y + area.h > self.window_size[1]):
                    raise ValueError("캡처 영역은 창 내부의 양수 크기여야 한다.")
                cropped = p.SDL_CreateRGBSurfaceWithFormat(0, area.w, area.h, 32, p.SDL_PIXELFORMAT_RGBA32)
                if not cropped:
                    raise RuntimeError("부분 캡처 표면 생성 실패")
                for row in range(area.h):
                    memmove(cropped.contents.pixels + row * cropped.contents.pitch,
                            surface.contents.pixels + (area.y + row) * surface.contents.pitch + area.x * 4,
                            area.w * 4)
            elif output_size is not None:
                cropped = p.SDL_CreateRGBSurfaceWithFormat(0, *output_size, 32, p.SDL_PIXELFORMAT_RGBA32)
                if not cropped or p.SDL_BlitScaled(surface, None, cropped, None) != 0:
                    raise RuntimeError("미리보기 축소 실패")
            path.parent.mkdir(parents=True, exist_ok=True)
            if p.IMG_SavePNG(cropped if cropped is not None else surface, str(path).encode("utf-8")) != 0:
                raise RuntimeError("화면 PNG 저장 실패")
        finally:
            if cropped is not None:
                p.SDL_FreeSurface(cropped)
            p.SDL_FreeSurface(surface)

    def wants_mouse_capture(self):
        """직접 조작하는 교전이 진행 중일 때만 커서를 창 안에 가둔다."""
        if self.script or self.preview_hidden or self.preview_control_path or self.stream_paths:
            return False
        if self.paused or (self.hud and self.hud.blocking):
            return False
        return not self.encounter_finished()

    def set_mouse_capture(self, captured):
        # 조준이 창 좌표를 쓰므로 상대 마우스 모드가 아니라 창 가두기를 쓴다.
        if captured == self.mouse_captured:
            return
        p = self.pico
        p.SDL_SetWindowGrab(p.window, p.SDL_TRUE if captured else p.SDL_FALSE)
        # HUD가 없으면 크로스헤어도 없으므로 OS 커서를 남긴다.
        p.SDL_ShowCursor(p.SDL_DISABLE if captured and self.hud else p.SDL_ENABLE)
        self.mouse_captured = captured

    def after_present(self):
        # 장면에 따라 update·draw가 생략되므로 매 프레임 거치는 지점에서 맞춘다.
        self.set_mouse_capture(self.wants_mouse_capture())

    def exit(self):
        self.set_mouse_capture(False)
        resources = (self.player_mesh,self.ultimate_effects, self.missile_effect_renderer, self.shockwave_renderer,
                     getattr(self, "guard_field_renderer", None),
                     getattr(self, "movement_vignette", None),
                     self.overdrive_screen, self.world_smaa, self.sound_player, self.gun_renderer, self.sword_renderer,
                     self.ground_effect_renderer, self.ground, self.hud or self.renderer)
        with ExitStack() as cleanup:
            if getattr(self, "live_stream", None):
                cleanup.callback(self.live_stream.close)
            if self.profile_path:
                cleanup.callback(self.timings.write_json, self.profile_path)
            for resource in reversed(resources):
                if resource is not None:
                    cleanup.callback(resource.close)
            if self.report_path and self.playback:
                self.report_path.parent.mkdir(parents=True, exist_ok=True)
                info = self.pico.SDL_RendererInfo()
                self.pico.SDL_GetRendererInfo(self.pico.renderer, byref(info))
                self.report_path.write_text(json.dumps({"renderer": info.name.decode(), "frames": self.frame,
                "movement": self.config["movement"],
                "draw_cpu_mean_ms": sum(self.frame_times) / max(1, len(self.frame_times)) * 1000,
                "draw_cpu_max_ms": max(self.frame_times, default=0) * 1000,
                "asset_bytes": 0,
                "player_pipeline": self.player_pipeline,
                "player_mesh": self.player_mesh.report() if self.player_mesh else None,
                "upper_lower": self.config.get("upper_lower"),
                "texture_quality": self.game_settings.texture_quality,
                "shadow_scale": self.game_settings.shadow_scale,
                "upscale_aa": self.game_settings.upscale_aa,
                "sword_effects": self.config.get("sword_effects"), "target_hits": self.target_hits,
                "camera_impact": self.config.get("camera_impact", {}),
                "loading": self.loading_trace,
                "audio": {"volume": self.sound_player.volume,
                          "play_counts": self.sound_player.play_counts,
                          "layer_counts": self.sound_player.layer_counts,
                          "dropped_layers": self.sound_player.dropped_layers,
                          "start_max_ms": self.sound_player.start_max_ms,
                          "disabled_reason": self.sound_player.disabled_reason} if self.sound_player else None,
                    "trace": self.trace}, ensure_ascii=False, indent=2), encoding="utf-8")
