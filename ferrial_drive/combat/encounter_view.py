"""교전용 스프라이트·기본 도형·공격 표현. 판정은 EnemyEncounter가 소유한다."""

from collections import Counter
from contextlib import ExitStack
from itertools import groupby
from math import sin

import numpy as np

from ferrial_drive.ui.components import Rect
from ferrial_drive.rendering.crowd_backend import resolve_crowd_backend
from ferrial_drive.rendering.enemy_part_batch import EnemyUpscaleScratch
from ferrial_drive.rendering.primitive_batch import PrimitiveBatch, fill_circle_rows
from .geometry import Vec2
from .camera import LookAheadCamera
from .attack_telegraph import cue_glint
from .enemy_encounter import ENEMY_KINDS
from .enemy_storage import EnemyView
from .training_ground import GroundProjection


ENEMY_VIEW_MARGIN_PIXELS = 200
MIN_ARRAY_CULL_ENEMIES = 64
BODY_RUN_WINDOW = 16
CROWD_ATLAS = "crowd_atlas"
HUMANOID_MESH = "humanoid_mesh"
# 소형 적 3D 인스턴스 메시(SmallMeshView)로 그리는 행. 아틀라스·스프라이트 경로를 거치지 않는다.
SMALL_MESH = "small_mesh"
ENEMY_LAYER_ORDER = {kind: index for index, kind in enumerate(ENEMY_KINDS)}


def use_shared_frame(enemy, player_position_m, locked_id, distance_m):
    if distance_m is None or player_position_m is None or enemy.enemy_id == locked_id:
        return False
    if isinstance(enemy, EnemyView):
        x, y = enemy.position_xy
    else:
        position = enemy.position_m
        x, y = position.x, position.y
    dx = x - player_position_m[0]
    dy = y - player_position_m[1]
    return dx * dx + dy * dy > distance_m * distance_m


MELEE_CUE_COLOR = "#FF4A32"
MELEE_CUE_BURST_SECONDS = .15
MELEE_CUE_HEAD_RATIO = .9
MELEE_CUE_CULL_MARGIN_PIXELS = 4


