"""검·총 명중에서 떨어져 나가는 금속 파편의 생성과 수명. 판정·렌더링과 독립이다."""

from dataclasses import dataclass
from math import atan2, cos, isfinite, pi, sin, tau
from random import Random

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
        self.reset()

    def reset(self):
        self.random = Random(self.seed)
        self.pieces = []
        self.gun_overdrive_hits = 0

    def prune(self, now_seconds):
        self.pieces = [piece for piece in self.pieces if now_seconds - piece.birth < piece.lifetime]

    def spawn(self, origin, direction, source, now_seconds, *, overdrive=False):
        """검은 절반을 베는 방향으로, 나머지를 사방으로 흩는다. 총은 탄이 온 쪽으로 튄다."""
        if not self.enabled:
            return
        if overdrive and source == "gun":
            self.gun_overdrive_hits += 1
            if self.gun_overdrive_hits % self.gun_overdrive_stride:
                return
        rng = self.random
        sword = source == "sword"
        count = self.sword_count if sword else rng.randint(*self.gun_count_range)
        base = atan2(direction[1], direction[0]) + (0 if sword else pi)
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
            self.pieces.append(DebrisPiece(
                ground=(origin[0], origin[1] + DEBRIS_START_HEIGHT_PIXELS),
                velocity=(cos(angle) * speed, sin(angle) * speed * .55),
                height_pixels=DEBRIS_START_HEIGHT_PIXELS,
                rise_pixels_per_second=rng.uniform(150, 560),
                spin_radians_per_second=rng.uniform(-24, 24), phase_radians=rng.uniform(0, tau),
                corners=tuple(corners), tone=rng.uniform(.8, 1.15), birth=now_seconds,
                lifetime=rng.uniform(*self.lifetime_range_seconds)))
        if len(self.pieces) > self.max_count:
            del self.pieces[:-self.max_count]
