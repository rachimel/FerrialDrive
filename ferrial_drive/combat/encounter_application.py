"""기존 이동 훈련장에 다수 적 교전과 실제 HP를 연결한다."""

from contextlib import contextmanager
from functools import partial
from dataclasses import replace
import json
from math import atan2, cos, hypot, isfinite, pi, radians, sin
from pathlib import Path

from .assault_camera import AssaultCameraRig
from .break_assault import BreakAssaultCast, BreakAssaultSettings, KATANA_MOTION, SHOTGUN_MOTION
from .enemy_encounter import BreakSettings, EnemyEncounter, crowd_spawns
from .enemy_sprites import load_enemy_part_sprites, load_enemy_sprites
from .encounter_view import EncounterView
from .geometry import Vec2, segment_circle
from .kill_effects import KillEffects, choose_style
from .movement_application import MovementApplication
from .session_gc import CombatCollection
from .sword_effects import SwordTarget
from ferrial_drive.json_io import read_json
from ferrial_drive.rendering.enemy_crowd_atlas import EnemyCrowdAtlas
from ferrial_drive.rendering.part_atlas_residency import AtlasFrameBudget
from ferrial_drive.ui.loading import LoadingScreen
from ferrial_drive.ui.state import Health


ENEMY_BODY_EXTENTS = {"small": (27, 27), "medium": (30, 19), "humanoid": (38, 47), "drone": (44, 30)}


# 셰이더 묶음 준비가 쓰는 로딩 막대의 앞부분이다. 다음 단계인 화면 준비(0.03)보다 앞선다.
SHADER_PROGRESS_END = 0.029


class EncounterTarget:
    """한 적의 전투·HUD 공유 좌표. 외부에 보관할 판정 시점의 값은 snapshot으로 읽는다."""

    __slots__ = ("target_id", "eid", "radius_pixels", "position_m", "center_xy", "_center", "_snapshot",
                 "profile", "geometry")
    material = "metal"

    def __init__(self, target_id, eid):
        self.target_id, self.eid = target_id, eid
        self.position_m = self.center_xy = self.radius_pixels = None
        self._center = self._snapshot = None
        self.profile = self.geometry = None

    def place(self, position, center, radius):
        if not (isfinite(position[0]) and isfinite(position[1])):
            raise ValueError("표적의 지면 위치는 유한한 2차원 미터 좌표여야 한다.")
        self.position_m, self.center_xy, self.radius_pixels = position, center, radius
        self._center = self._snapshot = None

    @property
    def center(self):
        if self._center is None:
            self._center = Vec2(*self.center_xy)
        return self._center

    def snapshot(self):
        if self._snapshot is None:
            self._snapshot = SwordTarget(self.target_id, self.center, self.radius_pixels, self.material,
                                         self.position_m, self.eid)
        return self._snapshot


class MissileTargetPositions:
    """유도 중에는 추적 대상만 읽고 발사·재탐색·폭발 때만 생존 좌표를 순회한다."""

    def __init__(self, targets, entries):
        self.targets, self.entries = targets, entries

    def get(self, target_id):
        target = self.targets.get(target_id)
        if target is not None and self.entries[target_id]["health"].current > 0:
            return Vec2(*target.position_m)
        return None

    def items(self):
        return ((key, Vec2(*target.position_m)) for key, target in self.targets.items()
                if self.entries[key]["health"].current > 0)


ASSAULT_FLASH_OPACITY = .22
# Break Assault 약타 전용 타격층 음량: 첫 타 0.65에서 타마다 0.15씩 키운다.
ASSAULT_HIT_GAIN_START = .65
ASSAULT_HIT_GAIN_STEP = .15
# Break Assault 중 기본 검 피격음 음량(약타, 결정타). 전용 타격층과 합쳐 클리핑을 막는다.
ASSAULT_BASE_IMPACT_GAIN = (.8, .6)
# 카타나 피니셔의 타격별 검 충격파: (베임선 화면 각도(도), 베임선이 밀림 방향 기준인지, 강타, 크기 배율)
# 피니셔는 전용 검광(finisher_effects)을 쓰며 모두 틈과 직각 파열이 없는 쓸기 모양이다. 옆으로 벌어지는 틈이 밀고 나가는 흐름을 끊기 때문이다.
# 어깨 돌입과 꿰뚫기는 밀림 방향, 올려베기는 비스듬히, 결정타 횡베기는 화면의 수평선을 따른다. 화면 각도는 오른쪽이 0이고 아래가 양수다.
ASSAULT_SLASHES = ((0, True, False, 1.), (-62, False, False, 1.25), (0, True, True, 1.05), (-6, False, True, 1.3))
# 밀려나는 동안 먼지를 남기는 간격
ASSAULT_DUST_SPACING_M = 2.8
# 시전할 때 직선 경로의 지형을 확인하는 간격과, 벽에 밀린 것으로 보는 어긋남
ASSAULT_PATH_STEP_M = .5
ASSAULT_PATH_TOLERANCE_M = .02
MELEE_CUE_SOUND_RATE = 1.9
MELEE_CUE_AUDIBLE_MARGIN_M = 15


