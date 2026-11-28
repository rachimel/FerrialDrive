"""자동 표적 선택 후보의 ID와 월드 위치."""

from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class TargetCandidate:
    target_id: str
    position: tuple[float, float]

    def __post_init__(self):
        if not self.target_id or len(self.position) != 2 or not all(map(isfinite, self.position)):
            raise ValueError("표적은 고유 ID와 유한한 2차원 위치가 필요하다.")
