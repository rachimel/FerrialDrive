"""소형 적(r28) 전투 상태를 3D 인스턴스 메시의 행(클립·시각·방향·피격)으로 바꾼다.

재생 규칙은 소형 아틀라스(`EnemySprite.playback`)와 같은 상태 판정을 쓴다. 그리기는
`rendering.small_enemy_mesh.SmallEnemyMeshBatch`가 하고, 이 모듈은 창·실행 루프를 열지 않는다.
"""

import json
from math import atan2, cos, hypot, pi, radians, sin

import numpy as np

from ferrial_drive.rendering.small_enemy_mesh import (CAMERA_ELEVATION_DEGREES, PIXELS_PER_METER, ROLES, ROW_FLOATS,
                                                      SmallEnemyMeshBatch, load_blockout, load_part_mesh,
                                                      load_pose_table, retarget_pose_table)
from .attack_telegraph import windup_progress
from .enemy_storage import EnemyView

ATTACK_PHASES = ("windup", "active", "recovery")
# 공격 단계 → (클립, 시작 비율, 끝 비율). 클립 길이에 대한 비율이며 Unreal 클립 구간에 맞춰 설정으로 바꾼다.
DEFAULT_ATTACK_CLIPS = {
    "melee": (("windup", 0., 1.), ("attack", 0., 1.), ("recovery", 0., 1.)),
    "ranged": (("fire", 0., 0.), ("fire", 0., .35), ("fire", .35, 1.)),
}
HELD_POSE_FRACTION = .45
DEFAULT_TRANSITION_SECONDS = .08
DEFAULT_STRIDE_M = 18.
DEFAULT_DEATH_CLIP = "death"
DEFAULT_WALK_CLIP = "walk"


def load_death_types(path):
    """처치 연출 유형(cut·blast·delayed·heavy) → 사망 클립 대응표. 파일이 없으면 모두 기본 클립이다."""
    if path is None or not path.is_file():
        return DEFAULT_DEATH_CLIP, {}
    data = json.loads(path.read_text(encoding="utf-8"))
    default = data.get("default_clip", DEFAULT_DEATH_CLIP)
    styles = data.get("kill_styles", {})
    if not isinstance(default, str) or not isinstance(styles, dict) or not all(
            isinstance(clip, str) for clip in styles.values()):
        raise ValueError(f"사망 유형 대응표 형식이 잘못됐다: {path}")
    return default, dict(styles)


def load_walk_types(path):
    """역할 → 걷기 클립과 클립별 모델 보폭(m/주기). 파일이 없으면 모든 역할이 기본 클립이다."""
    if path is None or not path.is_file():
        return DEFAULT_WALK_CLIP, {}, {}
    data = json.loads(path.read_text(encoding="utf-8"))
    default = data.get("default_clip", DEFAULT_WALK_CLIP)
    roles, strides = data.get("roles", {}), data.get("stride_model_m", {})
    if (not isinstance(default, str) or not isinstance(roles, dict) or not isinstance(strides, dict)
            or not all(isinstance(clip, str) for clip in roles.values())
            or not all(isinstance(value, (int, float)) and value > 0 for value in strides.values())):
        raise ValueError(f"걷기 유형 대응표 형식이 잘못됐다: {path}")
    return default, dict(roles), {clip: float(value) for clip, value in strides.items()}


def role_of(profile):
    """역할이 없으면 원거리 공격을 쓰는 기체는 ranged, 나머지는 assault 상체를 쓴다."""
    if profile.role in ROLES:
        return profile.role
    return "ranged" if profile.uses_ranged else "assault"


def model_yaw(fx, fy):
    """교전 방향(+y 화면 아래) → 모델 yaw(+y 북쪽=화면 위, 라디안)."""
    return atan2(-fy, fx)


