"""교전 상태를 기존 메카 번들과 독립 PBR 파츠의 재생 시각으로 변환한다."""

from dataclasses import dataclass, field
from functools import lru_cache
import json
from math import hypot, isfinite

from ferrial_drive.animation import ENEMY_PART_COUNT_FPS
from ferrial_drive.assets.catalog import AssetCatalog, read_document
from ferrial_drive.assets.directional import SCREEN_DIRECTIONS
from ferrial_drive.assets.pico_assets import PicoAssetBackend
from .attack_telegraph import windup_progress
from .enemy_encounter import ENEMY_KINDS
from .enemy_storage import EnemyView
from .locomotion import direction_name


ATTACK_PHASES = ("windup", "active", "recovery")
ATTACK_PHASE_INDEX = {phase: index for index, phase in enumerate(ATTACK_PHASES)}
ATTACK_PHASE_SECONDS = tuple(f"{phase}_seconds" for phase in ATTACK_PHASES)
MOTIONS = ("move", "attack", "hit")
PART_DIRECTIONS = ("s", "sw", "w", "nw", "n", "ne", "e", "se")
PRELOAD_DIRECTION_ORDER = ("0", "4", "2", "6", "1", "5", "3", "7")


@dataclass
class EnemySprite:
    resource: object
    scale: float
    stride_m: float
    attack_frames: tuple
    muzzle_offsets: dict
    part_counts: dict | None = None
    attack_motions: dict = field(default_factory=dict)
    part_body_bounds: tuple | None = None
    break_action_motion: str | None = None
    _attack_spans: dict = field(default_factory=dict, init=False, repr=False)
    _move_cycle: float | None = field(default=None, init=False, repr=False)
    _death_cycle: float | None = field(default=None, init=False, repr=False)
    pose_cache: object = field(default=None, init=False, repr=False)
    body_batch: object = field(default=None, init=False, repr=False)
    shadow_batch: object = field(default=None, init=False, repr=False)
    shadow_batch_unavailable: str | None = field(default=None, init=False, repr=False)

    def close(self):
        if self.shadow_batch is not None:
            self.shadow_batch.close()
        if self.body_batch is not None:
            self.body_batch.close()
        if self.pose_cache is not None:
            self.pose_cache.close()
        self.resource.close()

    @property
    def break_motion(self):
        return "break" if self.part_counts or "break/s" in self.resource.clips else "death"

    @property
    def sample_fps(self):
        return self.resource.data["sample_fps"] if self.part_counts else ENEMY_PART_COUNT_FPS

    @property
    def shared_pose_fps(self):
        return self.resource.data.get("shared_pose_fps") if self.part_counts else None

    def frame_count(self, motion, direction="s"):
        if self.part_counts:
            return self.part_counts[motion] * self.sample_fps // ENEMY_PART_COUNT_FPS + 1
        return len(self.resource.clips[f"{motion}/{direction}"].frames)

    @classmethod
    def load(cls, definition, settings, backend):
        scale, stride_m = settings["scale"], settings["stride_m"]
        attack_frames = tuple(settings["attack_frames"])
        sprite = cls(backend.load(read_document(definition)), scale, stride_m, attack_frames,
                     settings.get("muzzle_offsets", {}), attack_motions=settings.get("attack_motions", {}))
        try:
            sprite.validate()
        except BaseException:
            sprite.resource.close()
            raise
        return sprite

    def validate(self):
        if not all(isfinite(v) and v > 0 for v in (self.scale, self.stride_m)):
            raise ValueError("적 스프라이트 배율과 보폭은 양수여야 한다.")
        if self.part_body_bounds is not None and (len(self.part_body_bounds) != 4
                or not all(isfinite(value) for value in self.part_body_bounds)
                or min(self.part_body_bounds[2:]) <= 0):
            raise ValueError("적 본체 범위에 유한한 좌표와 양수 크기가 필요하다.")
        if not isinstance(self.attack_motions, dict):
            raise ValueError("적 공격 모션은 공격 종류별 설정이 필요하다.")
        attacks = [("attack", self.attack_frames)]
        for kind, spec in self.attack_motions.items():
            if (not isinstance(kind, str) or not kind or not isinstance(spec, dict)
                    or not isinstance(spec.get("motion"), str) or not spec["motion"]
                    or not isinstance(spec.get("attack_frames"), (list, tuple))):
                raise ValueError("적 공격 모션에는 이름과 공격·회수 시작 프레임이 필요하다.")
            attacks.append((spec["motion"], spec["attack_frames"]))
        attack_names = {motion for motion, _ in attacks}
        required_motions = {*MOTIONS, self.break_motion, *attack_names}
        if self.break_action_motion is not None:
            if not isinstance(self.break_action_motion, str) or not self.break_action_motion:
                raise ValueError("Break 전용 모션 이름이 필요하다.")
            required_motions.add(self.break_action_motion)
        for motion in required_motions:
            if self.part_counts:
                if self.part_counts.get(motion, 0) < 1 or set(self.resource.data["motions"].get(motion, ())) != set("01234567"):
                    raise ValueError(f"적 파츠의 {motion}에 8방향과 재생 길이가 필요하다.")
            else:
                rows = [self.resource.clips.get(f"{motion}/{direction}") for direction in SCREEN_DIRECTIONS]
                if any(clip is None for clip in rows) or len({(len(clip.frames), clip.fps) for clip in rows}) != 1:
                    raise ValueError(f"적 스프라이트에 {motion}의 동일한 8방향 클립이 필요하다.")
        for motion, cuts in attacks:
            count = self.part_counts[motion] if self.part_counts else self.frame_count(motion)
            if len(cuts) != 2 or any(type(value) is not int for value in cuts) or not 0 < cuts[0] < cuts[1] < count:
                raise ValueError(f"{motion}의 공격·회수 시작 프레임이 동작 범위를 벗어났다.")
        for name, frames in self.muzzle_offsets.items():
            motion, _, direction = name.partition("/")
            if motion not in attack_names or direction not in SCREEN_DIRECTIONS:
                raise ValueError("포구 좌표는 공격 클립에만 연결한다.")
            if len(frames) != self.frame_count(motion, direction) or any(
                    len(point) != 2 or not all(isfinite(v) for v in point)
                    for frame in frames for point in frame):
                raise ValueError("포구 좌표가 프레임과 일치하지 않는다.")

        self._move_cycle = self.duration("move")
        self._death_cycle = self.death_seconds
        self._attack_spans = {None: self._build_attack_spans("attack", self.attack_frames)}
        self._attack_spans.update((kind, self._build_attack_spans(spec["motion"], spec["attack_frames"]))
                                  for kind, spec in self.attack_motions.items())

    def _build_attack_spans(self, motion, cuts):
        end = self.part_counts[motion] if self.part_counts else self.frame_count(motion)
        first, last = cuts
        return motion, ((0, first), (first, last - first), (last, end - last))

    @property
    def death_seconds(self):
        return self.duration(self.break_motion)

    def duration(self, motion):
        if self.part_counts:
            return self.part_counts[motion] / ENEMY_PART_COUNT_FPS
        return self.resource.clips[f"{motion}/s"].duration_ms / 1000

    def reference_body_bounds(self):
        """중립 자세의 8방향 화면 범위를 접지점 기준으로 반환한다."""
        if self.part_counts:
            if self.part_body_bounds is None:
                return None
            return tuple(value * self.scale for value in self.part_body_bounds)
        frames = [self.resource.clips[f"move/{direction}"].frames[0] for direction in SCREEN_DIRECTIONS]
        left = min(-frame.pivot[0] for frame in frames)
        top = min(frame.pivot[1] - frame.rect[3] for frame in frames)
        right = max(frame.rect[2] - frame.pivot[0] for frame in frames)
        bottom = max(frame.pivot[1] for frame in frames)
        return tuple(value * self.scale for value in (left, top, right - left, bottom - top))

    def playback(self, enemy):
        row_backed = isinstance(enemy, EnemyView)
        if row_backed:
            facing = enemy.facing_xy
        else:
            vector = enemy.facing
            facing = vector.x, vector.y
        if not enemy.alive:
            cycle = self._death_cycle if self._death_cycle is not None else self.death_seconds
            return self.break_motion, direction_name(facing), max(0, cycle - enemy.death_remaining_seconds)
        phase_name = enemy.phase
        if phase_name == "break":
            motion = self.break_action_motion or self.break_motion
            duration = self.duration(motion)
            break_seconds = getattr(enemy, "break_duration_seconds", 0) or duration
            elapsed = max(0, break_seconds - enemy.remaining_seconds)
            return motion, direction_name(facing), min(elapsed, duration - 1e-8)
        if enemy.knockback_remaining_seconds > 0:
            fraction = 1 - enemy.knockback_remaining_seconds / enemy.knockback_duration_seconds
            return "hit", direction_name(facing), max(0, fraction) * self.duration("hit")
        if row_backed:
            mx, my = enemy.locomotion_xy
        else:
            movement = enemy.locomotion_step_m
            mx, my = movement.x, movement.y
        walking_recovery = (
            phase_name == "recovery" and enemy.attack_kind == "ranged"
            and enemy.profile.recovery_seconds - enemy.remaining_seconds >= .12
            and hypot(mx, my) > 1e-6
        )
        phase_index = ATTACK_PHASE_INDEX.get(phase_name)
        if phase_index is not None and not walking_recovery:
            kind = enemy.attack_kind
            span = self._attack_spans.get(kind, self._attack_spans.get(None))
            if span is None:
                spec = self.attack_motions.get(kind)
                span = (self._build_attack_spans(spec["motion"], spec["attack_frames"]) if spec else
                        self._build_attack_spans("attack", self.attack_frames))
                self._attack_spans[kind] = span
            motion, ranges = span
            first, length = ranges[phase_index]
            if phase_index:
                duration = getattr(enemy.profile, ATTACK_PHASE_SECONDS[phase_index])
                progress = 1 - enemy.remaining_seconds / duration
            else:
                progress = windup_progress(enemy.profile, kind, enemy.remaining_seconds)
            fraction = min(.999999, max(0, progress))
            return motion, direction_name(facing), (first + length * fraction) / ENEMY_PART_COUNT_FPS
        backwards = mx * facing[0] + my * facing[1] < -1e-6
        distance = -enemy.locomotion_m if backwards else enemy.locomotion_m
        direction = direction_name((mx, my) if not backwards and hypot(mx, my) > 1e-6 else facing)
        cycle = self._move_cycle if self._move_cycle is not None else self.duration("move")
        return "move", direction, (distance / self.stride_m % 1) * cycle

    def frame(self, enemy):
        motion, direction, seconds = self.playback(enemy)
        return f"{motion}/{direction}", self.frame_index(motion, direction, seconds)

    def frame_index(self, motion, direction, seconds):
        return min(self.frame_count(motion, direction) - 1, int(seconds * self.sample_fps + 1e-7))

    def shared_frame_index(self, motion, direction, seconds):
        fps = self.shared_pose_fps
        if fps is None:
            return self.frame_index(motion, direction, seconds)
        index = int(seconds * fps + 1e-7)
        return min(round(self.duration(motion) * fps), index)

    @staticmethod
    @lru_cache(maxsize=256)
    def part_clip(motion, direction):
        index = PART_DIRECTIONS.index(direction)
        return f"{motion}/u{index}l{index}"

    def prepare_frame(self, playbacks):
        if self.resource.stream_budget is None:
            return
        clips = dict.fromkeys(self.part_clip(motion, direction) for motion, direction, _ in playbacks)
        self.resource.prepare_frame(clips, self.resource.data["quality"])

    def display_playback(self, playback, *, allow_fallback=True):
        motion, direction, seconds = playback
        pose = self.resource.display_pose(self.part_clip(motion, direction), seconds, allow_fallback=allow_fallback)
        if pose is None:
            return None
        name, seconds, _ = pose
        return name.rsplit("/", 1)[0], PART_DIRECTIONS[int(name[-1])], seconds

    def ground_shadow_pose(self, playback):
        motion, direction, seconds = playback
        clip = self.part_clip(motion, direction)
        return clip, int(seconds * self.sample_fps + 1e-7) / self.sample_fps

    def draw_ground_shadow(self, shadow_pose, x, foot, zoom, opacity, softness_pixels):
        clip, seconds = shadow_pose
        return self.resource.draw_ground_shadow(clip, seconds, x, foot, self.scale * zoom,
                                                opacity, softness_pixels=softness_pixels, cache_geometry=True)

    def shared_frames(self):
        if self.pose_cache is None:
            from ferrial_drive.rendering.enemy_pose_cache import EnemyPoseCache
            self.pose_cache = EnemyPoseCache(self.resource)
        return self.pose_cache

    def draw_ground_shadows(self, shadow_pose, placements, zoom, opacity, softness_pixels, *, shared_frame=False):
        if shared_frame:
            return self.shared_frames().draw_shadows(shadow_pose, placements, self.scale * zoom, opacity, softness_pixels)
        clip, seconds = shadow_pose
        return self.resource.draw_ground_shadows(clip, seconds, placements, self.scale * zoom,
                                                 opacity, softness_pixels=softness_pixels, cache_geometry=True)

    def _ensure_body_batch(self, scratch):
        if self.body_batch is None:
            from ferrial_drive.rendering.enemy_part_batch import EnemyPartBatch
            self.body_batch = EnemyPartBatch(self.resource, scratch=scratch)

    def prepare_batch_programs(self, scratch, *, bodies, shadows):
        if bodies and not self.resource.paged and self.resource.pbr_lighting:
            self._ensure_body_batch(scratch)
            self.body_batch.prepare_programs()
        shadow = self.resource.shadow_map
        if shadows and shadow is not None and shadow.enabled:
            self._ensure_shadow_batch()

    def prepare_bodies(self, requests, zoom, *, scratch=None, direct_sheet=False):
        self._ensure_body_batch(scratch)
        return self.body_batch.prepare(requests, self.scale * zoom, direct_sheet=direct_sheet)

    def _ensure_shadow_batch(self):
        if self.shadow_batch is None and not self.shadow_batch_unavailable:
            from ferrial_drive.rendering.enemy_shadow_batch import EnemyShadowBatch
            try:
                self.shadow_batch = EnemyShadowBatch(self.resource, reserve=False)
            except RuntimeError as exc:
                self.shadow_batch_unavailable = str(exc)

    def draw_near_shadows(self, groups, zoom, opacity, softness):
        shadow = self.resource.shadow_map
        if shadow is None or not shadow.enabled or opacity <= 0:
            return 0, 0
        if len(groups) >= 2:
            self._ensure_shadow_batch()
            if self.shadow_batch is not None and not self.shadow_batch.texture.value:
                try:
                    self.shadow_batch.reserve()
                except RuntimeError as exc:
                    self.shadow_batch.close()
                    self.shadow_batch = None
                    self.shadow_batch_unavailable = str(exc)
        if self.shadow_batch is not None and self.shadow_batch.texture.value:
            count = self.shadow_batch.draw(groups, self.scale * zoom, opacity, softness)
            return count, self.shadow_batch.submits
        return sum(self.draw_ground_shadows(pose, positions, zoom, opacity, softness)
                   for pose, positions in groups), 0

    def draw(self, enemy, x, foot, zoom, *, playback=None, shared_frame=False, prepared=None, resolved=None):
        motion, direction, seconds = playback if playback is not None else self.playback(enemy)
        name = f"{motion}/{direction}"
        index = self.frame_index(motion, direction, seconds)
        scale = self.scale * zoom
        if self.part_counts:
            clip = self.part_clip(motion, direction)
            if resolved is not None:
                copy, record = resolved
                top = copy(record)
            elif prepared is not None:
                top = self.body_batch.copy(prepared)
            elif shared_frame:
                top = self.shared_frames().draw(clip, self.shared_frame_index(motion, direction, seconds), x, foot, scale)
            else:
                top = self.resource.draw(clip, seconds, x, foot, scale=scale, sample_shadow=False).y
            scale *= self.resource.data["pixel_scale"]
        else:
            y = self.resource.pico.get_canvas_height() - foot
            self.resource.draw(name, index, x, y, scale=scale)
            top = self.resource.target_rect(self.resource.clips[name].frames[index], x, y, scale).y
        return top, self.muzzles(name, index, x, foot, scale), motion

    def muzzles(self, name, index, x, foot, scale):
        offsets = self.muzzle_offsets.get(name)
        return tuple((x + dx * scale, foot + dy * scale) for dx, dy in offsets[index]) if offsets else ()


