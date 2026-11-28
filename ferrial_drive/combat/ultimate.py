"""필살기의 시전 자격, 성장 판정과 에너지 정산."""

from dataclasses import asdict, dataclass, replace
from heapq import heapify, heappop, heappush
from itertools import groupby
import json
from math import acos, asin, atan2, cos, floor, hypot, isfinite, sin, tau
import os
from pathlib import Path
from random import Random
from tempfile import NamedTemporaryFile

from ferrial_drive.animation import ease_in_out_quint
from ferrial_drive.combat.energy import EnergyAmount
from ferrial_drive.combat.geometry import Capsule, Vec2, capsule_touches_circle


ULTIMATE_CROWD_MINIMUM = 5


def crowded_ultimate_direction(attack, origin, preferred, targets):
    """캡슐이 표적과 접촉하는 각도 구간을 합산한다."""
    preferred = preferred.normalized(Vec2(1, 0))
    base_angle = atan2(preferred.y, preferred.x)
    length = attack.range_m
    count = 0
    edges = []
    for position, target_radius in targets:
        offset = position - origin
        distance = offset.length
        radius = attack.radius_m + target_radius
        if distance <= radius:
            count += 1
            continue
        if distance > length + radius:
            continue
        if distance <= hypot(length, radius):
            width = asin(radius / distance)
        else:
            value = (distance ** 2 + length ** 2 - radius ** 2) / (2 * distance * length)
            width = acos(min(1, value))
        middle = atan2(offset.y, offset.x) - base_angle
        left, right = (middle - width) % tau, (middle + width) % tau
        count += left > right
        edges.extend(((left, 1), (right, -1)))
    best_count = count
    best_angle = previous = 0.0
    boundary_count = 0
    boundary_angle = 0.0
    for angle, events in groupby(sorted(edges), key=lambda edge: edge[0]):
        if angle > previous and count > best_count:
            best_count, best_angle = count, (previous + angle) * .5
        entering = leaving = 0
        for _, delta in events:
            entering += delta > 0
            leaving += delta < 0
        if count + entering > boundary_count:
            boundary_count, boundary_angle = count + entering, angle
        count += entering - leaving
        previous = angle
    if count > best_count:
        best_count, best_angle = count, (previous + tau) * .5
    if boundary_count > best_count:
        best_count, best_angle = boundary_count, boundary_angle
    if best_count < ULTIMATE_CROWD_MINIMUM or best_angle == 0:
        return preferred
    angle = base_angle + best_angle
    return Vec2(cos(angle), sin(angle))


