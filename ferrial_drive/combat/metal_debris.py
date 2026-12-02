"""검·총 명중에서 떨어져 나가는 금속 파편의 생성과 수명. 판정·렌더링과 독립이다."""

from dataclasses import dataclass
from math import atan2, cos, isfinite, pi, sin, tau
from random import Random

import numpy as np

# 파편 하나의 윤곽 꼭짓점 수
DEBRIS_CORNERS = 6
# 타격점은 몸통 높이다. 지면은 이만큼 아래이고 파편은 같은 높이에서 출발한다. (월드 px)
DEBRIS_START_HEIGHT_PIXELS = 38
# 동시에 유지하는 파편 수의 기본 상한
MAX_PIECES = 160


@dataclass(frozen=True)
class DebrisPiece:
    ground: tuple
    velocity: tuple
    height_pixels: float
    rise_pixels_per_second: float
    spin_radians_per_second: float
    phase_radians: float
    corners: tuple
    tone: float
    birth: float
    lifetime: float


# 파편 행: 지면 x·y, 속도 x·y, 높이, 상승 속도, 회전 속도, 시작 각, 명도, 탄생(초), 수명(초), 윤곽 12
DEBRIS_ROW_VALUES = 11 + DEBRIS_CORNERS * 2
DEBRIS_BIRTH_COLUMN, DEBRIS_LIFETIME_COLUMN = 9, 10


class DebrisStore:
    """생성 시점에 기록한 파편 행을 numpy 배열로 보관한다. 리스트처럼 길이·순회가 된다."""

    def __init__(self, capacity):
        self.data = np.empty((capacity, DEBRIS_ROW_VALUES))
        self.count = 0

    def __len__(self):
        return self.count

    def __bool__(self):
        return self.count > 0

    @property
    def rows(self):
        """살아 있을 수 있는 행의 뷰. 다음 갱신·추가 전까지만 유효하다."""
        return self.data[:self.count]

    def __iter__(self):
        for row in self.rows.tolist():
            yield DebrisPiece(
                ground=(row[0], row[1]), velocity=(row[2], row[3]), height_pixels=row[4],
                rise_pixels_per_second=row[5], spin_radians_per_second=row[6], phase_radians=row[7],
                corners=tuple(zip(row[11::2], row[12::2])), tone=row[8], birth=row[9], lifetime=row[10])

    def add_rows(self, block, limit):
        """행을 뒤에 붙이고 limit을 넘으면 오래된 것부터 버린다."""
        end = self.count + len(block)
        if end > len(self.data):
            grown = np.empty((max(end, len(self.data) * 2), DEBRIS_ROW_VALUES))
            grown[:self.count] = self.data[:self.count]
            self.data = grown
        self.data[self.count:end] = block
        self.count = end
        if self.count > limit:
            self.data[:limit] = self.data[self.count - limit:self.count]
            self.count = limit

    def prune(self, now_seconds):
        rows = self.rows
        keep = now_seconds - rows[:, DEBRIS_BIRTH_COLUMN] < rows[:, DEBRIS_LIFETIME_COLUMN]
        kept = int(np.count_nonzero(keep))
        if kept != self.count:
            self.data[:kept] = rows[keep]
            self.count = kept

    def clear(self):
        self.count = 0


class MetalDebris:
    def __init__(self, settings=None, *, seed=1207):
        settings = settings or {}
        self.enabled = settings.get("enabled", True)
        self.max_count = settings.get("max_count", MAX_PIECES)
        self.sword_count = settings.get("sword_count", 9)
        self.sword_plate_count = settings.get("sword_plate_count", 3)
        self.gun_count_range = tuple(settings.get("gun_count_range", (2, 3)))
        # Overdrive 연사에서는 이 횟수에 한 번만 총 파편을 만든다.
        self.gun_overdrive_stride = settings.get("gun_overdrive_stride", 3)
        self.lifetime_range_seconds = tuple(settings.get("lifetime_range_seconds", (.55, .9)))
        if (type(self.enabled) is not bool or type(self.max_count) is not int or self.max_count < 1
                or type(self.gun_overdrive_stride) is not int or self.gun_overdrive_stride < 1
                or type(self.sword_count) is not int or self.sword_count < 0
                or type(self.sword_plate_count) is not int or not 0 <= self.sword_plate_count <= self.sword_count
                or len(self.gun_count_range) != 2 or not 0 <= self.gun_count_range[0] <= self.gun_count_range[1]
                or len(self.lifetime_range_seconds) != 2
                or not all(map(isfinite, self.lifetime_range_seconds))
                or not 0 < self.lifetime_range_seconds[0] <= self.lifetime_range_seconds[1]):
            raise ValueError("금속 파편의 활성·상한·개수·수명(초) 설정 오류")
        self.seed = seed
        self.density = 1  # 사용자 설정의 파티클 비율 (1, 0.5, 0)
        self.reset()

    def reset(self):
        self.random = Random(self.seed)
        self.pieces = DebrisStore(self.max_count + max(self.sword_count, self.gun_count_range[1]))
        self.gun_overdrive_hits = 0

    def prune(self, now_seconds):
        self.pieces.prune(now_seconds)

    def spawn(self, origin, direction, source, now_seconds, *, overdrive=False):
        """검은 절반을 베는 방향으로, 나머지를 사방으로 흩는다. 총은 탄이 온 쪽으로 튄다."""
        if not self.enabled or self.density <= 0:
            return
        if overdrive and source == "gun":
            self.gun_overdrive_hits += 1
            if self.gun_overdrive_hits % self.gun_overdrive_stride:
                return
        rng = self.random
        sword = source == "sword"
        count = self.sword_count if sword else rng.randint(*self.gun_count_range)
        base = atan2(direction[1], direction[0]) + (0 if sword else pi)
        block = []
        for index in range(count):
            plate = sword and index < self.sword_plate_count
            spread = rng.uniform(-1., 1.) if not sword or index % 2 else rng.uniform(-pi, pi)
            angle = base + spread
            speed = rng.uniform(430, 1050) if sword else rng.uniform(220, 520)
            # 큰 장갑판은 느리게 움직여 눈으로 따라갈 수 있게 한다.
            if plate:
                speed *= .62
                size = rng.uniform(17, 24)
            else:
                size = rng.uniform(7, 15) if sword else rng.uniform(5, 10)
            corners = []
            for corner in range(DEBRIS_CORNERS):
                corner_angle = tau * corner / DEBRIS_CORNERS + rng.uniform(-.3, .3)
                radius = size * (rng.uniform(.9, 1.3) if corner % 3 == 0 else rng.uniform(.38, .9))
                corners.append((cos(corner_angle) * radius, sin(corner_angle) * radius * rng.uniform(.42, .7)))
            # 인자 평가 순서(상승 속도, 회전 속도, 시작 각, 명도, 수명)가 난수 소비 순서다.
            rise = rng.uniform(150, 560)
            spin = rng.uniform(-24, 24)
            phase = rng.uniform(0, tau)
            tone = rng.uniform(.8, 1.15)
            lifetime = rng.uniform(*self.lifetime_range_seconds)
            block.append((origin[0], origin[1] + DEBRIS_START_HEIGHT_PIXELS,
                          cos(angle) * speed, sin(angle) * speed * .55, DEBRIS_START_HEIGHT_PIXELS,
                          rise, spin, phase, tone, now_seconds, lifetime,
                          *(value for corner in corners for value in corner)))
        if self.density < 1:
            block = block[::2]
        if block:
            self.pieces.add_rows(np.array(block, dtype=float), self.max_count)