class EncounterView:
    def __init__(self, renderer, camera, projection, *, backend="auto", draw_projectiles=None, draw_melee=None):
        self.renderer, self.camera, self.projection = renderer, camera, projection
        self.primitives = PrimitiveBatch(renderer, backend=backend)
        self.draw_projectiles = draw_projectiles
        self.draw_melee = draw_melee
        self.melee_strokes = []
        self.sprites = {}
        self.humanoid_mesh = None
        self.small_mesh = None
        # 적 ID → 바닥에서 띄워 그릴 높이(확대 1 기준 화면 픽셀). 낙하 등장 연출이 채운다. 그림자는 바닥에 남는다.
        # 개별 그리기 경로에서만 적용한다(대량 배열 경로는 적이 많은 교전용이라 쓰지 않는다).
        self.lift_pixels = {}
        # 피니셔에 붙잡혀 떠 있는 적과 확대 전 높이(픽셀). (적 ID, 높이) 또는 None
        self.held_enemy = None
        # 피니셔처럼 플레이어가 무적인 구간에는 근접 신호를 숨긴다.
        self.show_melee_cues = True
        # 연출이 결정타를 보여 주는 동안에는 결과 패널을 미룬다.
        self.show_result = True
        # 총에 맞은 적의 점멸·튕김 상태(GunHitReactions). 없으면 본체를 그대로 그린다.
        self.hit_reactions = None
        self.death_styles = None
        self.crowd_atlas = None
        self.crowd_arrays = None
        if resolve_crowd_backend()[0] == "arrays":
            from .crowd_array_view import CrowdArrayPath
            self.crowd_arrays = CrowdArrayPath()
        self.batch_crowd_atlas = True
        self.upload_crowd_frame = False
        self.compute_crowd_frame = False
        self.force_crowd_layers = False
        self.upscale_scratch = None
        self.batch_enemy_parts = True
        self.batch_enemy_shadows = True
        self.deferred_enemy_enabled = False
        self.deferred_enemy_screen_depth = False
        self.deferred_enemy_batch_upload = True
        self.deferred_enemy_cache_keypose_samples = False
        self.deferred_enemy_keypose_samples_fp16 = False
        self.deferred_enemy_keypose_samples_offsets = False
        self.deferred_pbr = self.deferred_box_shadows = None
        self.show_enemy_labels = False
        self.show_test_status = True
        self.render_probe = None
        # 적 역할 규칙의 임시 바닥 표시(EnemyRoleOverlay). 역할 AI 독립 테스트만 설정한다.
        self.role_overlay = None

    def point(self, position_m, height_pixels=0):
        x, y = self.projection.project((position_m.x, position_m.y))
        return self.camera.world_to_screen((x, y - height_pixels))

    def visible_enemies(self, enemies, window_size, *, encounter=None, candidate_margin=0):
        width, height = window_size
        margin = ENEMY_VIEW_MARGIN_PIXELS + candidate_margin
        # 역변환 반올림으로 경계 기체를 잃지 않도록 후보만 1px 넓게 잡는다.
        left, top = self.projection.unproject(self.camera.screen_to_world((-margin - 1, -margin - 1)))
        right, bottom = self.projection.unproject(
            self.camera.screen_to_world((width + margin + 1, height + margin + 1)))
        batch = getattr(encounter, "movement_batch", None)
        if batch is not None and len(encounter.enemies) >= MIN_ARRAY_CULL_ENEMIES:
            storage = encounter.enemies.storage
            rows = batch.visible_rows(storage, left, top, right, bottom)
            if type(self.camera) is LookAheadCamera and type(self.projection) is GroundProjection:
                for index, x, foot in batch.project_rows(storage, rows, self.projection, self.camera):
                    if -margin <= x <= width + margin and -margin <= foot <= height + margin:
                        yield storage.views[index], x, foot
                return
            for index in rows:
                enemy = storage.views[index]
                x, foot = self.point(enemy.position_m)
                if -margin <= x <= width + margin and -margin <= foot <= height + margin:
                    yield enemy, x, foot
            return
        for enemy in enemies:
            position = enemy.position_m
            if not (left <= position.x <= right and top <= position.y <= bottom):
                continue
            if not enemy.alive and enemy.death_remaining_seconds <= 0:
                continue
            x, foot = self.point(position)
            if -margin <= x <= width + margin and -margin <= foot <= height + margin:
                yield enemy, x, foot

    def polygon(self, points, color, opacity=1):
        for first, second in zip(points, points[1:] + points[:1]):
            self.primitives.line(*first, *second, color, opacity)

    def prepare_batch_programs(self, sprites):
        for sprite in sprites.values():
            if sprite.part_counts:
                if self.upscale_scratch is None and self.batch_enemy_parts:
                    self.upscale_scratch = EnemyUpscaleScratch(self.renderer.pico)
                sprite.prepare_batch_programs(self.upscale_scratch, bodies=self.batch_enemy_parts,
                                              shadows=self.batch_enemy_shadows)

    def prepare_combat_objects(self):
        """첫 교전 프레임과 인간형의 첫 등장에서 만들던 객체를 미리 만든다. 조건은 _draw와 같다."""
        native = getattr(self.renderer.pico, "fdrive_native_gl", None) is not None
        if native and self.compute_crowd_frame and self.batch_crowd_atlas and self.crowd_atlas is not None:
            self.crowd_atlas.ensure_compute_frame()
        if native and self.crowd_atlas is not None:
            self.crowd_atlas.prepare_flash()
        if self.humanoid_mesh is not None and self.humanoid_mesh.use_instances:
            self.humanoid_mesh.prepare_instances()

    def draw(self, encounter, flashes, window_size, *, shadow_opacity=0, shadow_softness_pixels=0,
             player_position_m=None, locked_id=None, break_assault_hint=False):
        with self.primitives.frame():
            self.primitives.stats["sprite_draws"] = 0
            self.primitives.stats["part_draws"] = 0
            self.primitives.stats["shadow_draws"] = 0
            self.primitives.stats["shadow_groups"] = 0
            self.primitives.stats["near_shadow_batch_submits"] = 0
            self.primitives.stats["fallback_poses"] = 0
            self.primitives.stats["shared_frame_draws"] = 0
            self.primitives.stats["crowd_atlas_draws"] = 0
            self.primitives.stats["crowd_atlas_batched_bodies"] = 0
            self.primitives.stats["pbr_pose_requests"] = 0
            self.primitives.stats["batched_bodies"] = 0
            self.primitives.stats["body_batch_submits"] = 0
            self.primitives.stats.update(deferred_bodies=0, deferred_surface_submits=0, deferred_light_submits=0,
                                         deferred_shadow_submits=0, deferred_gpu_bytes=0)
            if self.deferred_enemy_screen_depth:
                self.primitives.stats.update(deferred_depth_submits=0, deferred_depth_bodies=0,
                                             deferred_depth_tested_tiles=0, deferred_depth_bytes=0,
                                             deferred_instance_uploads=0, deferred_instance_upload_bytes=0,
                                             deferred_keypose_cached_tiles=0, deferred_keypose_buffer_bytes=0,
                                             deferred_keypose_bytes_per_sample=0)
            else:
                for key in ("submits", "bodies", "tested_tiles", "bytes"):
                    self.primitives.stats.pop("deferred_depth_" + key, None)
                for key in ("deferred_instance_uploads", "deferred_instance_upload_bytes",
                            "deferred_keypose_cached_tiles", "deferred_keypose_buffer_bytes",
                            "deferred_keypose_bytes_per_sample"):
                    self.primitives.stats.pop(key, None)
            self.primitives.stats["enemy_motions"] = {}
            with ExitStack() as scope:
                self._draw(encounter, flashes, window_size, shadow_opacity, shadow_softness_pixels,
                           player_position_m, locked_id, break_assault_hint, scope)

    def close(self):
        try:
            for sprite in self.sprites.values():
                sprite.close()
            self.sprites.clear()
        finally:
            if self.humanoid_mesh is not None:
                self.humanoid_mesh.close()
                self.humanoid_mesh = None
            if self.small_mesh is not None:
                self.small_mesh.close()
                self.small_mesh = None
            if self.crowd_atlas is not None:
                self.crowd_atlas.close()
                self.crowd_atlas = None
            if self.deferred_pbr is not None:
                self.deferred_pbr.close()
                self.deferred_pbr = None
            if self.deferred_box_shadows is not None:
                self.deferred_box_shadows.close()
                self.deferred_box_shadows = None
            if self.upscale_scratch is not None:
                self.upscale_scratch.close()
                self.upscale_scratch = None
            self.primitives.close()

    def _draw(self, encounter, flashes, window_size, shadow_opacity, shadow_softness_pixels,
              player_position_m, locked_id, break_assault_hint=False, scope=None):
        probe = self.render_probe
        r, zoom = self.primitives, self.camera.zoom
        width, height = window_size
        phase_names = {"move": "이동", "windup": "준비", "active": "공격", "recovery": "회수",
                       "stagger": "피격", "break": "Break"}
        self.melee_strokes.clear()
        labels = []
        break_labels = []
        placed = []
        humanoids = []
        mesh = self.humanoid_mesh
        if mesh is not None:
            mesh.begin_frame(encounter.elapsed_seconds + encounter.reaction_elapsed_seconds)
        small = self.small_mesh
        if small is not None:
            small.begin_frame(encounter.elapsed_seconds + encounter.reaction_elapsed_seconds, self.hit_reactions,
                              self.death_styles)
            small.held_enemy_id = self.held_enemy[0] if self.held_enemy is not None else None
        shared_radius = encounter.settings.get("rendering", {}).get("shared_frame_distance_m")
        instance_batches = (scope is not None and self.batch_crowd_atlas and self.crowd_atlas is not None
                            and getattr(self.renderer.pico, "fdrive_native_gl", None) is not None)
        compute = instance_batches and self.compute_crowd_frame
        layered = self.force_crowd_layers
        margin = ENEMY_VIEW_MARGIN_PIXELS
        bounds = (-margin, -margin, width + margin, height + margin)
        if probe:
            probe.mark("initialize")
        selection = None
        if compute and layered and self.crowd_arrays is not None and self.crowd_arrays.supports(self, encounter):
            frame_owner = self.crowd_atlas.ensure_compute_frame()
            selection = self.crowd_arrays.select(self, encounter, frame_owner, window_size, margin,
                player_position_m, locked_id, shared_radius, use_shared_frame, HUMANOID_MESH, CROWD_ATLAS,
                small_marker=SMALL_MESH)
            # 개별 렌더 적만 행으로 만들었다. 이미 그리기 순서다.
            placed, humanoids = selection.individual, selection.humanoids
        else:
            lifts = self.lift_pixels
            for enemy, x, foot in self.visible_enemies(encounter.enemies.values(), window_size, encounter=encounter,
                                                       candidate_margin=1 if compute else 0):
                lift = lifts.get(enemy.enemy_id, 0) if lifts else 0
                reaction = self.hit_reactions.reactions.get(enemy.enemy_id) if self.hit_reactions else None
                if reaction is not None:
                    offset = self.hit_reactions.offset(reaction)
                    x, foot = x + offset.x * zoom, foot + offset.y * zoom
                kind = enemy.profile.kind
                if kind == "humanoid" and mesh is not None:
                    sprite, playback, shared = None, None, HUMANOID_MESH
                elif kind == "small" and small is not None:
                    sprite, playback, shared = None, None, SMALL_MESH
                else:
                    sprite = self.sprites.get(kind)
                    playback = sprite.playback(enemy) if sprite else None
                    shared = bool(sprite and sprite.part_counts and
                                  use_shared_frame(enemy, player_position_m, locked_id, shared_radius))
                    if lift and sprite and sprite.part_counts:
                        # 떠 있는 적은 위치를 그대로 받는 공유 프레임으로 그린다(바닥 위치 기준 아틀라스·몸체 묶음 제외).
                        shared = True
                    elif shared and self.crowd_atlas and self.crowd_atlas.supports(kind, playback):
                        shared = CROWD_ATLAS
                if compute and (shared != CROWD_ATLAS or self.show_enemy_labels or enemy.phase == "active"):
                    if not (bounds[0] <= x <= bounds[2] and bounds[1] <= foot <= bounds[3]):
                        continue
                if shared == HUMANOID_MESH:
                    humanoids.append(enemy)
                placed.append((foot, x, enemy, sprite, playback, shared))
        if probe:
            probe.mark("visible_playback_classify")
        if (not placed and not (selection is not None and len(selection))
                and not encounter.projectiles and encounter.result == "running"):
            r.stats["placed_enemies"] = 0
            r.stats.update(crowd_frame_uploads=0, crowd_frame_instances=0, crowd_frame_submits=0,
                           crowd_compute_dispatches=0, crowd_compute_input_bytes=0, crowd_layered_body_submits=0,
                           humanoid_mesh_draws=0)
            self.pending_overlay = encounter, width, break_assault_hint
            return
        if humanoids:
            mesh.prepare_all(humanoids)
        if small is not None:
            small.prune({row[2].eid for row in placed if row[-1] == SMALL_MESH})
        if probe:
            probe.mark("humanoid_poses")
        if selection is None:
            if layered:
                placed.sort(key=lambda row: (ENEMY_LAYER_ORDER[row[2].profile.kind], row[0]))
            else:
                placed.sort(key=lambda row: row[0])
        r.stats["placed_enemies"] = len(placed if selection is None else selection)
        r.stats["crowd_array_path"] = int(selection is not None)
        if probe:
            probe.mark("sort")
        requests = {}
        for _, _, enemy, sprite, playback, shared in placed:
            if sprite is not None and sprite.part_counts and shared not in (CROWD_ATLAS, HUMANOID_MESH):
                priorities = requests.setdefault(enemy.profile.kind, ([], [], []))
                priority = 0 if enemy.enemy_id == locked_id else 2 if shared else 1
                priorities[priority].append(playback)
        for kind, (locked, near, far) in requests.items():
            r.stats["pbr_pose_requests"] += len(locked) + len(near) + len(far)
            self.sprites[kind].prepare_frame(locked + near + far)
        if probe:
            probe.mark("near_pose_requests")
        if self.role_overlay is not None:
            self.role_overlay.draw(self, encounter)
        for index, (foot, x, enemy, sprite, playback, shared) in enumerate(placed):
            if sprite is not None and sprite.part_counts and shared not in (CROWD_ATLAS, HUMANOID_MESH):
                # 떠 있는 적은 바닥 위치로 그리는 공유 아틀라스로 넘기지 않고 대체 자세로라도 띄워 그린다.
                lifted = bool(self.lift_pixels) and enemy.enemy_id in self.lift_pixels
                has_atlas = (not lifted and self.crowd_atlas is not None
                             and self.crowd_atlas.supports(enemy.profile.kind, playback))
                display = sprite.display_playback(playback, allow_fallback=not has_atlas)
                r.stats["fallback_poses"] += display != playback
                if display is None and has_atlas:
                    placed[index] = foot, x, enemy, sprite, playback, CROWD_ATLAS
                else:
                    placed[index] = foot, x, enemy, sprite if display is not None else None, display, shared
        frame = None
        if probe:
            probe.mark("fallback_selection")
        r.stats.update(crowd_frame_uploads=0, crowd_frame_instances=0, crowd_frame_submits=0,
                       crowd_compute_dispatches=0, crowd_compute_input_bytes=0, crowd_layered_body_submits=0,
                       humanoid_mesh_draws=0)
        if selection is not None:
            frame, shadow_count, placed = self.crowd_arrays.submit(selection, placed, self.crowd_atlas,
                frame_owner, scope, zoom, shadow_opacity > 0, bounds)
            if frame is not None:
                r.stats.update(crowd_frame_uploads=frame.uploads, crowd_frame_instances=frame.instances,
                               crowd_compute_dispatches=frame.dispatches,
                               crowd_compute_input_bytes=frame.upload_bytes)
        elif compute and any(row[-1] == CROWD_ATLAS for row in placed):
            if layered and not self.show_enemy_labels:
                runs = (rows for kind, rows in groupby(
                    placed, lambda row: row[2].profile.kind if row[-1] == CROWD_ATLAS else None) if kind is not None)
            else:
                runs = self._compute_crowd_runs(placed)
            frame, shadow_count = self.crowd_atlas.prepare_compute(
                scope, runs, zoom, shadow_opacity > 0, bounds, sort_shadows=layered)
            r.stats.update(crowd_frame_uploads=frame.uploads, crowd_frame_instances=frame.instances,
                           crowd_compute_dispatches=frame.dispatches, crowd_compute_input_bytes=frame.upload_bytes)
        elif instance_batches and self.upload_crowd_frame:
            crowd = [row for row in placed if row[-1] == CROWD_ATLAS]
            if crowd:
                shadow_count = self.crowd_atlas.prepare_instances(scope, crowd, zoom, shadow_opacity > 0)
                frame = self.crowd_atlas.frame
                r.stats.update(crowd_frame_uploads=frame.uploads, crowd_frame_instances=frame.instances)
        if probe:
            probe.mark("crowd_buffer_prepare")
        if shadow_opacity > 0:
            shadow_groups = {}
            crowd_shadows = []
            mesh_shadows = []
            small_shadows = []
            batch_mesh_shadows = layered and mesh is not None and mesh.use_instances
            for row in placed:
                foot, x, enemy, sprite, playback, shared = row
                if shared == SMALL_MESH:
                    small_shadows.append(row)
                    r.stats["shadow_draws"] += 1
                elif shared == HUMANOID_MESH:
                    if batch_mesh_shadows:
                        mesh_shadows.append(row)
                    else:
                        if r.count:
                            r.flush()
                        mesh.draw_shadow(enemy, x, foot, zoom, shadow_opacity, shadow_softness_pixels)
                    r.stats["shadow_draws"] += 1
                elif shared == CROWD_ATLAS:
                    if frame is None and enemy.alive:
                        crowd_shadows.append((enemy.profile.kind, playback[1], x, foot, sprite.scale * zoom,
                                              max(4, enemy.profile.hit_radius_pixels * .45 * zoom), playback))
                elif sprite is not None and sprite.part_counts:
                    pose = sprite.ground_shadow_pose(playback)
                    kind = enemy.profile.kind
                    shadow_groups.setdefault((kind, pose, shared is True), []).append((x, foot))
                elif enemy.alive:
                    r.circle(x, foot, max(4, enemy.profile.hit_radius_pixels * .45 * zoom),
                             "#0A1015", shadow_opacity * .55)
            if r.count:
                r.flush()
            if small_shadows:
                small.draw_shadows(small_shadows, zoom, shadow_opacity)
            if mesh_shadows:
                if probe:
                    probe.mark("shadow_grouping_and_flush")
                mesh.draw_shadows(mesh_shadows, zoom, shadow_opacity, shadow_softness_pixels)
            if frame is not None:
                frame.draw(self.crowd_atlas.texture, 0, shadow_count, round(max(0, min(1, shadow_opacity))*255))
                r.stats["shadow_draws"] += shadow_count
            if crowd_shadows:
                r.stats["shadow_draws"] += self.crowd_atlas.draw_shadows(
                    crowd_shadows, shadow_opacity, batched=self.batch_crowd_atlas)
            near_shadows = {}
            for (kind, pose, shared), placements in shadow_groups.items():
                if not shared and self.batch_enemy_shadows:
                    near_shadows.setdefault(kind, []).append((pose, placements))
                    continue
                sprite = self.sprites[kind]
                r.stats["shadow_draws"] += sprite.draw_ground_shadows(
                    pose, placements, zoom, shadow_opacity, shadow_softness_pixels, shared_frame=shared)
            if self.deferred_enemy_enabled and near_shadows:
                if self.deferred_box_shadows is None:
                    from ferrial_drive.rendering.enemy_shadow_batch import EnemyBoxMask
                    self.deferred_box_shadows = EnemyBoxMask(self.renderer.pico)
                mask = self.deferred_box_shadows
                r.stats["shadow_draws"] += mask.draw(near_shadows, self.sprites, zoom, shadow_opacity, window_size)
                r.stats["deferred_shadow_submits"] = mask.submits
                r.stats["deferred_gpu_bytes"] += mask.storage_bytes
            else:
                for kind, groups in near_shadows.items():
                    count, submits = self.sprites[kind].draw_near_shadows(groups, zoom, shadow_opacity, shadow_softness_pixels)
                    r.stats["shadow_draws"] += count
                    r.stats["near_shadow_batch_submits"] += submits
            r.stats["shadow_groups"] = len(shadow_groups)
        if probe:
            probe.mark("shadow_submit")
        if self.lift_pixels:
            # 낙하 등장 중인 적은 그림자를 바닥에 그린 뒤 본체만 띄운다. 몸체 묶음 준비보다 먼저 옮긴다.
            # 발끝까지 화면 위쪽 밖에 있는 몸체는 보이지 않으므로 그리지 않는다(화면 밖 좌표가 몸체 묶음 준비를 깨뜨린다).
            lifts = self.lift_pixels
            placed = [(row[0] - lifts[enemy_id] * zoom, *row[1:])
                      if (enemy_id := getattr(row[2], "enemy_id", None)) in lifts else row for row in placed]
            placed = [row for row in placed if row[0] >= 0 or getattr(row[2], "enemy_id", None) not in lifts]
        self._select_shared_bodies(placed)
        body_requests = {}
        for foot, x, enemy, sprite, playback, shared in placed:
            if self.batch_enemy_parts and sprite is not None and sprite.part_counts and not shared:
                motion, direction, seconds = playback
                bank = sprite.part_clip(motion, direction)[-1]
                body_requests.setdefault(enemy.profile.kind, []).append((enemy.enemy_id, motion, bank, seconds, x, foot))
        prepared = {}
        if probe:
            probe.mark("body_requests")
        deferred = {}
        if self.deferred_enemy_enabled and body_requests:
            screen_depth = self.deferred_enemy_screen_depth
            batch_upload = screen_depth and self.deferred_enemy_batch_upload
            cache_samples = batch_upload and self.deferred_enemy_cache_keypose_samples
            sample_fp16 = cache_samples and self.deferred_enemy_keypose_samples_fp16
            sample_offsets = sample_fp16 and self.deferred_enemy_keypose_samples_offsets
            current = self.deferred_pbr
            if current is not None:
                keypose = current.keypose_buffer
                current_mode = (current.depth is not None, current.instance_buffer is not None,
                                keypose is not None, keypose is not None and keypose.fp16,
                                current.keypose_samples_offsets)
                if current_mode != (screen_depth, batch_upload, cache_samples, sample_fp16, sample_offsets):
                    current.close()
                    self.deferred_pbr = None
            if self.deferred_pbr is None:
                from ferrial_drive.rendering.enemy_deferred_pbr import EnemyDeferredPbr
                self.deferred_pbr = EnemyDeferredPbr(self.renderer.pico, screen_depth=screen_depth,
                    batch_upload=batch_upload, cache_keypose_samples=cache_samples, keypose_samples_fp16=sample_fp16,
                    keypose_samples_offsets=sample_offsets)
            ranks = {row[2].enemy_id: len(placed) - index for index, row in enumerate(placed)} if screen_depth else None
            deferred = self.deferred_pbr.prepare(body_requests, self.sprites, zoom, body_depth_ranks=ranks)
            r.stats["deferred_bodies"] = len(deferred)
            r.stats["deferred_surface_submits"] = self.deferred_pbr.surface_submits
            r.stats["deferred_light_submits"] = self.deferred_pbr.light_submits
            r.stats["deferred_gpu_bytes"] += self.deferred_pbr.storage_bytes
            if screen_depth:
                r.stats.update(deferred_depth_submits=self.deferred_pbr.depth_submits,
                               deferred_depth_bodies=self.deferred_pbr.depth_bodies,
                               deferred_depth_tested_tiles=self.deferred_pbr.depth_tested_tiles,
                               deferred_depth_bytes=self.deferred_pbr.depth.storage_bytes,
                               deferred_instance_uploads=self.deferred_pbr.instance_uploads,
                               deferred_instance_upload_bytes=self.deferred_pbr.instance_upload_bytes,
                               deferred_keypose_cached_tiles=self.deferred_pbr.keypose_cached_tiles,
                               deferred_keypose_buffer_bytes=(self.deferred_pbr.keypose_buffer.storage_bytes
                                                             if cache_samples else 0),
                               deferred_keypose_bytes_per_sample=(self.deferred_pbr.keypose_buffer.sample_bytes
                                                                  if cache_samples else 0))
        for kind, requests in body_requests.items():
            if deferred:
                requests = [request for request in requests if request[0] not in deferred]
            sprite = self.sprites[kind]
            if len(requests) >= 2:
                if self.upscale_scratch is None:
                    self.upscale_scratch = EnemyUpscaleScratch(sprite.resource.pico)
                prepared.update(sprite.prepare_bodies(requests, zoom, scratch=self.upscale_scratch,
                                                      direct_sheet=True))
                r.stats["body_batch_submits"] += sprite.body_batch.submits
        r.stats["batched_bodies"] = len(prepared)
        if probe:
            probe.mark("near_body_prepare")
        if layered:
            before_bodies = frame.submits if frame is not None else 0
            bodies = {kind: list(rows) for kind, rows in groupby(placed, lambda row: row[2].profile.kind)}
            projectiles = {kind: [] for kind in ENEMY_KINDS}
            for owner_id, tx, ty, x, y in self._visible_projectiles(encounter, window_size, include_owner=True):
                owner = encounter.enemies.get(owner_id)
                projectiles[owner.profile.kind if owner is not None else "medium"].append((tx, ty, x, y))
            if probe:
                probe.mark("layer_projectile_grouping")
            for kind in ENEMY_KINDS:
                if probe:
                    probe.kind = kind
                self.melee_strokes.clear()
                ranged_effects = []
                self._draw_bodies(bodies.get(kind, ()), encounter, flashes, zoom, prepared, labels, break_labels,
                                  deferred, ranged_effects=ranged_effects)
                for x, y, radius in ranged_effects:
                    r.circle(x, y, radius, "#FFF1C4")
                self._draw_attack_effects(projectiles[kind])
            if frame is not None:
                r.stats["crowd_layered_body_submits"] = frame.submits - before_bodies
        else:
            self._draw_bodies(placed, encounter, flashes, zoom, prepared, labels, break_labels, deferred)
            self._draw_attack_effects(self._visible_projectiles(encounter, window_size))
        if frame is not None:
            r.stats["crowd_frame_submits"] = frame.submits
        self._draw_hit_flashes(placed, zoom)
        bar_width = 66 * zoom
        self._draw_melee_cues(encounter, zoom, window_size)
        if probe:
            probe.mark("body_and_effect_submit")
        for enemy, x, top, color, phase in labels:
            r.rect(Rect(x - bar_width / 2, top, bar_width, 4 * zoom), "#24313D")
            r.rect(Rect(x - bar_width / 2, top, bar_width * enemy.health / enemy.profile.health, 4 * zoom), color)
            r.text(f"{enemy.profile.name} {enemy.enemy_id} · {phase_names[phase]}", x, top - 20 * zoom,
                   "small", color, align="center")
        for x, top in break_labels:
            r.text("Break", x, top, "small", "#FFE1B0", align="center")
        # 안내 띠와 결과 문구는 월드 블러 밖에서 그린다(draw_overlay).
        self.pending_overlay = encounter, width, break_assault_hint

    def draw_overlay(self):
        """월드 필터가 끝난 뒤 테스트 안내 띠와 결과 문구를 선명하게 그린다."""
        pending, self.pending_overlay = getattr(self, "pending_overlay", None), None
        if pending is None:
            return
        encounter, width, break_assault_hint = pending
        r = self.primitives
        if self.show_test_status and self.show_result:
            self._draw_test_status(encounter, width, break_assault_hint)
        if encounter.result != "running" and self.show_result:
            r.rect(Rect(width / 2 - 240, 215, 480, 110), "#101D2B", .95)
            text = "훈련 완료 · 적 전멸" if encounter.result == "victory" else "기체 파괴 · 훈련 종료"
            r.text(text, width / 2, 240, "body", "#F1DBB2", align="center")
            r.text("F5 재시작 · Esc 메뉴 · F10 종료", width / 2, 282, "small", "#CADAE4", align="center")
        # 묶음은 flush에서 제출된다. 월드 필터 밖에서 바로 내보낸다.
        r.flush()

    def _draw_melee_cues(self, encounter, zoom, window_size=None):
        """카운터할 수 있는 근접 공격의 센서 섬광. 신호 직후 크게 터지고 타격까지 서서히 꺼진다.

        적마다 선 10개 → 큰 원 → 작은 원 순서의 행을 numpy로 한 번에 만들어 붙인다.
        window_size가 있으면 섬광 최대 범위가 캔버스 밖인 적은 건너뛴다."""
        r = self.primitives
        if not self.show_melee_cues:
            return
        cues = []
        for enemy in encounter.melee_cues():
            profile = enemy.profile
            burst, fade = cue_glint(profile, enemy.remaining_seconds, MELEE_CUE_BURST_SECONDS)
            if fade <= 0:
                continue
            size = (.45 + .55 * fade) * zoom
            x, foot = self.point(enemy.position_m)
            y = foot + self._head_offset_pixels(profile) * zoom
            reach = (34 + 76 * burst) * size
            big = (11 + 17 * burst) * size
            if window_size is not None:
                # 선 길이·원 반지름 중 큰 값에 선 굵기 오프셋(2)·끝 정사각형·반올림 여유를 더한다.
                extent = max(reach, big) + MELEE_CUE_CULL_MARGIN_PIXELS
                if (x + extent < 0 or x - extent > window_size[0]
                        or y + extent < 0 or y - extent > window_size[1]):
                    continue
            cues.append((x, y, reach, fade, burst, big, (4 + 7 * burst) * size))
        if not cues:
            return
        if r.backend == "immediate":
            self._draw_melee_cues_immediate(cues)
            return
        circles = [(max(24, round(big * 2)), max(24, round(small * 2))) for *_, big, small in cues]
        starts = np.zeros(len(cues) + 1, dtype=np.intp)
        np.cumsum([10 + a + b for a, b in circles], out=starts[1:])
        rows = np.zeros((starts[-1], 12), dtype=np.float32)
        x, y, reach, fade = (np.array([cue[index] for cue in cues], dtype=np.float64) for index in (0, 1, 2, 3))
        # 적별 10행: 오프셋 -2..2마다 가로선, 세로선 순서.
        offsets = np.array((-2, -1, 0, 1, 2))
        spread = np.abs(offsets)
        opacity = ((1 - .3 * spread) * fade[:, None])
        length = reach[:, None] * (1 - .22 * spread)
        colors = r.rgba_columns(MELEE_CUE_COLOR, opacity.ravel()).reshape(len(cues), 5, 4)
        lines = np.empty((len(cues), 5, 2, 9), dtype=np.float64)
        lines[:, :, 0, 0] = np.round(x[:, None] - length) + .5
        lines[:, :, 0, 1] = np.round(y[:, None] + offsets) + .5
        lines[:, :, 0, 2] = np.round(x[:, None] + length) + .5
        lines[:, :, 0, 3] = np.round(y[:, None] + offsets) + .5
        lines[:, :, 1, 0] = np.round(x[:, None] + offsets) + .5
        lines[:, :, 1, 1] = np.round(y[:, None] - length * .4) + .5
        lines[:, :, 1, 2] = np.round(x[:, None] + offsets) + .5
        lines[:, :, 1, 3] = np.round(y[:, None] + length * .4) + .5
        lines[:, :, :, 4:8] = colors[:, :, None, :]
        lines[:, :, :, 8] = 1
        for index, start in enumerate(starts[:-1]):
            rows[start:start + 10, :9] = lines[index].reshape(10, 9)
        for index, (cue, (big_segments, small_segments)) in enumerate(zip(cues, circles)):
            cx, cy, _, cue_fade, burst, big, small = cue
            at = starts[index] + 10
            big_color = r.rgba_columns(MELEE_CUE_COLOR, [(.6 + .3 * burst) * cue_fade])[0]
            fill_circle_rows(rows[at:at + big_segments], cx, cy, big, big_segments, big_color)
            at += big_segments
            small_color = r.rgba_columns("#FFFFFF", [cue_fade])[0]
            fill_circle_rows(rows[at:at + small_segments], cx, cy, small, small_segments, small_color)
        r.append_rows(rows)

    def _draw_melee_cues_immediate(self, cues):
        """행 버퍼가 없는 즉시 백엔드용 기존 경로."""
        r = self.primitives
        for x, y, reach, fade, burst, big, small in cues:
            for offset in (-2, -1, 0, 1, 2):
                opacity = (1 - .3 * abs(offset)) * fade
                length = reach * (1 - .22 * abs(offset))
                r.line(x - length, y + offset, x + length, y + offset, MELEE_CUE_COLOR, opacity)
                r.line(x + offset, y - length * .4, x + offset, y + length * .4, MELEE_CUE_COLOR, opacity)
            r.circle(x, y, big, MELEE_CUE_COLOR, (.6 + .3 * burst) * fade)
            r.circle(x, y, small, "#FFFFFF", fade)

    def _head_offset_pixels(self, profile):
        """접지점에서 머리 부근까지의 화면 높이(확대 전, 위쪽이 음수)."""
        if profile.kind == "humanoid" and self.humanoid_mesh is not None:
            return self.humanoid_mesh.bounds[1] * MELEE_CUE_HEAD_RATIO
        if profile.kind == "small" and self.small_mesh is not None:
            return self.small_mesh.head_pixels
        sprite = self.sprites.get(profile.kind)
        bounds = sprite.reference_body_bounds() if sprite is not None else None
        return bounds[1] * MELEE_CUE_HEAD_RATIO if bounds is not None else -profile.height_pixels

    def _draw_test_status(self, encounter, width, break_assault_hint):
        enemies = encounter.enemies
        alive = encounter.movement_batch.living_count(enemies.storage)
        r = self.primitives
        r.rect(Rect(width / 2 - 270, 164, 540, 32), "#101D2B", .85)
        total = getattr(enemies, "total_count", len(enemies))
        remaining = f"남은 적 {alive}/{total}"
        status = (f"{remaining} · F11 제압 · C Break Assault" if break_assault_hint
                  else f"COMBAT TEST v1.5 · {remaining}")
        r.text(f"{status} · F5 재시작", width / 2, 170, "small", "#D5E3EF", align="center")

    def _draw_attack_effects(self, segments):
        r = self.primitives
        if self.melee_strokes and self.draw_melee is not None:
            self.draw_melee(self.melee_strokes, r.flush)
        if self.draw_projectiles is not None and segments:
            self.draw_projectiles(segments, r.flush)
        else:
            for tx, ty, x, y in segments:
                r.line(tx, ty, x, y, "#FF8173")
                r.rect(Rect(x - 2, y - 2, 4, 4), "#FFE1B0")

    def _visible_projectiles(self, encounter, window_size, *, include_owner=False):
        group = encounter.projectiles
        batch = getattr(encounter, "movement_batch", None)
        if (batch is not None and len(group) >= 24 and type(self.camera) is LookAheadCamera
                and type(self.projection) is GroundProjection):
            yield from batch.visible_projectiles(group, self.projection, self.camera, window_size,
                                                 include_owner=include_owner)
            return
        width, height = window_size
        for bullet in group:
            position = bullet.position_m
            x, y = self.point(position, 48)
            tx, ty = self.point(position - bullet.direction * 4, 48)
            if ((x < -3 and tx < -3) or (x > width + 3 and tx > width + 3)
                    or (y < -3 and ty < -3) or (y > height + 3 and ty > height + 3)):
                continue
            yield (bullet.owner, tx, ty, x, y) if include_owner else (tx, ty, x, y)

    def _draw_bodies(self, placed, encounter, flashes, zoom, prepared, labels, break_labels, deferred, *,
                     ranged_effects=None):
        r = self.primitives
        mesh = self.humanoid_mesh
        if self.held_enemy is not None:
            # 본체만 띄우고 그림자는 접지점에 남긴다.
            placed = self._lift_held_enemy(placed, zoom)
        small_rows = [row for row in placed if row[-1] == SMALL_MESH] if self.small_mesh is not None else ()
        if small_rows:
            # 소형 메시는 기체끼리 깊이 버퍼로 가리므로 한 번에 그리고, 총구·공격 효과·라벨만 행마다 처리한다.
            if r.count:
                r.flush()
            self.small_mesh.draw_bodies(small_rows, zoom)
            for row in small_rows:
                self._draw_enemy(row, encounter, flashes, zoom, prepared, labels, break_labels, deferred,
                                 ranged_effects=ranged_effects, mesh_painted=True)
            placed = [row for row in placed if row[-1] != SMALL_MESH]
            if not placed:
                return
        if (ranged_effects is not None and mesh is not None and mesh.use_instances
                and len(placed) >= 2 and placed[0][-1] == HUMANOID_MESH):
            if r.count:
                r.flush()
            mesh.draw_bodies(placed, zoom)
            for row in placed:
                self._draw_enemy(row, encounter, flashes, zoom, prepared, labels, break_labels, deferred,
                                 ranged_effects=ranged_effects, mesh_painted=True)
            return
        for pose, items, _ in self._body_runs(placed, zoom, separate_effects=ranged_effects is not None):
            if pose is None:
                for row in items:
                    self._draw_enemy(row, encounter, flashes, zoom, prepared, labels, break_labels, deferred,
                                     ranged_effects=ranged_effects)
                continue
            if pose == CROWD_ATLAS:
                self._draw_crowd_bodies(items, zoom, ranged_effects=ranged_effects)
                continue
            sprite, kind, motion, direction, index = pose
            if r.count:
                r.flush()
            sprite.shared_frames().draw_bodies(sprite.part_clip(motion, direction), index, items, sprite.scale * zoom)
            count = len(items)
            r.stats["shared_frame_draws"] += count
            r.stats["sprite_draws"] += count
            r.stats["part_draws"] += count
            motions = r.stats["enemy_motions"]
            key = f"{kind}/{motion}"
            motions[key] = motions.get(key, 0) + count

    def _draw_hit_flashes(self, placed, zoom):
        """맞은 적의 윤곽을 흰빛으로 덧그린다. 점멸이 짧아 앞뒤 겹침은 다시 정렬하지 않는다."""
        reactions = self.hit_reactions
        if reactions is None or not reactions.reactions:
            return
        atlas, mesh, flashed = self.crowd_atlas, self.humanoid_mesh, []
        humanoids = []
        for foot, x, enemy, sprite, playback, shared in placed:
            reaction = reactions.reactions.get(getattr(enemy, "enemy_id", None))
            level = reactions.flash_level(reaction) if reaction is not None else 0
            if level <= 0:
                continue
            if shared == HUMANOID_MESH:
                if mesh is not None:
                    humanoids.append((enemy, x, self._lifted_foot(enemy, foot, zoom), level))
            elif (atlas is not None and sprite is not None and playback is not None
                  and atlas.supports(enemy.profile.kind, playback)):
                flashed.append((enemy.profile.kind, playback, x, self._lifted_foot(enemy, foot, zoom),
                                sprite.scale * zoom, level))
        if not flashed and not humanoids:
            return
        if self.primitives.count:
            self.primitives.flush()
        if flashed:
            atlas.draw_flashes(flashed)
        for enemy, x, foot, level in humanoids:
            mesh.draw_flash(enemy, x, foot, zoom, level)
        self.primitives.stats["hit_flashes"] = len(flashed) + len(humanoids)

    def _lifted_foot(self, enemy, foot, zoom):
        """피니셔에 붙잡힌 적은 본체 패스에서 띄운 높이를 따른다."""
        if self.held_enemy is not None and self.held_enemy[0] == enemy.enemy_id:
            return foot - self.held_enemy[1] * zoom
        return foot

    def _lift_held_enemy(self, placed, zoom):
        enemy_id, height = self.held_enemy
        return [(row[0] - height * zoom, *row[1:]) if getattr(row[2], "enemy_id", None) == enemy_id else row
                for row in placed]

    def _draw_crowd_bodies(self, rows, zoom, *, ranged_effects=None):
        r = self.primitives
        if r.count:
            r.flush()
        placements = []
        motions = r.stats["enemy_motions"]
        streamed = self.crowd_atlas.active_frame() is not None
        count = 0
        rows = list(rows)
        if rows and type(rows[0][2]).__name__ == "CrowdSegment":
            # 배열 경로는 구간 통계를 한 번에 더하고 공격 중인 적만 행으로 받는다.
            for row in rows:
                segment = row[2]
                count += segment.count
                for key, amount in segment.motions.items():
                    motions[key] = motions.get(key, 0) + amount
                if ranged_effects is not None:
                    for foot, x, enemy, sprite, playback, _ in segment.active:
                        muzzles = self._crowd_muzzles(enemy, sprite, playback, x, foot, zoom)
                        self._draw_active_attack(enemy, zoom, muzzles, None, ranged_effects)
            rows = ()
        for foot, x, enemy, sprite, playback, _ in rows:
            kind = enemy.profile.kind
            count += 1
            if not streamed:
                placements.append((kind, playback, x, foot, sprite.scale * zoom))
            if ranged_effects is not None and enemy.alive and enemy.phase == "active":
                muzzles = self._crowd_muzzles(enemy, sprite, playback, x, foot, zoom)
                self._draw_active_attack(enemy, zoom, muzzles, None, ranged_effects)
            key = f"{kind}/{playback[0]}"
            motions[key] = motions.get(key, 0) + 1
        if streamed:
            self.crowd_atlas.draw_body_range(count)
        else:
            self.crowd_atlas.draw_bodies(placements)
        r.stats["crowd_atlas_draws"] += count
        r.stats["crowd_atlas_batched_bodies"] += count
        r.stats["sprite_draws"] += count

    def _compute_crowd_runs(self, placed, *, separate_effects=False):
        """CPU 본체 패스가 사용하는 연속 군집과 개별 제출 경계를 넘긴다."""
        for crowd, rows in groupby(placed, lambda row: row[-1] == CROWD_ATLAS):
            if not crowd:
                continue
            for batch, batch_rows in groupby(rows, lambda row:
                    self._shared_body_key(row, separate_effects=separate_effects) == CROWD_ATLAS):
                if batch:
                    yield batch_rows
                else:
                    for row in batch_rows:
                        yield (row,)

    def _body_runs(self, placed, zoom, *, separate_effects=False):
        pending = []
        for pose, rows in groupby(placed, lambda row: self._shared_body_key(row, separate_effects=separate_effects)):
            if pose is None or pose == CROWD_ATLAS:
                yield from pending
                pending.clear()
                yield pose, rows, None
                continue
            sprite, _, motion, direction, index = pose
            points = [(row[1], row[0]) for row in rows]
            clip = sprite.part_clip(motion, direction)
            span = sprite.shared_frames().body_horizontal_span(clip, index, points, sprite.scale * zoom)
            if span is None or len(pending) == BODY_RUN_WINDOW:
                yield from pending
                pending.clear()
            if span is None:
                yield pose, points, None
                continue
            left, right = span
            # 그 사이의 다른 텍스처가 덮는 픽셀을 건너뛸 수 있을 때만 앞으로 당긴다.
            for i in range(len(pending) - 1, -1, -1):
                previous, positions, (xmin, xmax) = pending[i]
                if previous == pose:
                    positions.extend(points)
                    pending[i] = previous, positions, (min(xmin, left), max(xmax, right))
                    break
                if left < xmax and xmin < right:
                    pending.append((pose, points, span))
                    break
            else:
                pending.append((pose, points, span))
        yield from pending

    def _shared_body_key(self, row, *, separate_effects=False):
        _, _, enemy, sprite, playback, shared = row
        if type(enemy).__name__ == "CrowdSegment":
            return CROWD_ATLAS
        # 공격 효과·디버그 표시·개별 기체를 경계로 원래의 가림 순서를 보존한다.
        if self.show_enemy_labels or sprite is None:
            return None
        if shared == CROWD_ATLAS and self.batch_crowd_atlas and (separate_effects or enemy.phase != "active"):
            return CROWD_ATLAS
        if shared is not True or enemy.phase == "active":
            return None
        motion, direction, seconds = playback
        return sprite, enemy.profile.kind, motion, direction, sprite.shared_frame_index(motion, direction, seconds)

    def _select_shared_bodies(self, placed):
        """실제 중복이 있는 중간 자세만 개별 포즈 텍스처에 저장한다."""
        candidates = {}
        for index, row in enumerate(placed):
            if row[-1] is True and row[3] is not None and row[3].shared_pose_fps is not None:
                pose = self._shared_body_key(row)
                candidates[index] = None if pose is None else pose[1:]
        counts = Counter(candidates.values())
        for index, pose in candidates.items():
            if pose is None or counts[pose] == 1:
                placed[index] = (*placed[index][:-1], False)

    def _draw_enemy(self, row, encounter, flashes, zoom, prepared, labels, break_labels, deferred, *,
                    ranged_effects=None, mesh_painted=False):
        foot, x, enemy, sprite, playback, shared = row
        r = self.primitives
        profile = enemy.profile
        y = foot - profile.height_pixels * zoom
        sprite_top = None
        muzzles = ()
        motion = None
        mesh_body = shared in (HUMANOID_MESH, SMALL_MESH)
        if sprite is not None or mesh_body:
            if r.count:
                r.flush()
            if shared == SMALL_MESH:
                small = self.small_mesh
                clip = small.playback(enemy)[0]
                motion = "move" if clip == "walk" else clip
                if self.show_enemy_labels:
                    sprite_top = foot + small.bounds[1] * zoom
                r.stats["small_mesh_draws"] = r.stats.get("small_mesh_draws", 0) + 1
            elif mesh_body:
                mesh = self.humanoid_mesh
                motion, muzzles = mesh.draw_body(enemy, x, foot, zoom, paint=not mesh_painted)
                if self.show_enemy_labels:
                    sprite_top = foot + mesh.bounds[1] * zoom
                r.stats["humanoid_mesh_draws"] += 1
            elif shared == CROWD_ATLAS:
                motion = playback[0]
                sprite_top = self.crowd_atlas.draw(profile.kind, playback, x, foot, sprite.scale * zoom)
                if enemy.phase == "active":
                    muzzles = self._crowd_muzzles(enemy, sprite, playback, x, foot, zoom)
                r.stats["crowd_atlas_draws"] += 1
            else:
                record = deferred.get(enemy.enemy_id)
                sprite_top, muzzles, motion = sprite.draw(enemy, x, foot, zoom, playback=playback, shared_frame=shared,
                    prepared=prepared.get(enemy.enemy_id), resolved=(self.deferred_pbr.copy, record) if record else None)
                r.stats["shared_frame_draws"] += shared
                r.stats["part_draws"] += bool(sprite.part_counts)
            r.stats["sprite_draws"] += not mesh_body
            key = f"{profile.kind}/{motion}"
            motions = r.stats["enemy_motions"]
            motions[key] = motions.get(key, 0) + 1
            if not enemy.alive:
                if self.show_enemy_labels and motion == "break" and enemy.death_remaining_seconds > .52 * sprite.death_seconds:
                    break_labels.append((x, sprite_top - 14 * zoom))
                return
        if not enemy.alive:
            opacity = enemy.death_remaining_seconds / encounter.death_seconds
            size = profile.hit_radius_pixels * zoom
            split = (1 - opacity) * size * .4
            for sign in (-1, 1):
                r.rect(Rect(x + (sign - 1) * size / 2 + sign * split, y - size / 2,
                            size * .85, size), profile.color, opacity)
            return
        color = "#FFFFFF" if flashes.get(enemy.enemy_id, 0) else profile.color
        placeholder = sprite is None and not mesh_body
        if placeholder:
            facing = Vec2(*self.projection.project((enemy.facing.x, enemy.facing.y))).normalized(Vec2(-1, 0))
            # 준비 시 무기를 뒤로 당기고 공격 시 뻗어 별도 바닥 경고 없이 읽게 한다.
            extension = -12 if enemy.phase == "windup" else 30 if enemy.phase == "active" else 8
            muzzle_x = x + facing.x * (35 + extension) * zoom
            muzzle_y = y + facing.y * (35 + extension) * zoom
            self.draw_placeholder(enemy, facing, x, foot, y, zoom, color)
            if enemy.attack_kind != "melee":
                r.line(x, y, muzzle_x, muzzle_y, "#FFF0CE")
        if enemy.phase == "active" and (not mesh_body or motion in ("attack", "fire")):
            muzzle = (muzzle_x, muzzle_y) if placeholder else None
            self._draw_active_attack(enemy, zoom, muzzles, muzzle, ranged_effects)
        if self.show_enemy_labels:
            top = y - (56 if profile.kind in ("humanoid", "drone") else 38) * zoom
            phase = "move" if motion == "move" else "stagger" if motion == "hit" else enemy.phase
            labels.append((enemy, x, top if sprite_top is None else sprite_top - 7 * zoom, color, phase))

    @staticmethod
    def _crowd_muzzles(enemy, sprite, playback, x, foot, zoom):
        if enemy.attack_kind == "melee":
            return ()
        motion, direction, seconds = playback
        scale = sprite.scale * zoom
        if sprite.part_counts:
            scale *= sprite.resource.data["pixel_scale"]
        return sprite.muzzles(f"{motion}/{direction}", sprite.frame_index(motion, direction, seconds),
                              x, foot, scale)

    def _draw_active_attack(self, enemy, zoom, muzzles, fallback_muzzle, ranged_effects):
        profile = enemy.profile
        if enemy.attack_kind == "melee":
            position = enemy.position_m
            origin = self.point(position, 48)
            tip = self.point(position + enemy.facing * profile.melee_reach_m, 48)
            progress = min(1., max(0., 1 - enemy.remaining_seconds / profile.active_seconds))
            self.melee_strokes.append((origin, tip, progress, zoom))
            return
        radius = 4 * zoom
        if not muzzles:
            point = fallback_muzzle
            if point is None:
                point = self.point(enemy.position_m + enemy.facing * (profile.radius_m + .5), 48)
            muzzles, radius = (point,), 7 * zoom
        for x, y in muzzles:
            if ranged_effects is None:
                self.primitives.circle(x, y, radius, "#FFF1C4")
            else:
                ranged_effects.append((x, y, radius))

    def draw_placeholder(self, enemy, facing, x, foot, y, zoom, color):
        r = self.primitives
        bob = sin(enemy.travel_m * 1.7) * 4 * zoom if enemy.phase == "move" else 0
        r.line(x - 15 * zoom, foot, x + 15 * zoom, foot, "#0A1015", .7)
        if enemy.profile.kind == "small":
            size = 23 * zoom
            side = Vec2(-facing.y, facing.x)
            center = Vec2(x, y)
            points = tuple((p.x, p.y) for p in (center + facing * size,
                center - facing * (size * .6) + side * size, center - facing * (size * .6) - side * size))
            self.polygon(points, color)
            for sign in (-1, 1):
                r.line(x + sign * 12 * zoom, y, x + sign * 26 * zoom, foot + bob, color)
        elif enemy.profile.kind == "drone":
            # 동체와 좌우 덕트팬. 지면선과 떨어진 높이로 부양을 표시한다.
            hover = y - 18 * zoom + bob
            r.rect(Rect(x - 20 * zoom, hover - 16 * zoom, 40 * zoom, 30 * zoom), color, .9)
            for sign in (-1, 1):
                r.rect(Rect(x + sign * 34 * zoom - 12 * zoom, hover - 6 * zoom, 24 * zoom, 14 * zoom), "#5F717C")
        elif enemy.profile.kind == "medium":
            r.rect(Rect(x - 30 * zoom, y - 19 * zoom, 60 * zoom, 38 * zoom), color, .85)
            for sign in (-1, 1):
                r.rect(Rect(x + sign * 23 * zoom - 6 * zoom, y + 20 * zoom,
                            12 * zoom, max(5, foot - y - 20 * zoom)), "#5F717C")
        else:
            r.rect(Rect(x - 23 * zoom, y - 23 * zoom + bob, 46 * zoom, 46 * zoom), color, .9)
            r.rect(Rect(x - 11 * zoom, y - 43 * zoom + bob, 22 * zoom, 18 * zoom), color)
            for sign in (-1, 1):
                step = sin(enemy.travel_m * 1.7) * sign * 7 * zoom
                r.rect(Rect(x + (sign * 13 - 6) * zoom, y + 26 * zoom,
                            12 * zoom, max(6, foot - y - 26 * zoom + step)), "#6D7E8C")
                r.rect(Rect(x + (sign * 32 - 6) * zoom, y - 15 * zoom,
                            12 * zoom, 38 * zoom), color, .85)
