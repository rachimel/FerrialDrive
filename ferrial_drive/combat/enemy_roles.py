"""소형 무리의 역할 규칙: 돌격 포위·가디언 막·버퍼 강화·지원 역할 위치. 거리 m·시간 초이며 창을 소유하지 않는다.

교전(EnemyEncounter)이 매 갱신 update()를 부르고, 소속 판정은 refresh_seconds 주기로만 다시 계산한다.
판정 결과는 적 ID 집합과 이동 속도 기록으로 남기며, 피해·공격 시간 계산은 배율만 곱한다.
"""

from dataclasses import dataclass, fields
from math import isfinite, radians, tau

import numpy as np


ROLES = ("", "assault", "ranged", "guardian", "buffer")
SUPPORT_ROLES = ("guardian", "buffer")
# 역할 규칙 계산이 필요한 역할. 원거리는 기존 사격 경로만 쓴다.
ACTIVE_ROLES = ("assault", "guardian", "buffer")
# enemy_movement_batch의 목표 모드와 같은 값.
GOAL_NONE, GOAL_SUPPORT, GOAL_SURROUND = 0, 1, 2


@dataclass(frozen=True)
class AssaultSettings:
    # 플레이어 둘레에 돌격 자리를 고르게 나눌 때의 원 반경(m). 근접 공격 시작 거리보다 작게 둔다.
    slot_radius_m: float = 8.
    # 갱신 한 번에 자리 쪽으로 도는 최대 각도.
    max_turn_degrees: float = 45.
    # 갱신 한 번에 목표 지점을 플레이어 쪽으로 당기는 거리(m).
    inward_step_m: float = 25.


@dataclass(frozen=True)
class GuardianSettings:
    # 막 반경. 가디언 중심에서 아군 중심까지의 거리다.
    radius_m: float = 12.
    # 막 안 아군(가디언 자신 포함)이 받는 원거리 피해 배율. 근접·미사일 폭발은 줄이지 않는다.
    ranged_damage_multiplier: float = .5


@dataclass(frozen=True)
class BufferSettings:
    radius_m: float = 15.
    speed_multiplier: float = 1.3
    # 근접 예고 신호 이전의 준비 구간과 원거리 준비 시간에 곱한다. 신호 구간(카운터 타이밍)은 줄이지 않는다.
    windup_multiplier: float = .75
    recovery_multiplier: float = .75
    # 버퍼만 플레이어에게 더 가까이 붙어 포위한 돌격까지 강화가 닿게 한다. 가디언은 support 값을 쓴다.
    min_player_distance_m: float = 12.


@dataclass(frozen=True)
class SupportSettings:
    refresh_seconds: float = .25
    # 지원 역할이 따라갈 아군을 찾는 반경.
    flock_radius_m: float = 45.
    # 아군 무게중심에서 플레이어 반대쪽으로 물러서는 거리.
    rear_offset_m: float = 10.
    # 목표 지점이 플레이어에게 이보다 가까우면 플레이어 반대쪽으로 밀어낸다.
    min_player_distance_m: float = 22.


@dataclass(frozen=True)
class RoleSettings:
    assault: AssaultSettings = AssaultSettings()
    guardian: GuardianSettings = GuardianSettings()
    buffer: BufferSettings = BufferSettings()
    support: SupportSettings = SupportSettings()

    @classmethod
    def from_config(cls, config):
        config = config or {}
        unknown = set(config) - {"assault", "guardian", "buffer", "support"}
        if unknown:
            raise ValueError(f"역할 설정은 assault·guardian·buffer·support다. {sorted(unknown)}")
        settings = cls(AssaultSettings(**config.get("assault", {})), GuardianSettings(**config.get("guardian", {})),
                       BufferSettings(**config.get("buffer", {})), SupportSettings(**config.get("support", {})))
        for group in (settings.assault, settings.guardian, settings.buffer, settings.support):
            for item in fields(group):
                value = getattr(group, item.name)
                if type(value) not in (int, float) or not isfinite(value) or value < 0:
                    raise ValueError(f"역할 설정 {item.name}은 0 이상의 유한한 수다.")
        positive = (settings.guardian.radius_m, settings.buffer.radius_m, settings.buffer.speed_multiplier,
                    settings.buffer.windup_multiplier, settings.buffer.recovery_multiplier,
                    settings.support.refresh_seconds, settings.support.flock_radius_m,
                    settings.assault.slot_radius_m, settings.assault.max_turn_degrees)
        if min(positive) <= 0 or settings.guardian.ranged_damage_multiplier > 1:
            raise ValueError("역할 반경·배율·갱신 주기는 양수이고 막 피해 배율은 1 이하다.")
        return settings