@dataclass(frozen=True)
class UltimateAttack:
    range_m: float
    radius_m: float
    damage_per_hit: int = 0
    hit_count: int = 1
    travel_m: float = 0
    damage_total: int | None = None

    def __post_init__(self):
        if (any(not isfinite(value) or value <= 0 for value in (self.range_m, self.radius_m))
                or not isfinite(self.travel_m) or self.travel_m < 0):
            raise ValueError("필살기 사거리·반경은 양수, 전진 거리는 0 이상이다.")
        if (type(self.damage_per_hit) is not int or self.damage_per_hit < 0
                or type(self.hit_count) is not int or self.hit_count <= 0):
            raise ValueError("필살기 피해량은 0 이상의 정수, 타수는 양수 정수다.")
        if self.damage_total is not None and (type(self.damage_total) is not int or self.damage_total < 0):
            raise ValueError("필살기 총피해는 0 이상의 정수다.")

    def damage_at(self, hit_index):
        if self.damage_total is None:
            return self.damage_per_hit
        # 누적 정수 차이로 배분해 마지막 타까지의 합계를 보존한다.
        return ((hit_index + 1) * self.damage_total // self.hit_count
                - hit_index * self.damage_total // self.hit_count)


@dataclass(frozen=True)
class UltimateTiming:
    intro_seconds: float
    spark_seconds: float
    attack_seconds: float
    recovery_seconds: float
    impact_delay_seconds: float | None = None
    impact_seconds: float | None = None
    hit_effect_sweep_seconds: float = 0
    fade_out_seconds: float | None = None
    sheath_seconds: float = 0

    def __post_init__(self):
        if any(not isfinite(value) or value <= 0 for value in (
                self.intro_seconds, self.spark_seconds, self.attack_seconds, self.recovery_seconds)):
            raise ValueError("필살기의 연출·타격·회수 시간은 양수 유한값이어야 한다.")
        if self.impact_delay_seconds is not None and (
                not isfinite(self.impact_delay_seconds) or self.impact_delay_seconds < 0):
            raise ValueError("필살기 후속 타격 대기는 0 이상의 유한한 초 단위다.")
        if self.impact_seconds is not None and (not isfinite(self.impact_seconds) or self.impact_seconds <= 0):
            raise ValueError("필살기 후속 타격 시간은 양수 유한값이어야 한다.")
        if not isfinite(self.hit_effect_sweep_seconds) or self.hit_effect_sweep_seconds < 0:
            raise ValueError("필살기 피격 효과 전파 시간은 0 이상의 유한한 초 단위다.")
        if self.fade_out_seconds is not None and (not isfinite(self.fade_out_seconds) or self.fade_out_seconds <= 0):
            raise ValueError("필살기 암전 해제 시간은 양수 유한값이어야 한다.")
        if not isfinite(self.sheath_seconds) or self.sheath_seconds < 0:
            raise ValueError("필살기 납도 시간은 0 이상의 유한한 초 단위다.")

    @property
    def action_start_seconds(self):
        return self.intro_seconds + self.spark_seconds

    @property
    def action_end_seconds(self):
        return self.action_start_seconds + self.attack_seconds

    @property
    def impact_start_seconds(self):
        if self.impact_delay_seconds is None and not self.sheath_seconds:
            return self.action_start_seconds
        return self.action_end_seconds + max(self.impact_delay_seconds or 0, self.sheath_seconds)

    @property
    def sheath_start_seconds(self):
        return self.impact_start_seconds - self.sheath_seconds

    @property
    def impact_window_seconds(self):
        return self.impact_seconds or self.attack_seconds

    @property
    def impact_end_seconds(self):
        return self.impact_start_seconds + self.impact_window_seconds

    @property
    def duration_seconds(self):
        return max(self.action_end_seconds, self.impact_end_seconds) + self.recovery_seconds


class UltimateCast:
    """시전 시작 시 고정한 방향·공격 수치와 실제 시간 타격 일정."""

    def __init__(self, attack, timing, origin, direction):
        self.attack = attack
        self.timing = timing
        self.origin = origin
        self.direction = direction.normalized(Vec2(1, 0))
        self.area = Capsule(origin, origin + self.direction * attack.range_m, attack.radius_m)
        self.elapsed_seconds = 0.0
        self.hits_emitted = 0
        self.killed = False
        self.target_ids = None
        self.hit_effect_delays = {}
        self.target_hit_schedule = []
        self.target_sweep_seconds = 0.0
        self.damage_groups = None
        self.shake_count = 0
        self.hit_effect_end_seconds = 0.0

    @property
    def spark_visible(self):
        return self.timing.intro_seconds <= self.elapsed_seconds < self.timing.action_start_seconds

    @property
    def action_progress(self):
        return max(0.0, min(1.0, (self.elapsed_seconds - self.timing.action_start_seconds)
                              / self.timing.attack_seconds))

    @property
    def impact_progress(self):
        return max(0.0, min(1.0, (self.elapsed_seconds - self.timing.impact_start_seconds)
                              / self.timing.impact_window_seconds))

    @property
    def position(self):
        return self.origin + self.direction * (self.attack.travel_m * ease_in_out_quint(self.action_progress))

    @property
    def hit_intervals(self):
        if self.timing.impact_start_seconds >= self.timing.action_end_seconds:
            return self.attack.hit_count - 1
        return self.attack.hit_count

    @property
    def impact_end_seconds(self):
        return self.timing.impact_end_seconds + self.target_sweep_seconds

    @property
    def recovery_end_seconds(self):
        return max(self.timing.action_end_seconds, self.impact_end_seconds) + self.timing.recovery_seconds

    @property
    def sheath_progress(self):
        timing = self.timing
        if not self.attack.travel_m or not timing.sheath_seconds or self.elapsed_seconds < timing.sheath_start_seconds:
            return None
        if self.hits_emitted:
            return 1.0
        return min(1., (self.elapsed_seconds - timing.sheath_start_seconds) / timing.sheath_seconds)

    @property
    def fade_out_start_seconds(self):
        timing = self.timing
        if timing.fade_out_seconds is None:
            return self.recovery_end_seconds - timing.recovery_seconds
        return max(self.impact_end_seconds, self.hit_effect_end_seconds)

    @property
    def duration_seconds(self):
        if self.timing.fade_out_seconds is None:
            return self.recovery_end_seconds
        return max(self.recovery_end_seconds, self.fade_out_start_seconds + self.timing.fade_out_seconds)

    @property
    def finished(self):
        return self.elapsed_seconds >= self.duration_seconds

    def touches_target(self, position, radius):
        return capsule_touches_circle(self.area, position, radius)

    def capture_hit_targets(self, targets):
        self.target_ids = tuple(target_id for target_id, _ in targets)
        if self.timing.hit_effect_sweep_seconds and len(self.target_ids) >= 2:
            offsets = ((target_id, position - self.origin) for target_id, position in targets)
            depths = {target_id: max(0., delta.x * self.direction.x + delta.y * self.direction.y)
                      for target_id, delta in offsets}
            nearest = min(depths.values())
            span = max(depths.values()) - nearest
            if span > 1e-9:
                self.target_sweep_seconds = self.timing.hit_effect_sweep_seconds
                self.hit_effect_delays = {
                    target_id: (depth - nearest) / span * self.target_sweep_seconds
                    for target_id, depth in depths.items()
                }
        self.target_hit_schedule = [
            (self.timing.impact_start_seconds + self.hit_effect_delays.get(target_id, 0.), index, 0)
            for index, target_id in enumerate(self.target_ids)
        ]
        heapify(self.target_hit_schedule)

    def take_target_hits(self):
        """각 표적의 다음 타격만 예약하며 이번 프레임에 도달한 타격을 반환한다."""
        schedule = self.target_hit_schedule
        hits = []
        interval = self.timing.impact_window_seconds / max(1, self.hit_intervals)
        while schedule and schedule[0][0] <= self.elapsed_seconds + 1e-9:
            _, index, hit_index = heappop(schedule)
            target_id = self.target_ids[index]
            hits.append((index, target_id, hit_index))
            if hit_index + 1 < self.attack.hit_count:
                start = self.timing.impact_start_seconds + self.hit_effect_delays.get(target_id, 0.)
                next_hit = hit_index + 1
                heappush(schedule, (start + next_hit * interval, index, next_hit))
        return hits

    def update(self, seconds):
        """이번 프레임에 도달한 타격 횟수를 반환한다. 시간 누락 없이 처리한다."""
        if not isfinite(seconds) or seconds < 0:
            raise ValueError("필살기 갱신 시간은 0 이상의 유한한 초 단위다.")
        self.elapsed_seconds = min(self.duration_seconds, self.elapsed_seconds + seconds)
        if self.elapsed_seconds + 1e-9 < self.timing.impact_start_seconds:
            return 0
        count = min(self.attack.hit_count, 1 + int(self.impact_progress * self.hit_intervals + 1e-9))
        previous = self.hits_emitted
        self.hits_emitted = count
        return count - previous


@dataclass(frozen=True)
class UltimateGrowthRules:
    max_level: int
    energy_cost: float
    base_chance: float
    kill_bonus: float
    pity_step: float
    guaranteed_after_failures: int

    def __post_init__(self):
        for value in (self.max_level, self.guaranteed_after_failures):
            if type(value) is not int or value < 1:
                raise ValueError("필살기 최대 레벨과 천장 실패 횟수는 양수 정수여야 한다.")
        if not isfinite(self.energy_cost) or self.energy_cost <= 0:
            raise ValueError("필살기 에너지 비용은 양수 유한값이어야 한다.")
        if any(not isfinite(value) or not 0 <= value <= 1
               for value in (self.base_chance, self.kill_bonus, self.pity_step)):
            raise ValueError("필살기 성장 확률과 보정은 0~1이어야 한다.")

    def can_cast(self, energy: EnergyAmount):
        return energy.level == 3 and energy.amount >= self.energy_cost


@dataclass(frozen=True)
class UltimateProgress:
    level: int = 1
    failed_casts: int = 0

    def __post_init__(self):
        if type(self.level) is not int or self.level < 1:
            raise ValueError("필살기 레벨은 양수 정수여야 한다.")
        if type(self.failed_casts) is not int or self.failed_casts < 0:
            raise ValueError("필살기 성장 실패 횟수는 0 이상의 정수여야 한다.")


@dataclass(frozen=True)
class UltimateSettlement:
    progress: UltimateProgress
    energy: EnergyAmount
    leveled_up: bool


def settle_ultimate_cast(progress, rules, energy, *, killed, roll):
    """시전 결과로 성장 여부를 먼저 결정한 뒤 일반 에너지를 정산한다."""
    if progress.level < rules.max_level:
        chance = min(1, rules.base_chance + (rules.kill_bonus if killed else 0)
                     + progress.failed_casts * rules.pity_step)
        if progress.failed_casts >= rules.guaranteed_after_failures or roll() < chance:
            return UltimateSettlement(UltimateProgress(progress.level + 1), energy, True)
        progress = UltimateProgress(progress.level, progress.failed_casts + 1)
    return UltimateSettlement(progress, energy.consume(rules.energy_cost), False)


@dataclass(frozen=True)
class UltimateLoadout:
    progress_key: str
    growth: UltimateGrowthRules
    timing: UltimateTiming
    levels: tuple[UltimateAttack, ...]
    cooldown_seconds: float
    invulnerable: bool
    weapon_motion: str
    overdrive_damage_total: int | None = None
    overdrive_hit_count: int | None = None
    overdrive_damage_multiplier: float = 1.0
    overdrive_hit_count_multiplier: float = 1.0
    overdrive_range_multiplier: float = 1.0

    @classmethod
    def from_config(cls, row):
        return cls(**{**row, "growth": UltimateGrowthRules(**row["growth"]),
                      "timing": UltimateTiming(**row["timing"]),
                      "levels": tuple(UltimateAttack(**level) for level in row["levels"])})

    def __post_init__(self):
        if not self.progress_key or len(self.levels) != self.growth.max_level:
            raise ValueError("필살기에 성장 식별자와 레벨별 공격 수치가 필요하다.")
        if not isfinite(self.cooldown_seconds) or self.cooldown_seconds <= 0:
            raise ValueError("필살기 쿨다운은 양수 유한값이어야 한다.")
        if any(not isfinite(value) or value < 1 for value in (
                self.overdrive_damage_multiplier, self.overdrive_hit_count_multiplier, self.overdrive_range_multiplier)):
            raise ValueError("필살기 Overdrive 배율은 1 이상의 유한값이어야 한다.")
        if self.overdrive_damage_total is not None or self.overdrive_hit_count is not None:
            if self.overdrive_damage_total is None or self.overdrive_hit_count is None:
                raise ValueError("필살기 Overdrive에는 총피해와 타수가 함께 필요하다.")
            self.attack_for(1, overdrive=True)

    def attack_for(self, level, *, overdrive=False):
        attack = self.levels[level - 1]
        if not overdrive:
            return attack
        if self.overdrive_damage_total is not None:
            damage_total = self.overdrive_damage_total
            hit_count = self.overdrive_hit_count
        elif self.overdrive_damage_multiplier != 1 or self.overdrive_hit_count_multiplier != 1:
            base_damage = attack.damage_total
            if base_damage is None:
                base_damage = attack.damage_per_hit * attack.hit_count
            damage_total = floor(base_damage * self.overdrive_damage_multiplier + .5)
            hit_count = floor(attack.hit_count * self.overdrive_hit_count_multiplier + .5)
        else:
            damage_total = attack.damage_total
            hit_count = attack.hit_count
        return replace(attack, damage_total=damage_total, hit_count=hit_count,
                       range_m=attack.range_m * self.overdrive_range_multiplier,
                       radius_m=attack.radius_m * self.overdrive_range_multiplier)


class UltimateCombat:
    """로드아웃 설정에서 시전할 기술을 선택하고 전투 재시작 뒤에도 성장을 유지한다."""

    def __init__(self, loadouts, *, roll=None, save_path=None):
        self.loadouts = tuple(loadouts)
        self.progress = dict.fromkeys((slot.progress_key for slot in self.loadouts), UltimateProgress())
        self.save_path = Path(save_path) if save_path is not None else None
        if self.save_path is not None and self.save_path.is_file():
            self.load_progress()
        self.roll = Random().random if roll is None else roll
        self.reset_cast()

    def reset_cast(self):
        self.cast = None
        self.slot = None

    def level(self, index):
        slot = self.loadouts[index]
        return min(slot.growth.max_level, self.progress[slot.progress_key].level)

    def can_cast(self, index, energy):
        return self.cast is None and self.loadouts[index].growth.can_cast(energy)

    def start(self, index, energy, origin, direction, *, targets=(), overdrive=False):
        if not self.can_cast(index, energy):
            return False
        self.slot = self.loadouts[index]
        attack = self.slot.attack_for(self.level(index), overdrive=overdrive)
        direction = crowded_ultimate_direction(attack, origin, direction, targets)
        self.cast = UltimateCast(attack, self.slot.timing, origin, direction)
        return True

    def settle(self, energy):
        slot, cast = self.slot, self.cast
        if cast is None or not cast.finished:
            raise RuntimeError("필살기 회수 동작이 끝난 뒤 정산해야 한다.")
        result = settle_ultimate_cast(self.progress[slot.progress_key], slot.growth,
                                      energy, killed=cast.killed, roll=self.roll)
        previous = self.progress[slot.progress_key]
        self.progress[slot.progress_key] = result.progress
        if result.progress != previous and self.save_path is not None:
            try:
                self.save_progress()
            except OSError:
                self.progress[slot.progress_key] = previous
                raise
        self.reset_cast()
        return result

    def load_progress(self):
        data = json.loads(self.save_path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("ultimates"), dict):
            raise ValueError("필살기 성장 저장 파일 형식이 올바르지 않다.")
        for key, row in data["ultimates"].items():
            self.progress[key] = UltimateProgress(**row)

    def save_progress(self):
        self.save_path.parent.mkdir(parents=True, exist_ok=True)
        progress = {key: asdict(value) for key, value in self.progress.items()}
        temporary = None
        try:
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.save_path.parent, delete=False) as stream:
                temporary = Path(stream.name)
                json.dump({"version": 1, "ultimates": progress}, stream, indent=2)
            os.replace(temporary, self.save_path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
