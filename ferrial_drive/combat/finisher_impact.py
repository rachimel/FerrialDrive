"""Break Assault 결정타의 강조선 상태. 판정·렌더러와 독립이다.

타격점의 발광선은 확대 전 픽셀, 바닥 파면은 휩쓸기 반지름에 대한 비율이다.
각도는 라디안, 시간은 실제 초라 타격 정지 중에도 퍼진다.
"""

from dataclasses import dataclass
from math import isfinite, pi

import numpy as np


FINISHER_IMPACT_SECONDS = 1.3
# 타격점의 발광선: (개수, 베는 방향과의 퍼짐, 길이 범위, 반폭 범위, 지연 상한)
# 몇 가닥만 길게 보내고 나머지는 짧게 둬 힘의 방향이 읽히게 한다.
LONG_RAYS = (6, .07, (760, 1450), (3.4, 7.5), .02)
SHORT_RAYS = (20, .26, (190, 540), (1.2, 3.6), .05)
# 결정타 뒤에 천천히 떨어지며 남는 불티 수
LINGER_EMBERS = 80


@dataclass(frozen=True)
class ImpactBurst:
    point: tuple            # 타격점(월드 픽셀)
    ground: tuple           # 휩쓸기 중심(월드 픽셀)
    radius: tuple           # 휩쓸기 반지름의 화면 축별 월드 픽셀
    cut: float              # 결정타가 지나가는 화면 각도
    rays: np.ndarray        # (선, [각, 시작 거리, 길이, 반폭, 지연, 흰색 비율])
    embers: np.ndarray      # (불티, [각, 속도(픽셀/초), 수명(초), 반폭, 지연(초), 낙하(픽셀/초²)])
    slash: bool             # 베는 무기는 양쪽으로 뻗는 주 검광을 두고, 아니면 앞쪽으로만 낸다.


def _rays(random, cut, slash):
    groups = []
    for count, spread, lengths, widths, delay in (LONG_RAYS, SHORT_RAYS):
        rows = np.empty((count, 6))
        # 베는 무기는 앞뒤로 나누되 빠져나가는 앞쪽에 더 많이 둔다.
        backward = (np.arange(count) % 3 == 2) if slash else np.zeros(count, dtype=bool)
        rows[:, 0] = cut + backward * pi + random.normal(0, spread, count)
        rows[:, 1] = random.uniform(20, 90, count)
        rows[:, 2] = random.uniform(*lengths, count) * np.where(backward, .6, 1.)
        rows[:, 3] = random.uniform(*widths, count)
        rows[:, 4] = random.uniform(0, delay, count)
        rows[:, 5] = random.uniform(.25, .75, count)
        groups.append(rows)
    return np.concatenate(groups)


def _embers(random, cut, slash):
    rows = np.empty((LINGER_EMBERS, 6))
    forward = random.random(LINGER_EMBERS) < .7
    spread = random.normal(0, .5, LINGER_EMBERS)
    around = random.uniform(0, 2 * pi, LINGER_EMBERS)
    rows[:, 0] = np.where(forward, cut + spread, around)
    rows[:, 1] = random.uniform(140, 760, LINGER_EMBERS)
    rows[:, 2] = random.uniform(.55, 1.2, LINGER_EMBERS)
    rows[:, 3] = random.uniform(1., 3.4, LINGER_EMBERS)
    rows[:, 4] = random.uniform(0, .08, LINGER_EMBERS)
    rows[:, 5] = random.uniform(40, 190, LINGER_EMBERS)
    return rows


class FinisherImpact:
    def __init__(self, *, seed=1207):
        self.seed = seed
        self.reset()

    def reset(self):
        self.random = np.random.default_rng(self.seed)
        self.burst = None
        self.age_seconds = 0.

    @property
    def active(self):
        return self.burst is not None

    def trigger(self, point, ground, radius, cut, *, slash=True):
        if not all(map(isfinite, (*point, *ground, *radius, cut))) or min(radius) <= 0:
            raise ValueError("결정타 강조선의 위치·각도는 유한하고 반지름은 양수다.")
        self.age_seconds = 0.
        self.burst = ImpactBurst(tuple(point), tuple(ground), tuple(radius), cut,
                                 _rays(self.random, cut, slash), _embers(self.random, cut, slash), slash)

    def update(self, seconds):
        if self.burst is None:
            return
        self.age_seconds += seconds
        if self.age_seconds >= FINISHER_IMPACT_SECONDS:
            self.burst = None