class EnemyRoles:
    def __init__(self, settings=None):
        self.settings = settings if settings is not None else RoleSettings()
        self.reset()

    def reset(self):
        self.shielded_ids = frozenset()
        self.boosted_ids = frozenset()
        # 그리기용: 살아 있는 가디언·버퍼의 (ID, 위치 m) 목록.
        self.guardians = ()
        self.buffers = ()
        self._timer = 0.

    @property
    def active(self):
        return bool(self.guardians or self.buffers)

    def ranged_damage_multiplier(self, enemy_id):
        return self.settings.guardian.ranged_damage_multiplier if enemy_id in self.shielded_ids else 1.

    def windup_seconds(self, enemy_id, duration, cue_lead_seconds=0.):
        """강화된 적의 준비 시간. 근접 신호 구간(cue_lead_seconds)은 그대로 두고 그 앞만 줄인다."""
        if enemy_id not in self.boosted_ids:
            return duration
        cue = min(max(0., cue_lead_seconds), duration)
        return cue + (duration - cue) * self.settings.buffer.windup_multiplier

    def recovery_seconds(self, enemy_id, duration):
        return duration * self.settings.buffer.recovery_multiplier if enemy_id in self.boosted_ids else duration

    def update(self, encounter, seconds, player_m):
        """주기가 되면 소속과 지원 역할 목표를 다시 계산한다. 처음 호출은 바로 계산한다."""
        self._timer -= seconds
        if self._timer > 1e-9:
            return False
        self._timer += self.settings.support.refresh_seconds
        if self._timer <= 0:
            self._timer = self.settings.support.refresh_seconds
        self.refresh(encounter, player_m)
        return True

    def refresh(self, encounter, player_m):
        storage = encounter.enemies.storage
        views = storage.views
        bodies = encounter.movement_batch.bodies(storage)
        count = len(bodies)
        if not count:
            self.reset()
            return
        roles = np.empty(count, dtype=np.int8)
        base_speed = np.empty(count)
        for row, enemy in enumerate(views):
            profile = enemy.profile
            roles[row] = ROLES.index(profile.role)
            base_speed[row] = 0. if profile.passive else profile.speed_mps
        alive = (bodies["health"] > 0) & ~bodies["defeat_deferred"].astype(bool)
        xy = np.stack((bodies["x"], bodies["y"]), axis=1)
        guardian_rows = np.flatnonzero(alive & (roles == ROLES.index("guardian")))
        buffer_rows = np.flatnonzero(alive & (roles == ROLES.index("buffer")))
        shielded = _within(xy, guardian_rows, self.settings.guardian.radius_m) & alive
        boosted = _within(xy, buffer_rows, self.settings.buffer.radius_m) & alive
        boosted[buffer_rows] = False
        keys = [view._key for view in views]
        self.shielded_ids = frozenset(keys[row] for row in np.flatnonzero(shielded).tolist())
        self.boosted_ids = frozenset(keys[row] for row in np.flatnonzero(boosted).tolist())
        self.guardians = tuple((keys[row], (float(xy[row, 0]), float(xy[row, 1]))) for row in guardian_rows.tolist())
        self.buffers = tuple((keys[row], (float(xy[row, 0]), float(xy[row, 1]))) for row in buffer_rows.tolist())
        bodies["speed"][:] = np.where(boosted, base_speed * self.settings.buffer.speed_multiplier, base_speed)
        support = np.isin(roles, (ROLES.index("guardian"), ROLES.index("buffer")))
        assault = roles == ROLES.index("assault")
        modes = np.zeros(count, dtype=np.int8)
        modes[support & alive] = GOAL_SUPPORT
        modes[assault & alive] = GOAL_SURROUND
        bodies["goal_mode"][:] = modes
        player = (player_m.x, player_m.y)
        # 가디언은 주변 아군 전체, 버퍼는 거리와 상관없이 돌격 무리를 따라간다(포위한 돌격에 강화를 닿게 한다).
        followed = {"guardian": (alive & ~support, self.settings.support.min_player_distance_m, None),
                    "buffer": (alive & assault, self.settings.buffer.min_player_distance_m, np.inf)}
        for role, (allies, minimum, flock) in followed.items():
            rows = np.flatnonzero(alive & (roles == ROLES.index(role)))
            if len(rows):
                goals = support_goals(xy, rows, allies, player, self.settings.support, minimum, flock)
                bodies["goal_x"][rows] = goals[:, 0]
                bodies["goal_y"][rows] = goals[:, 1]
        rows = np.flatnonzero(assault & alive)
        if len(rows):
            goals = surround_goals(xy[rows], player, self.settings.assault)
            bodies["goal_x"][rows] = goals[:, 0]
            bodies["goal_y"][rows] = goals[:, 1]