def load_enemy_part_sprites(path, pico, lighting, settings, timings, stream_budget=None, *, preload=True,
                            cache_mib=None, preload_mib=None, exclude_kinds=()):
    """전투의 적도 플레이어와 동일한 PBR 아틀라스 로더에 올린다."""
    from ferrial_drive.rendering.pico_part_motion import PicoPartMotion

    if not path.is_file():
        return {}
    cache_mib = 48 if cache_mib is None else cache_mib
    if type(cache_mib) is not int or cache_mib < 1:
        raise ValueError("적 기종별 아틀라스 캐시는 1 MiB 이상의 정수여야 한다.")
    if preload_mib is not None and (type(preload_mib) is not int or not 0 <= preload_mib <= cache_mib):
        raise ValueError("적 아틀라스 선적재는 기종별 캐시 범위의 정수 MiB여야 한다.")
    cache_bytes = cache_mib * 1024**2
    preload_bytes = cache_bytes * 3 // 4 if preload_mib is None else preload_mib * 1024**2
    config = json.loads(path.read_text(encoding="utf-8-sig"))
    sprites = {}
    try:
        for kind, row in config["profiles"].items():
            if kind not in ENEMY_KINDS:
                raise ValueError(f"교전 프로필에서 지원하지 않는 적 유형이다: {kind}")
            if kind in exclude_kinds:
                continue
            source = path.parent / row["qualities"][settings.texture_quality]
            bounds = tuple(row["body_bounds"]) if "body_bounds" in row else None
            resource = PicoPartMotion(pico, source, timings=timings, direction_warp=False,
                                      max_directions=32, cache_budget_bytes=cache_bytes,
                                      pbr_lighting=lighting, upscale_aa=settings.upscale_aa)
            sprite = EnemySprite(resource, 1, row["stride_m"], tuple(row["attack_frames"]),
                                row.get("muzzle_offsets", {}), row["frames"], row.get("attack_motions", {}),
                                part_body_bounds=bounds, break_action_motion=row.get("break_action_motion"))
            sprites[kind] = sprite
            if "energy_color" in row:
                color = tuple(row["energy_color"])
                if len(color) != 3 or any(not 0 <= channel <= 1 for channel in color):
                    raise ValueError("적 발광색에는 0~1 범위의 RGB 값 세 개가 필요하다.")
                resource.energy_color = color
            sprite.validate()
            if (not resource.pbr_lighting or resource.data["quality"] != settings.texture_quality
                    or resource.data.get("sample_fps") != 24 or resource.data.get("color_codec") != "bc7_zlib"
                    or resource.data.get("vector_divisor") != 2):
                raise ValueError("적 파츠는 플레이어와 동일한 품질의 BC7·24fps PBR 규격을 사용한다.")
            if stream_budget is not None:
                resource.enable_streaming(stream_budget, *(("move",) if preload else ()))
            if not preload:
                continue
            # 정면·후면은 이동과 공격을 함께, 나머지는 교전 개시 때 많은 이동부터 준비한다.
            motions = dict.fromkeys(("move", "attack", *(spec["motion"] for spec in sprite.attack_motions.values())))
            keys = tuple((motion, direction) for direction in PRELOAD_DIRECTION_ORDER[:2] for motion in motions)
            keys += tuple((motion, direction) for motion in motions for direction in PRELOAD_DIRECTION_ORDER[2:])
            resource.residency.require(keys, preload_limit_bytes=preload_bytes)
            sprite.shared_frames()
    except BaseException:
        for sprite in sprites.values():
            sprite.close()
        raise
    return sprites


def load_enemy_sprites(path, *, exclude_kinds=()):
    """공개 시연은 로컬 에셋이 없어도 기존 도형으로 실행된다."""
    if not path.is_file():
        return {}
    config = json.loads(path.read_text(encoding="utf-8-sig"))
    profiles = {kind: row for kind, row in config["profiles"].items() if kind not in exclude_kinds}
    if not profiles:
        return {}
    catalog = AssetCatalog.load(path.parent / config["catalog"])
    backend = PicoAssetBackend("linear", layers=("body",))
    sprites = {}
    try:
        for kind, row in profiles.items():
            definition = catalog.definitions[row["asset"]]
            if kind not in ENEMY_KINDS or definition.kind != "mech":
                raise ValueError("교전 적 에셋은 지원하는 적 유형의 메카 번들이 필요하다.")
            sprites[kind] = EnemySprite.load(definition, row, backend)
    except BaseException:
        for sprite in sprites.values():
            sprite.resource.close()
        raise
    return sprites