class SmallMeshView:
    def __init__(self, pico, config, base, lighting):
        """config: 교전 설정의 `rendering.small_runtime_mesh`. 경로는 base(교전 설정 폴더) 기준이다.

        `part_mesh`({"lower": npz, "textures": {basecolor, normal, energy}, "uppers": {역할: {"mesh", "textures"}}})가
        있으면 하체(와 지정한 역할의 상체)를 텍스처 강체 부품 메시로
        바꾸고, 블록아웃은 역할별 상체만 준다. `part_mesh`의 pose_table·walk_types·death_types가 있으면 새 하체로
        구운 표를 그대로 쓰고, 없으면 블록아웃 포즈 표를 새 하체의 관절 위치로 리타깃한다."""
        blockout = load_blockout(base / config["blockout"])
        geometry = blockout
        part = config.get("part_mesh")
        # 로컬 에셋(Git 제외)이 없으면 블록아웃 하체로 돌아간다.
        if part and not (base / part["lower"]).is_file():
            part = None
        if part:
            textures = {kind: base / path for kind, path in part["textures"].items()}
            # 역할별 부품 상체(`uppers`)는 파일이 있는 역할만 쓰고, 나머지 역할은 블록아웃 상체를 쓴다.
            uppers = {role: {"mesh": base / info["mesh"],
                             "textures": {kind: base / path for kind, path in info["textures"].items()}}
                      for role, info in part.get("uppers", {}).items() if (base / info["mesh"]).is_file()}
            geometry = load_part_mesh(base / part["lower"], blockout, textures, uppers)
            native = part.get("pose_table")
            if native and (base / native).is_file():
                config = dict(config, **{key: part[key] for key in ("pose_table", "walk_types", "death_types")
                                         if key in part})
            else:
                native = None
        table = config.get("pose_table")
        pose_table = load_pose_table(base / table) if table and (base / table).is_file() else None
        if pose_table is not None and geometry is not blockout and not (part and native):
            pose_table = (retarget_pose_table(pose_table[0], blockout, geometry), *pose_table[1:])
        self.pose_source = "pose_table" if pose_table is not None else "procedural"
        self.display_scale = float(config.get("display_scale", 1.))
        self.stride_m = float(config.get("stride_m", DEFAULT_STRIDE_M))
        self.transition_seconds = float(config.get("transition_seconds", DEFAULT_TRANSITION_SECONDS))
        types = config.get("death_types")
        self.death_default, self.death_clips = load_death_types(base / types if types else None)
        walks = config.get("walk_types")
        self.walk_default, self.walk_clips, strides = load_walk_types(base / walks if walks else None)
        # stride_m은 기본 걷기 한 주기의 게임 거리다. 다른 걷기는 모델 보폭 비율만큼 늘이거나 줄인다.
        reference = strides.get(self.walk_default)
        self.walk_strides = {clip: self.stride_m * value / reference for clip, value in strides.items()} if reference else {}
        clips = config.get("attack_clips", {})
        self.attack_clips = {kind: tuple(tuple(span) for span in clips.get(kind, spans))
                             for kind, spans in DEFAULT_ATTACK_CLIPS.items()}
        if not (0 < self.display_scale and 0 < self.stride_m and 0 < self.transition_seconds):
            raise ValueError("소형 메시 배율·보폭·전환 시간은 양수여야 한다.")
        self.batch = SmallEnemyMeshBatch(
            pico, geometry, detail=int(config.get("detail", 1)), shadow_proxy=True, shadow_depth=True,
            shadow_divisor=2, indexed=True, bone_pass=True, direct_body=True, backface_cull=True,
            pose_table=pose_table, lighting=lighting, material_pbr=config.get("material_pbr"),
            energy_color=(part or {}).get("energy_color"))
        try:
            for name in (self.walk_default, *self.walk_clips.values(), "hit", "break", self.death_default,
                         *self.death_clips.values(),
                         *(span[0] for spans in self.attack_clips.values() for span in spans)):
                if name not in self.batch.clip_index:
                    raise ValueError(f"소형 메시 포즈 표에 클립이 없다: {name}")
            self.bounds = self._screen_bounds(geometry)
            self.head_pixels = self._head_pixels(geometry)
        except BaseException:
            self.batch.close()
            raise
        self.hit_reactions = None
        self.death_styles = {}
        self.jolt_pixels = 1.
        self.held_enemy_id = None
        self.elapsed_seconds = 0.
        self.states = {}
        self.counts = (0, 0, 0, 0)
        self.draws = 0

    @property
    def death_seconds(self):
        """사망 상태 유지 시간. 가장 긴 사망 클립을 끝까지 재생한다."""
        seconds = self.batch.clip_seconds
        return max(seconds[name] for name in (self.death_default, *self.death_clips.values()))

    def death_clip(self, enemy_id):
        """처치 연출 유형에 맞는 사망 클립. 유형을 모르면 기본 클립이다."""
        return self.death_clips.get(self.death_styles.get(enemy_id), self.death_default)

    def _screen_bounds(self, geometry):
        """쉬는 자세의 모든 방향에서 화면 범위(왼쪽, 위, 폭, 높이; 발밑 기준 px, 줌 1)."""
        low, high = geometry.bounds
        corners = np.array([(x, y, z) for x in (low[0], high[0]) for y in (low[1], high[1]) for z in (low[2], high[2])])
        e = radians(CAMERA_ELEVATION_DEGREES)
        xs, ups = [], []
        for yaw in np.linspace(0, 2 * pi, 16, endpoint=False):
            c, s = cos(yaw), sin(yaw)
            x = corners[:, 0] * c - corners[:, 1] * s
            y = corners[:, 0] * s + corners[:, 1] * c
            xs.append(x)
            ups.append(y * sin(e) + corners[:, 2] * cos(e))
        xs, ups = np.concatenate(xs), np.concatenate(ups)
        scale = PIXELS_PER_METER * self.display_scale
        left, right = xs.min() * scale, xs.max() * scale
        # 세로 중심은 몸통(몸체·상체 본) 높이에 둔다. 표적 표시가 범위 중심(top + height/2)을 쓴다.
        # 긴 차체가 돌 때의 위아래 끝까지 덮도록 중심에서 대칭으로 넓힌다.
        torso = np.isin(geometry.attributes[:, 0], (0, geometry.attributes[:, 0].max()))
        z = geometry.positions[torso, 2]
        center = (z.min() + z.max()) / 2 * cos(e)
        half = max(ups.max() - center, center - ups.min())
        top = -(center + half) * scale
        return float(left), float(top), float(right - left), float(2 * half * scale)

    def _head_pixels(self, geometry):
        """발밑에서 머리(하체+돌격 상체의 최고점)까지의 화면 높이(위쪽이 음수, 줌 1). 근접 예고 신호 위치."""
        top = 0.
        for group in ("lower", "assault"):
            start, count = geometry.ranges[group]
            top = max(top, float(geometry.positions[start:start + count, 2].max()))
        return -top * cos(radians(CAMERA_ELEVATION_DEGREES)) * PIXELS_PER_METER * self.display_scale

    def begin_frame(self, elapsed_seconds, hit_reactions=None, death_styles=None):
        """death_styles: 적 ID → 처치 연출 유형(`kill_effects.choose_style` 결과)."""
        self.elapsed_seconds = elapsed_seconds
        self.hit_reactions = hit_reactions
        self.death_styles = death_styles if death_styles is not None else {}
        if hit_reactions is not None:
            self.jolt_pixels = max(1e-6, hit_reactions.style["jolt_pixels"])

    def _clip_length(self, name):
        return self.batch.clip_seconds[name]

    def playback(self, enemy):
        """(클립, 클립 안 시각(초), 모델 yaw(라디안))."""
        if isinstance(enemy, EnemyView):
            fx, fy = enemy.facing_xy
            mx, my = enemy.locomotion_xy
        else:
            fx, fy = enemy.facing.x, enemy.facing.y
            mx, my = enemy.locomotion_step_m.x, enemy.locomotion_step_m.y
        yaw = model_yaw(fx, fy)
        phase = enemy.phase
        if not enemy.alive:
            clip = self.death_clip(enemy.enemy_id)
            elapsed = max(0., self.death_seconds - enemy.death_remaining_seconds)
            return clip, min(elapsed, self._clip_length(clip)), yaw
        if self.held_enemy_id is not None and enemy.enemy_id == self.held_enemy_id:
            return "hit", self._clip_length("hit") * HELD_POSE_FRACTION, yaw
        if phase == "break":
            elapsed = max(0., enemy.break_duration_seconds - enemy.remaining_seconds)
            return "break", min(elapsed, self._clip_length("break")), yaw
        if enemy.knockback_remaining_seconds > 0:
            ratio = 1 - enemy.knockback_remaining_seconds / enemy.knockback_duration_seconds
            return "hit", max(0., ratio) * self._clip_length("hit"), yaw
        moving = hypot(mx, my) > 1e-6
        walking_recovery = (phase == "recovery" and enemy.attack_kind == "ranged" and moving
                            and enemy.profile.recovery_seconds - enemy.remaining_seconds >= .12)
        if phase in ATTACK_PHASES and not walking_recovery:
            kind = "ranged" if enemy.attack_kind == "ranged" else "melee"
            index = ATTACK_PHASES.index(phase)
            clip, first, last = self.attack_clips[kind][index]
            if phase == "windup":
                progress = windup_progress(enemy.profile, enemy.attack_kind, enemy.remaining_seconds)
            else:
                progress = 1 - enemy.remaining_seconds / getattr(enemy.profile, f"{phase}_seconds")
            ratio = min(1., max(0., progress))
            return clip, (first + (last - first) * ratio) * self._clip_length(clip), yaw
        backwards = mx * fx + my * fy < -1e-6
        if moving and not backwards:
            yaw = model_yaw(mx, my)
        distance = -enemy.locomotion_m if backwards else enemy.locomotion_m
        # 위상은 이동 거리 ÷ 보폭이라 재생 속도가 실제 이동 속도에 비례한다.
        clip = self.walk_clips.get(role_of(enemy.profile), self.walk_default)
        stride = self.walk_strides.get(clip, self.stride_m)
        return clip, distance / stride * self._clip_length(clip), yaw

    def _transition(self, eid, clip, seconds):
        """(이전 클립, 이전 시각, 현재 가중치). 바뀐 순간의 이전 자세를 잡아 두고 전환 시간 동안 섞는다."""
        now = self.elapsed_seconds
        state = self.states.get(eid)
        if state is None:
            self.states[eid] = [clip, seconds, now, clip, seconds, now]
            return clip, seconds, 1.
        current, current_seconds, start, previous, previous_seconds, _ = state
        if clip != current:
            previous, previous_seconds, start = current, current_seconds, now
        state[:] = clip, seconds, start, previous, previous_seconds, now
        t = (now - start) / self.transition_seconds
        if previous == clip or t >= 1:
            return clip, seconds, 1.
        t = max(0., t)
        return previous, previous_seconds, t * t * (3 - 2 * t)

    def _hit(self, enemy):
        """(피격 기울기 방향(모델 라디안), 크기 0~1, 점멸 0~1). 화면 진행 방향을 지면으로 되돌린다."""
        reactions = self.hit_reactions
        reaction = reactions.reactions.get(enemy.enemy_id) if reactions is not None else None
        if reaction is None:
            return 0., 0., 0.
        offset = reactions.offset(reaction)
        direction = reaction.direction
        signed = (offset.x * direction.x + offset.y * direction.y) / self.jolt_pixels
        y_scale = sin(radians(CAMERA_ELEVATION_DEGREES))
        angle = atan2(-direction.y / y_scale, direction.x)
        if signed < 0:
            angle += pi
        return angle, min(1., abs(signed)), reactions.flash_level(reaction)

    def rows(self, placed, zoom):
        """placed: (foot, x, enemy, ...) 행. 역할 순으로 정렬한 float32 행과 역할별 수를 만든다."""
        values = np.zeros((len(placed), ROW_FLOATS), dtype=np.float32)
        roles = np.zeros(len(placed), dtype=np.int64)
        clip_index = self.batch.clip_index
        scale = self.display_scale * zoom
        for i, (foot, x, enemy, *_rest) in enumerate(placed):
            clip, seconds, yaw = self.playback(enemy)
            previous, previous_seconds, weight = self._transition(enemy.eid, clip, seconds)
            angle, amount, flash = self._hit(enemy)
            role = ROLES.index(role_of(enemy.profile))
            roles[i] = role
            values[i] = (x, foot, yaw, scale,
                         clip_index[previous], previous_seconds, clip_index[clip], seconds,
                         weight, role, angle, amount,
                         flash, 0., 0., 0.)
        order = np.argsort(roles, kind="stable")
        self.counts = tuple(int(value) for value in np.bincount(roles, minlength=len(ROLES))[:len(ROLES)])
        return np.ascontiguousarray(values[order])

    def prune(self, alive_ids):
        """화면·교전에서 사라진 기체의 전환 상태를 지운다."""
        for eid in [eid for eid in self.states if eid not in alive_ids]:
            del self.states[eid]

    def draw_shadows(self, placed, zoom, opacity):
        if not placed:
            return
        self.batch.shadow_opacity = opacity
        self.batch.upload_rows(self.rows(placed, zoom))
        self.batch.draw_shadows(self.counts)

    def draw_bodies(self, placed, zoom):
        if not placed:
            return
        self.batch.upload_rows(self.rows(placed, zoom))
        self.batch.draw_bodies(self.counts)
        self.draws += len(placed)

    def gpu_bytes(self):
        return self.batch.gpu_bytes()

    def close(self):
        self.batch.close()