def _within(xy, centers, radius):
    """centers 행 중 하나라도 radius 안에 있는 행의 불리언 배열."""
    inside = np.zeros(len(xy), dtype=bool)
    if not len(centers):
        return inside
    limit = radius * radius
    # 중심 수 × 적 수 행렬을 나눠 만들어 메모리를 묶는다.
    for start in range(0, len(centers), 64):
        offset = xy[None, :, :] - xy[centers[start:start + 64], None, :]
        inside |= np.any(np.einsum("ijk,ijk->ij", offset, offset) <= limit, axis=0)
    return inside


def support_goals(xy, rows, allies, player_xy, settings, min_player_distance_m=None, flock_radius_m=None):
    """지원 역할 행마다 따라갈 목표 지점(m)을 반환한다.

    주변 아군이 있으면 그 무게중심에서 플레이어 반대쪽으로 rear_offset_m 뒤를 목표로 한다.
    없으면 제자리에서 플레이어와의 최소 거리만 유지한다. 목표는 항상 플레이어에게서 최소 거리 이상 떨어진다.
    최소 거리는 min_player_distance_m을 주면 그 값, 아니면 settings 값이다.
    """
    minimum = settings.min_player_distance_m if min_player_distance_m is None else min_player_distance_m
    flock = settings.flock_radius_m if flock_radius_m is None else flock_radius_m
    player = np.asarray(player_xy, dtype=float)
    ally_xy = xy[allies]
    goals = np.empty((len(rows), 2))
    limit = flock * flock
    for index, row in enumerate(rows.tolist()):
        own = xy[row]
        if len(ally_xy):
            offset = ally_xy - own
            near = ally_xy[np.einsum("ij,ij->i", offset, offset) <= limit]
        else:
            near = ally_xy
        if len(near):
            center = near.mean(axis=0)
            away = center - player
            length = float(np.hypot(*away))
            # 아군이 플레이어를 둘러싸 무게중심이 플레이어 가까이 오면 지금 서 있는 쪽을 유지한다.
            away = away / length if length > minimum else _away(own, player)
            goal = center + away * settings.rear_offset_m
        else:
            goal = own.copy()
        reach = goal - player
        length = float(np.hypot(*reach))
        if length < minimum:
            direction = reach / length if length > 1e-9 else _away(own, player)
            goal = player + direction * minimum
        goals[index] = goal
    return goals


def surround_goals(points, player_xy, settings):
    """돌격들의 다음 목표 지점(m). 플레이어 둘레에 자리를 고르게 나누고, 각자 자리 쪽으로 돌며 다가간다.

    현재 각도 순서를 유지한 채 자리를 배정하므로 서로 교차하지 않고, 전체 회전이 가장 작은 기준 각을 쓴다.
    """
    player = np.asarray(player_xy, dtype=float)
    offset = points - player
    angles = np.arctan2(offset[:, 1], offset[:, 0])
    distances = np.hypot(offset[:, 0], offset[:, 1])
    order = np.argsort(angles)
    count = len(points)
    steps = tau * np.arange(count) / count
    base = np.angle(np.exp(1j * (angles[order] - steps)).mean())
    slots = np.empty(count)
    slots[order] = base + steps
    turn = np.angle(np.exp(1j * (slots - angles)))
    limit = radians(settings.max_turn_degrees)
    heading = angles + np.clip(turn, -limit, limit)
    radius = np.maximum(settings.slot_radius_m, distances - settings.inward_step_m)
    return player + np.stack((np.cos(heading), np.sin(heading)), axis=1) * radius[:, None]


def _away(own, player):
    direction = own - player
    length = float(np.hypot(*direction))
    return direction / length if length > 1e-9 else np.array((1., 0.))