class EncounterApplication(MovementApplication):
    def __init__(self, config_path, *, encounter_path, enemy_count=None, enemy_spacing_m=12,
                 crowd_atlas_enabled=True, player_hp=None, enable_break_assault=False, practice_shotgun=False,
                 map_encounter=None, **options):
        self.initial_player_health = Health(player_hp, player_hp) if player_hp is not None else None
        self.practice_shotgun = practice_shotgun
        super().__init__(config_path, **options)
        # 플레이어 메시 교체 뒤 적 자원을 같은 저장 트랜잭션에서 바꾼다.
        self.settings_session.add_reloader(self._enemy_assets_reloader)
        assault_config = self.config.get("break_assault")
        if enable_break_assault and not self.demo and assault_config:
            self.break_assault_settings = BreakAssaultSettings.from_config(assault_config)
        self.enemy_stream_budget = AtlasFrameBudget()
        self.config.get("sword_effects", {})["targets"] = []
        self.encounter_path = Path(encounter_path).resolve()
        settings = read_json(self.encounter_path)
        if self.encounter_balance_overrides:
            from .balance_csv import apply_encounter_overrides
            apply_encounter_overrides(settings, self.encounter_balance_overrides)
        enemy_bounds_m = placement = None
        if map_encounter is not None:
            # 맵이 정한 위치에 교전 JSON의 적 능력치를 놓는다. 적과 적 탄환은 지정 구역 안에 머문다.
            placement = self._map_placement(map_encounter)
            settings["spawns"] = [dict(row) for row in placement.spawns]
            enemy_bounds_m = placement.enemy_bounds_m
        if enemy_count is not None:
            settings["spawns"] = crowd_spawns(settings["spawns"], enemy_count, enemy_spacing_m,
                                               self.controller.position_m, self.controller.settings.map_size_m)
        shared_radius = settings.get("rendering", {}).get("shared_frame_distance_m")
        if shared_radius is not None and (type(shared_radius) not in (int, float)
                                          or not isfinite(shared_radius) or shared_radius < 0):
            raise ValueError("적 공유 프레임 거리는 0 이상 유한 미터 값이어야 한다.")
        self.enemy_sprite_scale = settings.get("rendering", {}).get("sprite_scale", 1)
        if (type(self.enemy_sprite_scale) not in (int, float) or not isfinite(self.enemy_sprite_scale)
                or self.enemy_sprite_scale <= 0):
            raise ValueError("적 표시 배율은 양수여야 한다.")
        break_values = self.config.get("enemy_break", {}).copy()
        # 이전 JSON과 밸런스 CSV의 제압 전 감소 항목도 읽을 수 있게 한다.
        break_values.pop("decay_delay_seconds", None)
        break_values.pop("decay_per_second", None)
        self.encounter = EnemyEncounter(settings, map_size_m=self.controller.settings.map_size_m,
                                        player_radius_m=self.controller.settings.radius_m, registry=self.entities,
                                        projectiles=self.projectile_storage,
                                        break_settings=BreakSettings(**break_values), bounds_m=enemy_bounds_m)
        if placement is not None:
            self.encounter.clear_wins = placement.clear_wins
        approach_stop = self.config.get("combat", {}).get("approach_stop")
        if self.combat and approach_stop:
            self.combat.advance_limit = lambda position_m, direction: self.encounter.advance_limit_m(
                Vec2(*position_m), Vec2(*direction), **approach_stop)
        self.encounter_view = None
        self.enemy_sprite_bounds = {}
        self.crowd_atlas_enabled = crowd_atlas_enabled
        self.encounter_trace = []
        self.melee_cue_ids = set()
        self.counter_landings, self.primary_landing_id = [], None
        self.targets_by_id = {}
        self.target_hit_membership = None
        self.target_geometry_context = None
        self.combat_collection = None
        self.kill_effects = KillEffects(self.config.get("kill_effects"))
        # 쓰러진 적 ID → 처치 연출 유형. 3D 메시가 유형별 사망 클립을 고른다. 연출이 꺼져도 유지한다.
        self.death_styles = {}

    def prepare_combat_collection(self):
        import pico2d.pico2d as pico

        settings = self.config.get("loading")
        make_screen = None
        if settings:
            logo = self.relative_path(settings["logo"])
            make_screen = partial(LoadingScreen, pico, self.window_size, self.path("font"), settings,
                                  logo if logo.is_file() else None)
        self.combat_collection = CombatCollection(make_screen)
        return self.combat_collection

    def enter(self):
        if not self.demo:
            import pico2d.pico2d as pico
            from ferrial_drive.rendering.program_binary_cache import enable_program_cache

            # 창의 첫 프로그램부터 캐시를 쓰도록 로딩 화면보다 먼저 켠다.
            enable_program_cache(pico)
        super().enter()
        if self.combat_collection and self.running:
            self.combat_collection.set_combat(self.hud.scene == "combat")

    def _prepare_shader_programs(self):
        """교전이 쓰는 묶음 프로그램을 로딩 화면에서 캐시 복원하거나 컴파일한다."""
        if self.demo:
            return
        import pico2d.pico2d as pico
        from ferrial_drive.rendering.enemy_shader_loader import prepare_enemy_batch_shaders
        from ferrial_drive.rendering.program_binary_cache import enable_program_cache

        with self.timings.scope("startup.shader_loader"):
            if enable_program_cache(pico) is None:
                return
            path, atlas, _ = self._enemy_part_catalog()
            prepare_enemy_batch_shaders(pico, path,
                humanoid=self._humanoid_mesh_catalog(pico) is not None, crowd=atlas is not None,
                progress=lambda done, total: self.loading_progress(
                    SHADER_PROGRESS_END * done / max(1, total), f"셰이더 준비 중 {done}/{total}"))

    def _prepare_combat_objects(self):
        """처음 필요할 때 만들던 렌더 객체를 교전 전에 만든다. 교전 중에는 프로그램을 만들지 않는다."""
        if self.demo or self.encounter_view is None:
            return
        self.encounter_view.prepare_combat_objects()
        renderers = [self.renderer]
        if self.hud is not None:
            renderers.append(self.hud.view.renderer)
        for renderer in {id(value): value for value in renderers}.values():
            prepare = getattr(renderer, "prepare_directional_blur", None)
            if prepare is not None:
                prepare()

    def _enter_resources(self):
        self._prepare_shader_programs()
        super()._enter_resources()
        if self.hud is None:
            raise ValueError("교전 테스트에는 HP·록온을 연결할 HUD 설정이 필요하다.")
        if self.initial_player_health is not None:
            self.hud.preset["player_health"] = {"current": self.initial_player_health.current,
                                                "maximum": self.initial_player_health.maximum}
            self.hud.set_hud(player_health=self.initial_player_health)
        self.hud.resolve_enemy_damage = self.encounter.damage_enemy
        self.hud.bind_break_status(self.encounter.break_ratio, self.encounter.broken_ids)
        if self.practice_shotgun:
            self.equip_practice_shotgun()
        if self.gun_renderer is None:
            from ferrial_drive.rendering.pico_gun_effects import PicoGunEffects
            self.gun_renderer = PicoGunEffects(self.renderer)
        self.encounter_view = EncounterView(self.renderer, self.camera, self.projection,
            backend=self.encounter.settings.get("rendering", {}).get("backend", "auto"),
            draw_projectiles=self.gun_renderer.draw_enemy_projectiles,
            draw_melee=self.gun_renderer.draw_enemy_melee)
        rendering = self.encounter.settings.get("rendering", {})
        self.encounter_view.force_crowd_layers = rendering.get("enemy_type_layers", False)
        self.encounter_view.compute_crowd_frame = rendering.get("crowd_compute", False)
        self.encounter_view.humanoid_mesh = self._load_humanoid_mesh(self.game_settings)
        self.encounter_view.small_mesh = self._load_small_mesh()
        self._install_enemy_sprites(self._load_enemy_sprites(self.game_settings))
        with self.timings.scope("loading.enemies.batch_programs"):
            self.encounter_view.prepare_batch_programs(self.encounter_view.sprites)
        with self.timings.scope("loading.combat_objects.prepare"):
            self._prepare_combat_objects()

    def _humanoid_mesh_catalog(self, pico):
        if (self.demo or "humanoid" not in self.encounter.settings["profiles"]
                or not getattr(pico, "fdrive_native_gl", None)):
            return None
        rendering = self.encounter.settings.get("rendering", {})
        relative_catalog = rendering.get("humanoid_runtime_mesh")
        if not relative_catalog:
            return None
        path = self.encounter_path.parent / relative_catalog
        return path if path.is_file() else None

    def _load_humanoid_mesh(self, settings):
        path = self._humanoid_mesh_catalog(self.pico)
        if path is None:
            return None
        from .humanoid_mesh import HumanoidMesh

        mesh = HumanoidMesh(self.pico, path, self.mesh_data.path("lighting.json"),
                            self.world_asset_settings(settings), self.timings, self.enemy_sprite_scale,
                            bicubic_upscale=self.world_smaa is not None)
        mesh.use_instances = self.encounter.settings.get("rendering", {}).get("humanoid_mesh_instanced", False)
        return mesh

    def _load_small_mesh(self):
        """`rendering.small_runtime_mesh`가 있고 직접 OpenGL·데이터가 있으면 소형 적을 3D 메시로 그린다.

        설정이나 로컬 데이터(블록아웃 형상)가 없으면 None을 돌려 기존 소형 아틀라스를 쓴다.
        """
        config = self.encounter.settings.get("rendering", {}).get("small_runtime_mesh")
        profiles = self.encounter.settings["profiles"].values()
        if (self.demo or not config or not getattr(self.pico, "fdrive_native_gl", None)
                or not any(profile.get("kind") == "small" for profile in profiles)):
            return None
        base = self.encounter_path.parent
        if not (base / config["blockout"]).is_file():
            return None
        from .small_mesh_view import SmallMeshView

        with self.timings.scope("loading.enemies.small_mesh"):
            return SmallMeshView(self.pico, config, base, self.mesh_data.path("lighting.json"))

    def _mesh_kinds(self):
        view = self.encounter_view
        return ({"humanoid"} if view.humanoid_mesh is not None else set()) | (
            {"small"} if getattr(view, "small_mesh", None) is not None else set())

    def _load_enemy_sprites(self, settings):
        if self.demo:
            return {}
        rendering = self.encounter.settings.get("rendering", {})
        folder = self.encounter_path.parent
        exclude = self._mesh_kinds()
        if not (self.encounter.settings["profiles"].keys() - exclude):
            return {}
        sprites = self._enemy_parts(settings, exclude)
        legacy_path = rendering.get("enemy_sprites")
        if not sprites and legacy_path:
            sprites = load_enemy_sprites(folder / legacy_path, exclude_kinds=exclude)
        supplemental_path = rendering.get("supplemental_enemy_sprites")
        if not supplemental_path:
            return sprites
        try:
            supplemental = load_enemy_sprites(folder / supplemental_path, exclude_kinds=exclude | sprites.keys())
        except BaseException:
            for sprite in sprites.values():
                sprite.close()
            raise
        sprites.update(supplemental)
        return sprites

    def _enemy_part_catalog(self):
        rendering = self.encounter.settings.get("rendering", {})
        folder = self.encounter_path.parent
        candidates = ("enemy_primary_part_sprites", "enemy_repacked_sprites", "enemy_sparse_sprites",
                      "enemy_part_sprites")
        for selected in candidates:
            entries = rendering.get(selected)
            paths = entries if isinstance(entries, list) else (entries,)
            path = next((folder / entry for entry in paths if entry and (folder / entry).is_file()), None)
            if path is not None:
                break
        else:
            return None, None, None
        atlas_path = path.with_name("crowd_atlas.json")
        if not self.crowd_atlas_enabled or not atlas_path.is_file():
            atlas_path = None
        cache_mib = rendering.get("enemy_atlas_cache_mib")
        compact = rendering.get("enemy_compact_sprites")
        if atlas_path is not None:
            compact_path = path.with_name("enemy_compact_parts.json")
            if compact_path.is_file():
                path = compact_path
                cache_mib = (compact or {}).get("cache_mib", 32 if cache_mib is None else cache_mib)
            elif selected != "enemy_primary_part_sprites" and compact and (folder / compact["catalog"]).is_file():
                path = folder / compact["catalog"]
                cache_mib = compact.get("cache_mib", cache_mib)
        return path, atlas_path, cache_mib

    def _enemy_parts(self, settings, exclude_kinds=()):
        if self.demo:
            return {}
        path, atlas_path, cache_mib = self._enemy_part_catalog()
        if path is None:
            return {}
        atlas = self.encounter_view.crowd_atlas
        if atlas is None and atlas_path is not None:
            atlas = self.encounter_view.crowd_atlas = EnemyCrowdAtlas(self.pico, atlas_path)
        lighting = self.mesh_data.path("lighting.json")
        return load_enemy_part_sprites(path, self.pico, lighting, self.world_asset_settings(settings), self.timings,
                                       self.enemy_stream_budget, preload=atlas is None,
                                       cache_mib=cache_mib,
                                       preload_mib=self.encounter.settings.get("rendering", {}).get("enemy_atlas_preload_mib"),
                                       exclude_kinds=exclude_kinds)

    def _install_enemy_sprites(self, sprites):
        for sprite in sprites.values():
            sprite.scale *= self.enemy_sprite_scale
        self.encounter_view.sprites = sprites
        self._refresh_enemy_visual_metadata()

    def _refresh_enemy_visual_metadata(self):
        sprites = self.encounter_view.sprites
        self.enemy_sprite_bounds = {kind: bounds for kind, sprite in sprites.items()
                                    if (bounds := sprite.reference_body_bounds()) is not None}
        self.encounter.sprite_death_seconds = {kind: sprite.death_seconds for kind, sprite in sprites.items()}
        mesh = self.encounter_view.humanoid_mesh
        if mesh is not None:
            self.enemy_sprite_bounds["humanoid"] = mesh.bounds
            self.encounter.sprite_death_seconds["humanoid"] = mesh.death_seconds
        small = getattr(self.encounter_view, "small_mesh", None)
        if small is not None:
            self.enemy_sprite_bounds["small"] = small.bounds
            self.encounter.sprite_death_seconds["small"] = small.death_seconds

    @contextmanager
    def _enemy_assets_reloader(self, settings, quality_changed):
        """품질이 바뀌면 적 파츠·인간형 메시 후보를 준비하고 저장 성공 때만 설치한다."""
        view = self.encounter_view
        current = view.sprites if view else {}
        old_mesh = view.humanoid_mesh if view else None
        reload_parts = quality_changed and any(sprite.part_counts for sprite in current.values())
        candidate = self._load_enemy_sprites(settings) if reload_parts else {}
        mesh = None
        installed = False

        def commit():
            nonlocal installed
            if mesh is not None:
                view.humanoid_mesh = mesh
            if candidate:
                self._install_enemy_sprites(candidate)
            elif mesh is not None:
                self._refresh_enemy_visual_metadata()
            installed = True
            # 품질 교체로 새로 생긴 아틀라스·메시의 렌더 객체도 교전 전에 만든다.
            self._prepare_combat_objects()

        try:
            if old_mesh is not None and quality_changed:
                mesh = self._load_humanoid_mesh(settings)
            if candidate:
                with self.timings.scope("loading.enemies.batch_programs"):
                    view.prepare_batch_programs(candidate)
            yield commit
        finally:
            if mesh is not None:
                (old_mesh if installed else mesh).close()
            for sprite in (current if installed and candidate else candidate).values():
                sprite.close()

    def reset(self):
        self.encounter.reset()
        self.melee_cue_ids = set()
        self.counter_landings, self.primary_landing_id = [], None
        self.kill_effects.reset()
        self.death_styles.clear()
        super().reset()
        if self.practice_shotgun:
            self.equip_practice_shotgun()

    def _map_placement(self, name):
        if self.stage is None:
            raise ValueError("맵 교전 배치에는 map_path가 필요하다.")
        placement = self.stage.begin_encounter(name)
        self.controller.spawn_m = placement.player_start
        self.controller.reset()
        return placement

    def use_map_encounter(self, name):
        """같은 맵의 다른 교전 배치로 바꾼다. 적·플레이어 위치는 이어지는 reset()에서 반영된다."""
        placement = self._map_placement(name)
        self.encounter.settings["spawns"] = [dict(row) for row in placement.spawns]
        self.encounter.bounds_m = placement.enemy_bounds_m
        self.encounter.clear_wins = placement.clear_wins

    def swap_map_encounter(self, name, keep=None):
        """교전 도중 같은 맵의 다른 배치로 적만 바꾼다. 기체·카메라·무기·효과 상태는 그대로 둔다.

        `keep(출현 행)`이 거짓인 출현은 배치하지 않는다.
        """
        if self.stage is None:
            raise ValueError("맵 교전 배치에는 map_path가 필요하다.")
        placement = self.stage.begin_encounter(name)
        self.controller.spawn_m = placement.player_start
        self.encounter.settings["spawns"] = [dict(row) for row in placement.spawns if keep is None or keep(row)]
        self.encounter.bounds_m = placement.enemy_bounds_m
        self.encounter.clear_wins = placement.clear_wins
        self.encounter.reset()
        self.melee_cue_ids = set()
        self.counter_landings, self.primary_landing_id = [], None
        self.kill_effects.reset()
        self.death_styles.clear()
        if self.hud:
            self.hud.reset_targets()

    def equip_practice_shotgun(self):
        self.hud.set_hud(active_loadout_index=1, active_weapon_kind="ranged")
        self.hud.loadout_slide.reset(1)
        self.hud.weapon_swap.reset("ranged")
        self.weapon_animation.kind = self.weapon_animation.target_kind = "ranged"

    def encounter_finished(self):
        return self.encounter.result != "running"

    def bind_hud_world(self):
        hud = self.hud
        if hud:
            self.bind_hud_player()
        sprites = self.encounter_view.sprites if self.encounter_view else {}
        pixels_per_meter, y_scale = self.projection.pixels_per_meter, self.projection.y_scale
        sprite_bounds = self.enemy_sprite_bounds
        geometry_context = (pixels_per_meter, y_scale, tuple(sprite_bounds.items()),
                            tuple(sprites), self.enemy_sprite_scale)
        same_geometry = geometry_context == self.target_geometry_context
        self.target_geometry_context = geometry_context
        targets = self.targets_by_id
        hud_enemies = hud.enemies if hud else None
        columns = hud.target_columns if hud else None
        membership_changed = profiles_changed = False
        geometry_changed = not same_geometry
        live_count = 0
        enemies = self.encounter.enemies
        membership = enemies.storage.revision, id(self.target_hits)
        if self.target_hit_membership != membership:
            for enemy_id in enemies:
                self.target_hits.setdefault(enemy_id, 0)
            self.target_hit_membership = membership
        batch = self.encounter.movement_batch
        for enemy, position, x, foot in batch.living_positions(enemies.storage, pixels_per_meter, y_scale):
            live_count += 1
            enemy_id = enemy._key
            profile = enemy.profile
            target = targets.get(enemy_id)
            if target is None or target.eid != enemy.eid:
                target = targets[enemy_id] = EncounterTarget(enemy_id, enemy.eid)
                membership_changed = True
            profile_changed = target.profile is not profile
            profiles_changed |= profile_changed
            if profile_changed or not same_geometry:
                bounds = sprite_bounds.get(profile.kind)
                if bounds is not None:
                    left, top, width, height = bounds
                    body_offset = top + height / 2
                else:
                    half_width, head = ENEMY_BODY_EXTENTS[profile.kind]
                    scale = self.enemy_sprite_scale if profile.kind in sprites else 1
                    body_height = profile.height_pixels + head
                    left, top = -half_width * scale, -body_height * scale
                    width, height = half_width * 2 * scale, (body_height + 8) * scale
                    body_offset = None
                target.geometry = (profile.hit_radius_pixels, profile.height_pixels,
                                   left, top, width, height, body_offset)
                target.profile = profile
            radius, height_pixels = target.geometry[:2]
            entry = hud_enemies.get(enemy_id) if hud_enemies is not None else None
            same_target = target.position_m == position and target.radius_pixels == radius
            if (same_geometry and not profile_changed and same_target
                    and (hud_enemies is None or entry is not None)):
                continue
            geometry_changed = True
            center = x, foot - height_pixels
            if not same_target or target.center_xy != center:
                target.place(position, center, radius)
            if hud_enemies is not None and entry is None:
                # HUD 항목은 이름·체력만 갖는다. 좌표는 표적 배열이 원본이다.
                name = f"{profile.name} {enemy_id}" if self.debug_controls else profile.name
                hud_enemies[enemy_id] = {"name": name, "health": Health(enemy.health, profile.health)}
        if hud:
            hud.track_encounter_geometry(geometry_changed or membership_changed or live_count != len(targets))
        if membership_changed or live_count != len(targets):
            # 부활·동일 ID 교체·제거 때도 접촉 동률의 기존 출현 순서를 유지한다.
            self.targets_by_id = {key: targets[key] for key, enemy in enemies.items() if enemy.alive}
            self.sword_targets = list(self.targets_by_id.values())
        if columns is not None:
            # 배열이 좌표의 원본이므로 적 수와 관계없이 같은 경로로 동기화한다.
            storage = enemies.storage
            columns.sync(hud_enemies, storage, batch.bodies(storage), self.targets_by_id, hud.target_is_active,
                         pixels_per_meter, y_scale,
                         rebuild=membership_changed or profiles_changed or not same_geometry)

    def find_sword_target(self, target_id):
        target = self.targets_by_id.get(target_id)
        return target.snapshot() if target is not None else None

    def missile_targets(self):
        return MissileTargetPositions(self.targets_by_id, self.hud.enemies)

    def sync_encounter_health(self):
        if self.hud:
            for enemy_id in self.encounter.changed_health_ids:
                entry = self.hud.enemies.get(enemy_id)
                enemy = self.encounter.enemies[enemy_id]
                if entry is not None and entry["health"].current != enemy.health:
                    health = entry["health"] = Health(enemy.health, enemy.profile.health)
                    self.hud.target_activity_changed(enemy_id)
                    if enemy_id == self.hud.selected_target_id:
                        self.hud.set_hud(target=replace(self.hud.state.hud.target, health=health))
                        self.hud.target_health.set_ratio(health.ratio)
            self.encounter.changed_health_ids.clear()
            self.encounter.update_result(self.controller.health.current)

    def retire_defeated_enemies(self):
        """HUD에서도 비활성인 사망 적만 활성 버퍼에서 퇴장시킨다. 프레임당 한 번 모아서 처리한다."""
        hud = self.hud

        def hud_finished(key):
            entry = hud.enemies.get(key) if hud else None
            return entry is None or not hud.target_is_active(entry)

        keys = self.encounter.retire_defeated(hud_finished)
        if keys and hud:
            hud.retire_targets(keys)

    def advance_encounter(self, seconds, previous_position_m):
        self.sync_encounter_health()
        self.encounter.advance(seconds, previous_position_m, self.controller.position_m)
        for hit in self.encounter.hit_events:
            self.on_enemy_hit(hit)
        self.apply_counter_events()
        self.land_countered_enemies()
        if not self.break_assault:
            self.finish_assault_effects(None)
        self.announce_melee_cues()
        self.bind_hud_world()

    def apply_counter_events(self):
        """범위 카운터가 적에게 닿은 순간의 제압 표시와 착지 예약."""
        events, self.encounter.counter_events = self.encounter.counter_events, []
        for enemy_id, broke in events:
            if broke:
                self.emit_break(enemy_id)
            self.counter_landings.append(
                (self.encounter.elapsed_seconds + self.counter_feedback.settings.throw_seconds, enemy_id))

    def land_countered_enemies(self):
        """날아간 적이 멈추는 곳에 먼지를 내고, 받아친 적의 착지에는 두 번째 충격을 준다."""
        if not self.counter_landings:
            return
        now = self.encounter.elapsed_seconds + 1e-9
        waiting = []
        for due, enemy_id in self.counter_landings:
            if due > now:
                waiting.append((due, enemy_id))
                continue
            enemy = self.encounter.enemies.get(enemy_id)
            if enemy is None:
                continue
            ground = Vec2(*self.projection.project((enemy.position_m.x, enemy.position_m.y)))
            self.action_effects.emit("landing_dust" if enemy_id == self.primary_landing_id else "landing_dust_small",
                                     ground)
            if enemy_id == self.primary_landing_id:
                self.primary_landing_id = None
                self.camera_impact.trigger(("counter_landing", self.frame), (0, 1),
                                           amplitude_pixels=self.counter_feedback.settings.landing_shake_pixels)
                self.play_sound("enemy_landing", fallback=("step", .7))
        self.counter_landings = waiting

    def play_sound(self, name, *, fallback=None, gain=1):
        """bank에 사건이 없으면 종전 대체음을 재생한다. 효과음이 꺼져 있으면 아무것도 하지 않는다.

        사건을 재생했으면 True를 돌려준다.
        """
        if not self.sound_player:
            return False
        if name in self.sound_player.bank:
            self.sound_player.play(name, gain=gain)
            return True
        if fallback is not None:
            self.sound_player.play(fallback[0], rate=fallback[1])
        return False

    def announce_melee_cues(self):
        """새로 신호 구간에 들어선 공격이 가까우면 경고음을 한 번 낸다."""
        cues = [] if self.break_assault else self.encounter.melee_cues()
        started = [enemy for enemy in cues if enemy.enemy_id not in self.melee_cue_ids]
        self.melee_cue_ids = {enemy.enemy_id for enemy in cues}
        if not started or not self.sound_player:
            return
        player = Vec2(*self.controller.position_m)
        if any((enemy.position_m - player).length <= enemy.profile.melee_trigger_m + MELEE_CUE_AUDIBLE_MARGIN_M
               for enemy in started):
            # 전용 음원을 정하기 전까지 기존 점화음을 높은 음으로 쓴다.
            self.sound_player.play("dash_ignite", rate=MELEE_CUE_SOUND_RATE)

    def on_enemy_hit(self, hit):
        if self.resolve_swap_counter(hit):
            settings = self.counter_feedback.settings
            self.encounter.counter_sweep(
                hit.attacker_id, Vec2(*self.controller.position_m), length_m=settings.capsule_length_m,
                radius_m=settings.capsule_radius_m, ripple_seconds=settings.ripple_seconds,
                throw_distance_m_by_kind=settings.throw_distance_m_by_kind, throw_seconds=settings.throw_seconds)
            self.primary_landing_id = hit.attacker_id
            self.apply_counter_events()
            return
        direction = self.projection.project((hit.direction.x, hit.direction.y))
        contact = self.apply_player_damage(hit.damage, direction, hit.attack_kind)
        if contact is not None and hit.attack_kind == "melee":
            self.gun_contact.emit_melee(contact, Vec2(*direction))

    def scale_ranged_damage(self, target_id, amount):
        multiplier = self.encounter.ranged_damage_multiplier(target_id)
        return amount if multiplier == 1 else int(round(amount * multiplier))

    def apply_break_impact(self, target_id, weapon, *, scale=1):
        amount = getattr(self.encounter.break_settings, weapon) * scale
        if self.encounter.add_break_impact(target_id, amount):
            self.emit_break(target_id)

    def perform_hud_action(self, action):
        if action in ("break_assault", "practice_break"):
            if action == "practice_break" and not self.debug_controls:
                return
            if (not self.break_assault_settings or self.break_assault or self.paused or self.hud.blocking
                    or self.encounter_finished() or self.casting_ultimate):
                return
            if action == "break_assault":
                self.start_break_assault()
            else:
                origin = Vec2(*self.controller.position_m)
                target = self.nearest_assault_target(origin, broken_only=False)
                if target and self.encounter.add_break_impact(target.enemy_id, self.encounter.break_settings.capacity):
                    self.emit_break(target.enemy_id)
            return
        super().perform_hud_action(action)

    def nearest_assault_target(self, origin, *, broken_only):
        ids = self.encounter.broken_ids if broken_only else self.encounter.enemies.keys()
        enemies = (self.encounter.enemies[enemy_id] for enemy_id in ids)
        eligible = (((enemy.position_m - origin).length, enemy.enemy_id, enemy) for enemy in enemies if enemy.alive)
        distance, _, target = min(eligible, default=(float("inf"), "", None))
        return target if distance <= self.break_assault_settings.max_range_m else None

    def start_break_assault(self):
        if (not self.break_assault_settings or self.break_assault or not self.weapons_enabled
                or not self.player_mesh
                or self.loadout_fade_seconds or (self.swap_actions and self.swap_actions.success_seconds > 0)):
            return False
        # 든 무기와 상관없이 현재 로드아웃의 피니셔 무기로 바꿔 시전한다.
        if not self.second_loadout:
            motion, kind = KATANA_MOTION, "melee"
        elif self.shotgun:
            motion, kind = SHOTGUN_MOTION, "ranged"
        else:
            return False
        if not self.player_mesh.has_body_motion(motion):
            return False
        origin = Vec2(*self.controller.position_m)
        target = self.nearest_assault_target(origin, broken_only=True)
        if target is None:
            return False
        settings = self.break_assault_settings
        delta = target.position_m - origin
        player_radius = self.controller.settings.radius_m
        contact = player_radius + target.profile.radius_m
        approach = max(0, delta.length - contact - settings.weak_contact_gap_m)
        authored_dash = settings.travel(settings.launch_seconds) - settings.travel(settings.approach_end_seconds)
        dash = min(authored_dash, max(0, delta.length - contact - approach))
        direction = delta.normalized(Vec2(*self.controller.facing).normalized(Vec2(1, 0)))
        # 대상까지의 직선이 벽이나 닫힌 문에 막혀 있으면 시전하지 않는다.
        if self.open_distance_m(origin, direction, approach + dash, player_radius) < approach + dash - 1e-6:
            return False
        cast = BreakAssaultCast(settings, target.enemy_id, motion, origin, direction, approach, dash, contact)
        cast.target_start_m = cast.target_ground_m = target.position_m
        cast.room_m = self.assault_room_m(cast, target.profile.radius_m)
        cast.push_scale = self.assault_push_scale(cast)
        self.shove_assault_path(cast)
        target.facing = direction * -1
        # 휩쓸기에 들어올 수 있는 제압 적은 결정타 전에 일어나지 않는다.
        reach = settings.sweep_radius_m + target.profile.radius_m
        sweep_center = cast.victim_position_at(settings.hits[-1][0])
        self.encounter.hold_breaks([enemy_id for enemy_id in tuple(self.encounter.broken_ids)
            if enemy_id == cast.target_id
            or (self.encounter.enemies[enemy_id].position_m - sweep_center).length
            <= reach + self.encounter.enemies[enemy_id].profile.radius_m])
        self.equip_assault_weapon(kind)
        self.combat_clock.reset()
        self.counter_feedback.reset()
        self.break_assault = cast
        self.assault_rig = AssaultCameraRig(settings.camera, self.camera.zoom)
        self.controller.cancel_motion()
        self.controller.facing = direction.x, direction.y
        self.hud.aiming = False
        self.release_attack()
        self.shotgun_step = None
        if self.combat:
            self.combat.combo.reset()
            self.combat.attack_steps = []
        if self.tonfa:
            self.tonfa.reset()
        if self.sound_player:
            self.sound_player.play("boost")
        self.play_sound("assault_charge")
        return True

    def equip_assault_weapon(self, kind):
        """전환 동작·카운터·등 무장 예약 없이 피니셔 무기를 든다."""
        if self.weapon_animation.kind == kind and not self.weapon_animation.switching:
            return
        self.hud.set_hud(active_weapon_kind=kind)
        self.hud.weapon_swap.reset(kind)
        self.weapon_animation.equip(kind)

    def open_distance_m(self, start_m, direction, length_m, radius_m):
        """벽·닫힌 문에 닿지 않고 직선으로 갈 수 있는 거리. 맵이 없으면 전체 길이다."""
        if self.stage is None or length_m <= 0:
            return length_m
        reached, previous = 0.0, (start_m.x, start_m.y)
        while reached < length_m:
            distance = min(length_m, reached + ASSAULT_PATH_STEP_M)
            wanted = start_m.x + direction.x * distance, start_m.y + direction.y * distance
            moved = self.stage.constrain(previous, wanted)
            if hypot(moved[0] - wanted[0], moved[1] - wanted[1]) > ASSAULT_PATH_TOLERANCE_M:
                break
            reached, previous = distance, wanted
        return reached

    def assault_room_m(self, cast, radius_m):
        """주 대상이 밀리고 날아갈 수 있는 직선 거리. 적의 교전 구역과 지형을 함께 본다."""
        settings = cast.settings
        room = settings.victim_push_m[-1][1] + settings.primary_throw_m
        low_x, low_y, high_x, high_y = self.encounter.bounds_m
        for start, step, low, high in ((cast.target_start_m.x, cast.direction.x, low_x, high_x),
                                       (cast.target_start_m.y, cast.direction.y, low_y, high_y)):
            if abs(step) > 1e-9:
                limit = high - radius_m if step > 0 else low + radius_m
                room = min(room, max(0.0, (limit - start) / step))
        return self.open_distance_m(cast.target_start_m, cast.direction, room, radius_m)

    def assault_push_scale(self, cast):
        """여유 거리 안에서 밀어낼 수 있는 비율. 0~1이다."""
        total = cast.settings.victim_push_m[-1][1]
        return 1.0 if total <= 0 else min(1.0, cast.room_m / total)

    def carry_assault_target(self, cast, previous_seconds):
        """결정타까지는 주 대상을 밀림 경로에 두고, 이후에는 날아가는 위치를 따라 기록한다."""
        target = self.encounter.enemies.get(cast.target_id)
        if target is None:
            return
        if previous_seconds < cast.settings.hits[-1][0]:
            if target.alive:
                self.encounter.carry(cast.target_id, cast.victim_position_at(cast.elapsed_seconds))
                self.emit_push_dust(cast, target)
        elif cast.throw_from_m is not None:
            self.encounter.carry(cast.target_id, cast.thrown_position())
            self.emit_push_dust(cast, target)
        cast.target_ground_m = target.position_m

    def emit_push_dust(self, cast, target):
        """밀려나는 발밑에 일정 거리마다 먼지를 남긴다."""
        pushed = (target.position_m - cast.target_start_m).length
        if pushed - cast.dust_distance_m < ASSAULT_DUST_SPACING_M:
            return
        cast.dust_distance_m = pushed
        self.action_effects.emit("landing_dust", Vec2(*self.projection.project(
            (target.position_m.x, target.position_m.y))))

    def shove_assault_path(self, cast):
        """돌진 경로의 다른 적은 발동을 막지 않고 옆으로 밀쳐낸다."""
        # 주 대상이 밀려나는 구간까지 길을 낸다.
        endpoint = cast.victim_position_at(cast.settings.hits[-1][0])
        radius = self.controller.settings.radius_m
        side = Vec2(-cast.direction.y, cast.direction.x)
        for other in tuple(self.encounter.enemies.values()):
            if (other.alive and other.enemy_id != cast.target_id and segment_circle(
                    cast.origin, endpoint, other.position_m, radius + other.profile.radius_m) is not None):
                offset = other.position_m - cast.origin
                away = side if offset.x * side.x + offset.y * side.y >= 0 else side * -1
                self.encounter.knock_back(other.enemy_id, away)

    def apply_break_assault_hits(self, cast, hits):
        settings = cast.settings
        for index in hits:
            if index == len(settings.hits) - 1:
                self.apply_assault_final_hit(cast, index)
            else:
                self.apply_assault_weak_hit(cast, index)

    def assault_target_in_reach(self, cast, index):
        target = self.encounter.enemies.get(cast.target_id)
        time = cast.settings.hits[index][0]
        gap = 0 if index == len(cast.settings.hits) - 1 else cast.settings.weak_contact_gap_m
        if (target is None or not target.alive
                or (target.position_m - cast.position_at(time)).length > cast.contact_radius_m + gap + 0.85):
            return None
        return self.find_sword_target(cast.target_id)

    def assault_impact(self, cast, index, hit_target):
        """타격 한 번의 접촉 표현, 화면 흔들림, 전투 정지."""
        settings = cast.settings
        direction = self.projection.project((cast.direction.x, cast.direction.y))
        screen_axis = Vec2(*direction).normalized(Vec2(1, 0))
        shotgun = cast.motion == SHOTGUN_MOTION
        point = hit_target.center
        degrees_, along_push, heavy, scale = ASSAULT_SLASHES[index]
        angle = radians(degrees_) + (atan2(screen_axis.y, screen_axis.x) if along_push else 0)
        if not along_push and screen_axis.x < 0:
            angle = pi - angle
        cut_axis = cos(angle), sin(angle)
        self.note_kill_cause(cast.target_id, "finisher", direction, cut_axis)
        self.finisher_effects.hit((point.x, point.y), direction, cut_axis, source="gun" if shotgun else "sword",
                                  heavy=heavy, scale=scale)
        self.finisher_effects.contact.emit(point, screen_axis, "metal", seed=self.frame + index)
        self.action_effects.emit("debris", point)
        self.play_sound("debris")
        if not shotgun and self.sound_cues:
            # 전용 타격층(assault_hit·assault_final)이 겹치므로 기본 피격음을 낮춰 합이 넘치지 않게 한다.
            final = index == len(settings.hits) - 1
            gain = (ASSAULT_BASE_IMPACT_GAIN[final] if self.sound_player and "assault_hit" in self.sound_player.bank
                    else 1)
            self.sound_cues.play_sword_impact(self.energy_level, metal_hit=hit_target.material == "metal", gain=gain)
        self.combat_clock.hold(settings.hit_stops_seconds[index])
        if self.assault_rig:
            self.assault_rig.punch(index)
            self.assault_rig.kick(direction, settings.hit_shake_pixels[index])
        return atan2(cut_axis[1], cut_axis[0])

    def apply_assault_weak_hit(self, cast, index):
        if self.sound_player:
            self.sound_player.play("shotgun_fire" if cast.motion == SHOTGUN_MOTION else f"swing_{index + 1}",
                                   energy_level=self.energy_level)
        # 마지막 약타에서 결정타 직전까지 차오르는 상승음을 건다. 파일 앞 무음으로 결정타에 정점을 맞춘다.
        if index == len(cast.settings.hits) - 2:
            self.play_sound("assault_windup")
        hit_target = self.assault_target_in_reach(cast, index)
        if hit_target is None:
            return
        self.assault_impact(cast, index, hit_target)
        # 약타가 이어질수록 전용 타격층을 키운다.
        self.play_sound("assault_hit", gain=min(1.0, ASSAULT_HIT_GAIN_START + ASSAULT_HIT_GAIN_STEP * index))
        # 결정타 전에는 죽지 않는다.
        damage = min(cast.settings.hits[index][1], self.encounter.enemies[cast.target_id].health - 1)
        if damage > 0:
            self.apply_action_hit(cast.target_id, damage)

    def apply_assault_final_hit(self, cast, index):
        if self.sound_player:
            self.sound_player.play("shotgun_fire" if cast.motion == SHOTGUN_MOTION else "swing_4",
                                   energy_level=self.energy_level)
        hit_target = self.assault_target_in_reach(cast, index)
        if hit_target is None:
            self.encounter.release_held_breaks()
            return
        settings = cast.settings
        target = self.encounter.enemies[cast.target_id]
        center_m = cast.target_ground_m = target.position_m
        cut_angle = self.assault_impact(cast, index, hit_target)
        results = self.encounter.finisher_sweep(
            cast.target_id, radius_m=settings.sweep_radius_m, splash_damage=settings.splash_damage,
            cripple_health_ratio=settings.cripple_health_ratio)
        self.encounter.release_held_breaks()
        ground = Vec2(*self.projection.project((center_m.x, center_m.y)))
        edge = Vec2(*self.projection.project((settings.sweep_radius_m, settings.sweep_radius_m)))
        self.finisher_impact.trigger((hit_target.center.x, hit_target.center.y), (ground.x, ground.y),
                                     (edge.x, edge.y), cut_angle, slash=cast.motion == KATANA_MOTION)
        # 결정타 자세가 보이도록 카운터보다 약한 섬광을 쓴다.
        self.counter_feedback.start(center_m, flash_opacity=ASSAULT_FLASH_OPACITY)
        if self.sound_player:
            self.sound_player.play("hit_metal", energy_level=self.energy_level)
            self.sound_player.play("counter")
        self.play_sound("assault_final")
        for enemy_id, outcome, damage in results:
            self.apply_finisher_result(cast, enemy_id, outcome, damage, center_m)

    def apply_finisher_result(self, cast, enemy_id, outcome, damage, center_m):
        enemy = self.encounter.enemies.get(enemy_id)
        if enemy is None or not enemy.alive:
            return
        primary = enemy_id == cast.target_id
        if not primary:
            offset = enemy.position_m - center_m
            away = self.projection.project((offset.x, offset.y))
            self.note_kill_cause(enemy_id, "finisher", away)
        # 주 대상은 연출이 베어 낸 방향으로 날리고, 휩쓸린 적은 주 대상에서 바깥으로 밀린다.
        if primary:
            cast.throw_from_m = enemy.position_m
        else:
            away = (enemy.position_m - center_m).normalized(cast.direction)
            self.encounter.knock_back(enemy_id, away, throw=(cast.settings.splash_throw_m, .3))
        if not primary:
            body = self.find_sword_target(enemy_id)
            if body is not None and outcome != "splash":
                self.action_effects.emit("debris", body.center)
                self.play_sound("debris")
        if damage > 0:
            self.apply_action_hit(enemy_id, damage)
        if outcome == "cripple":
            self.encounter.release_break(enemy_id)

    def finish_assault_effects(self, cast):
        """여운의 두 번째 폭발과, 연출이 끝난 뒤 멈춘 제압 타이머 해제."""
        if cast is None:
            self.encounter.release_held_breaks()
            return
        if cast.aftermath_done or cast.elapsed_seconds < cast.settings.aftermath_seconds:
            return
        cast.aftermath_done = True
        ground = Vec2(*self.projection.project((cast.target_ground_m.x, cast.target_ground_m.y)))
        self.finisher_effects.contact.emit_explosion(ground + Vec2(0, -46), (150, 110), seed=self.frame + 1)
        self.action_effects.emit("landing_dust", ground)
        self.camera_impact.trigger(("assault_aftermath", self.frame), (0, 1), amplitude_pixels=34)
        # 화면의 두 번째 폭발에 맞춘 전용 폭발음. 없으면 종전 착지·파편음을 쓴다.
        if not self.play_sound("assault_aftermath"):
            self.play_sound("enemy_landing", fallback=("step", .6))
            self.play_sound("debris")

    def emit_break(self, target_id):
        target = self.targets_by_id.get(target_id)
        if target is not None:
            self.action_effects.emit_break(target.center, self.hud.break_color)
            self.play_sound("break")

    def resolve_ultimate_defeats(self, target_ids):
        self.encounter.resolve_deferred_defeats(target_ids)
        super().resolve_ultimate_defeats(target_ids)

    def on_sword_hit(self, strike_id, target_id):
        carriers = super().on_sword_hit(strike_id, target_id)
        if self.hud.enemies[target_id]["health"].current <= 0:
            return
        enemy = self.encounter.enemies[target_id]
        target = self.targets_by_id[target_id]
        sections = [section for section in self.sword_effects.sections if section.strike_id == strike_id]
        direction = Vec2(*self.combat.strike_direction)
        if sections:
            section = min(sections, key=lambda item: ((item.tip_a + item.tip_b) * .5 - target.center).length)
            movement = section.tip_b - section.tip_a
            if movement.length > 1e-6:
                direction = Vec2(*self.projection.unproject((movement.x, movement.y)))
        self.encounter.knock_back(enemy.enemy_id, direction)

        return carriers

    def on_gun_hit(self, target_id, impact):
        carriers = super().on_gun_hit(target_id, impact)
        direction = Vec2(*self.projection.unproject((impact.direction.x, impact.direction.y)))
        self.encounter.knock_back(target_id, direction, source="gun")
        return carriers

    def update(self, delta_seconds):
        if self.combat_collection:
            self.combat_collection.set_combat(self.hud.scene == "combat")
        was_finished = self.encounter_finished()
        super().update(delta_seconds)
        if was_finished and self.encounter_finished() and not self.paused and not (self.hud and self.hud.blocking):
            seconds = 1 / 60 if self.script else min(delta_seconds, .1)
            self.encounter.advance_reactions(seconds)
            self.gun_contact.update(seconds)
            self.gun_hit_reactions.update(seconds)
            self.player_hit_reactions.update(seconds)
        self.sync_encounter_health()
        if not self.paused:
            self.update_kill_effects(1 / 60 if self.script else min(delta_seconds, .1))
        self.retire_defeated_enemies()
        if self.encounter_finished() and not self.casting_ultimate:
            self.keys.clear()
            self.release_attack()
            if self.combat:
                self.combat.combo.reset()
            if self.sword_effects:
                self.sword_effects.reset()
            for gun in self.guns:
                gun.projectiles.clear()
        if self.report_path:
            self.encounter_trace.append({"frame": self.frame, "seconds": self.encounter.elapsed_seconds,
                "result": self.encounter.result, "player_health": self.hud.state.hud.player_health.current,
                "enemy_projectiles": len(self.encounter.projectiles), "shots_fired": self.encounter.shots_fired,
                "hits": self.encounter.hits[:], "enemies": {key: {"health": enemy.health,
                    "position_m": [enemy.position_m.x, enemy.position_m.y], "phase": enemy.phase,
                    "attack_kind": enemy.attack_kind, "knockback_remaining_seconds": enemy.knockback_remaining_seconds,
                    "break_ratio": self.encounter.break_ratio(key),
                    "break_remaining_seconds": enemy.remaining_seconds if enemy.phase == "break" and enemy.alive else 0,
                    "death_remaining_seconds": enemy.death_remaining_seconds}
                    for key, enemy in self.encounter.enemies.all_items()}})

    def kill_effect_points(self, enemy):
        """적의 몸통 중심과 발 위치 (월드 px)."""
        ground = Vec2(*self.projection.project((enemy.position_m.x, enemy.position_m.y)))
        target = self.targets_by_id.get(enemy.enemy_id)
        center = target.center if target is not None else ground - Vec2(0, enemy.profile.height_pixels * .5)
        return (center.x, center.y), (ground.x, ground.y)

    def update_kill_effects(self, seconds):
        """새로 쓰러진 적의 연출을 시작하고, 진행 중인 연출의 사건을 기존 효과에 넘긴다."""
        effects = self.kill_effects
        events = []
        for enemy_id in self.encounter.defeat_events:
            enemy = self.encounter.enemies.get(enemy_id)
            if enemy is None:
                continue
            source, direction, cut_axis, finishing = self.kill_causes.pop(enemy_id, (None, (0., 1.), None, False))
            style = choose_style(source, enemy.profile.kind, finishing=finishing, large_kinds=effects.large_kinds)
            self.death_styles[enemy_id] = style
            center, ground = self.kill_effect_points(enemy)
            events += effects.spawn(style, center, ground, direction, cut_axis, enemy.profile.hit_radius_pixels,
                                    key=enemy_id)
        self.encounter.defeat_events.clear()
        enemies = self.encounter.enemies
        for enemy_id in [key for key in self.death_styles if enemies.get(key) is None]:
            del self.death_styles[enemy_id]
        for effect in effects.items:
            enemy = self.encounter.enemies.get(effect.key)
            if enemy is not None:
                effects.follow(effect.key, *self.kill_effect_points(enemy))
        events += effects.update(seconds)
        for name, effect in events:
            self.fire_kill_event(name, effect)

    def fire_kill_event(self, name, effect):
        origin, ground, axis = Vec2(*effect.origin), Vec2(*effect.ground), effect.axis
        debris = self.hit_shockwaves.debris
        if name == "split":
            debris.spawn(effect.origin, effect.cut, "sword", self.hit_shockwaves.time_seconds)
            self.play_sound("debris")
        elif name == "explode":
            delayed = effect.style == "delayed"
            scale = 1.9 if delayed else 1.5
            self.gun_contact.emit_explosion(origin, (effect.size * scale, effect.size * scale * .75),
                                            seed=effect.seed)
            debris.spawn(effect.origin, axis, "sword", self.hit_shockwaves.time_seconds)
            self.camera_impact.trigger(("kill", effect.seed), axis, amplitude_pixels=26 if delayed else 16)
            if self.sound_player:
                self.sound_player.play("gun_explosion")
            self.play_sound("debris")
        elif name == "launch":
            debris.spawn(effect.origin, axis, "sword", self.hit_shockwaves.time_seconds)
            self.action_effects.emit("debris", origin)
            self.play_sound("debris")
        elif name.startswith("bounce_"):
            first = name == "bounce_0"
            self.action_effects.emit("landing_dust" if first else "landing_dust_small", ground)
            self.camera_impact.trigger(("kill_bounce", effect.seed, name), (0, 1),
                                       amplitude_pixels=14 if first else 8)
            self.play_sound("enemy_landing", fallback=("step", .6), gain=1 if first else .6)

    def draw_kill_effects(self, *, floor):
        """floor는 적 아래 그을음, 아니면 다른 월드 효과 위의 단면·금·연기다."""
        effects = self.kill_effects
        to_screen = self.camera.world_to_screen
        triangles = effects.floor_triangles(to_screen) if floor else effects.body_triangles(to_screen)
        if triangles:
            self.renderer.triangles(triangles)

    def draw_world(self):
        position = super().draw_world()
        self.draw_kill_effects(floor=False)
        return position

    def handle_event(self, event):
        if self.encounter_finished() and not (self.hud and self.hud.blocking) and not self.paused:
            p = self.pico
            if event.type in (p.SDL_MOUSEBUTTONDOWN, p.SDL_MOUSEBUTTONUP):
                return
            if event.type in (p.SDL_KEYDOWN, p.SDL_KEYUP) and event.key not in (p.SDLK_F5, p.SDLK_ESCAPE, p.SDLK_F10, p.SDLK_q):
                return
        super().handle_event(event)

    def sync_held_enemy(self):
        """피니셔에 붙잡힌 주 대상의 높이와 자세를 적 렌더에 전달한다."""
        cast = self.break_assault
        height = cast.victim_lift_pixels if cast else None
        view = self.encounter_view
        view.show_melee_cues = view.show_result = cast is None
        mesh = view.humanoid_mesh
        paired = (cast is not None and cast.motion == KATANA_MOTION and mesh is not None
                  and "assault_victim" in mesh.durations)
        # 맞물린 피해 동작은 처음부터 재생하고 몸의 높이도 동작이 정한다.
        view.held_enemy = None if height is None or paired else (cast.target_id, height)
        if mesh is not None:
            mesh.held_enemy_id = cast.target_id if paired or height is not None else None
            mesh.held_motion_seconds = cast.motion_seconds if paired else None

    def draw_world_overlays(self):
        if self.encounter_view:
            self.encounter_view.draw_overlay()

    def draw_targets(self):
        self.enemy_stream_budget.reset()
        if self.encounter_view:
            self.sync_held_enemy()
            self.encounter_view.hit_reactions = self.gun_hit_reactions
            self.encounter_view.death_styles = self.death_styles
            self.draw_kill_effects(floor=True)
            with self.timings.scope("combat.enemies.draw"):
                self.encounter_view.draw(
                    self.encounter, self.target_flash, self.window_size,
                    player_position_m=self.controller.position_m, locked_id=self.hud.selected_target_id,
                    break_assault_hint=bool(self.break_assault_settings),
                    shadow_opacity=self.style["shadow_opacity"] if self.show_shadow else 0,
                    shadow_softness_pixels=self.style.get("shadow_softness_pixels", 5))

    def exit(self):
        try:
            try:
                if self.encounter_view:
                    self.encounter_view.close()
            finally:
                super().exit()
        finally:
            if self.report_path:
                path = self.report_path.with_name(self.report_path.stem + "_encounter.json")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps({"version": "1.5", "trace": self.encounter_trace,
                    "enemy_rendering": self.encounter_view.primitives.stats if self.encounter_view else None},
                                           ensure_ascii=False, indent=2), encoding="utf-8")
