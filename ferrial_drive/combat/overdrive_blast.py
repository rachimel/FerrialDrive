"""Overdrive 총탄의 에너지 폭발 발생 규칙과 모양. 판정·피해·렌더링과 독립이다.

연사마다 터뜨리지 않고 간격을 두며, 작게 두 번 뒤 크게 한 번의 박자로 낸다.
길이·속도의 단위는 월드 픽셀, 각도는 라디안, 시간은 초다.
"""

from dataclasses import dataclass
from math import tau
from random import Random

from .geometry import Vec2

# 폭발 하나가 남는 시간
OVERDRIVE_BLAST_SECONDS = .40
# 이 간격이 차기 전의 명중은 폭발을 만들지 않는다.
BLAST_SPACING_SECONDS = .23
HEAVY_EVERY = 3
HEAVY_SIZE_RANGE, NORMAL_SIZE_RANGE = (262, 292), (158, 188)
# 직전 폭발과 반대쪽으로 흩어 한 발씩 구분되게 한다. (좌우 거리, 상하 위치) 범위
HEAVY_OFFSET_RANGES = (8, 22), (-14, 6)
NORMAL_OFFSET_RANGES = (34, 66), (-52, 34)
TURN_LIMIT_RADIANS = .7
VARIANT_COUNT = 3
# 곧게 뻗는 방전 가시: 수, 속도, 길이, 폭, 수명
HEAVY_RAY_COUNT, NORMAL_RAY_COUNT = 4, 3
RAY_SPEED_RANGE = 520, 1150
RAY_LENGTH_RANGE = 26, 70
RAY_WIDTH_RANGE = 1.6, 3.4
RAY_SECONDS_RANGE = .13, .3
MAX_BLASTS = 8


@dataclass(frozen=True)
class OverdriveBlast:
    origin: Vec2
    created_seconds: float
    size: float
    turn: float             # 플립북과 휜 칼날을 함께 돌리는 각
    variant: int            # 플립북 모양 변형
    heavy: bool
    rays: tuple             # (각, 속도, 길이, 폭, 수명)


class OverdriveBlastSpawner:
    def __init__(self, seed=77):
        self.seed = seed
        self.reset()

    def reset(self):
        self.random = Random(self.seed)
        self.count = 0
        self.last_seconds = None

    def spawn(self, center, now_seconds):
        """center 주변의 폭발을 돌려준다. 직전 폭발과 너무 가까운 명중이면 None이다."""
        if self.last_seconds is not None and 0 <= now_seconds - self.last_seconds < BLAST_SPACING_SECONDS:
            return None
        self.last_seconds = now_seconds
        self.count += 1
        rng = self.random
        heavy = self.count % HEAVY_EVERY == 0
        size = rng.uniform(*(HEAVY_SIZE_RANGE if heavy else NORMAL_SIZE_RANGE))
        side = 1 if self.count % 2 else -1
        across, vertical = HEAVY_OFFSET_RANGES if heavy else NORMAL_OFFSET_RANGES
        origin = Vec2(center[0] + side * rng.uniform(*across), center[1] + rng.uniform(*vertical))
        rays = tuple((rng.uniform(0, tau), rng.uniform(*RAY_SPEED_RANGE), rng.uniform(*RAY_LENGTH_RANGE),
                      rng.uniform(*RAY_WIDTH_RANGE), rng.uniform(*RAY_SECONDS_RANGE))
                     for _ in range(HEAVY_RAY_COUNT if heavy else NORMAL_RAY_COUNT))
        return OverdriveBlast(origin, now_seconds, size, rng.uniform(-TURN_LIMIT_RADIANS, TURN_LIMIT_RADIANS),
                              rng.randrange(VARIANT_COUNT), heavy, rays)
