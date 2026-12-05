"""플레이어 자동 가드의 피해 경감과 에너지 비용 계산."""

from dataclasses import dataclass, fields
from math import floor, isfinite


@dataclass(frozen=True)
class GuardSettings:
    """피해는 타격 1회 기준이며 에너지 비용은 경감한 피해 1당 실제 에너지량이다."""

    reduction_ratio: float = 0.5
    energy_cost_per_damage: float = 1
    limit_lv1: float = 25
    limit_lv2: float = 35
    limit_lv3: float = 50
    break_threshold: float = 150
    restore_seconds: float = 5

    def __post_init__(self):
        values = [getattr(self, field.name) for field in fields(self)]
        if not all(isfinite(value) and value > 0 for value in values):
            raise ValueError("가드 설정은 양수 유한값이어야 한다.")
        if self.reduction_ratio > 1:
            raise ValueError("가드 경감률은 1 이하여야 한다.")
        # 기준이 이 값 이하면 해당 레벨의 1타 상한이 작동하는 구간이 없다.
        if self.break_threshold <= max(self.limits) / self.reduction_ratio:
            raise ValueError("가드 돌파 기준은 (가장 큰 1타 상한 ÷ 경감률)보다 커야 한다.")

    @property
    def limits(self):
        return self.limit_lv1, self.limit_lv2, self.limit_lv3


@dataclass(frozen=True)
class GuardResult:
    damage: int
    reduced: int = 0
    energy_cost: float = 0
    broken: bool = False


def resolve_guard(settings, damage, *, level, energy, enabled=True, free=False):
    """타격 1회를 계산한다. energy는 경감에 쓸 수 있는 일반 에너지량이다.

    level은 맞기 직전의 에너지 레벨이다. free는 비용만 면제하며 상한·돌파는 유지한다.
    경감량은 정수로 내림해 HP 피해를 정수로 유지한다.
    """
    if type(damage) is not int or damage < 0:
        raise ValueError("피해는 0 이상의 정수여야 한다.")
    if level not in (1, 2, 3):
        raise ValueError("에너지 레벨은 1~3이어야 한다.")
    if not enabled or damage == 0:
        return GuardResult(damage)
    if damage > settings.break_threshold:
        return GuardResult(damage, broken=True)
    reducible = min(damage * settings.reduction_ratio, settings.limits[level - 1])
    if not free:
        reducible = min(reducible, max(0, energy) / settings.energy_cost_per_damage)
    reduced = int(floor(reducible + 1e-9))
    cost = 0 if free else reduced * settings.energy_cost_per_damage
    return GuardResult(damage - reduced, reduced, cost)
