"""Break Assault 타격의 쓸기 검광 모양. 베는 방향의 긴 검광, 한쪽에 모인 속도선과 불티로 이룬다.

공용 검 충격파와 분리한 피니셔 전용이다. 공용 효과의 수치·구성을 바꿔도 이 모양은 바뀌지 않는다.
판정·렌더링과 독립이다. 길이는 월드 픽셀, 속도는 월드 픽셀/초, 각도는 라디안, 시간은 초다.
"""

from dataclasses import dataclass
from math import atan2, hypot, isfinite, tau
from random import Random


# 마지막까지 남는 불티의 수명
FINISHER_SLASH_SECONDS = .66
MAX_SLASHES, MAX_HEAVY_SLASHES = 8, 3


@dataclass(frozen=True)
class SlashStrength:
    """약타와 강타의 차이. 개수와 크기 배율만 다르고 구성은 같다."""
    streak_count: int           # 베어 나가는 쪽에 모인 속도선
    streak_scale: float
    ember_count: int
    ember_speed_scale: float
    smear_count: int            # 직선 검광 띠
    smear_scale: float
    flash_scale: float
    flash_opacity: float


HEAVY = SlashStrength(streak_count=96, streak_scale=1., ember_count=240, ember_speed_scale=1.,
                      smear_count=3, smear_scale=1., flash_scale=.62, flash_opacity=1.)
NORMAL = SlashStrength(streak_count=30, streak_scale=.62, ember_count=60, ember_speed_scale=.72,
                       smear_count=2, smear_scale=.68, flash_scale=.4, flash_opacity=.7)
STRENGTHS = (HEAVY, NORMAL)
# 직선 검광: (진행 방향과의 각 차이, 길이, 반폭, 지연, 옆으로 비킨 거리). 한 줄기가 두드러지고 나머지는 가늘게 따라간다.
SMEARS = ((0., 900, 40, 0., 0.), (.04, 620, 13, .014, 30), (-.06, 460, 8, .024, -34))
# 속도선·불티 가운데 베어 나가는 쪽에 모으는 비율과 퍼짐(라디안)
FORWARD_RATIO, STREAK_SPREAD, EMBER_SPREAD = .88, .13, .3
STREAK_COLORS = ((255, 255, 255), (232, 244, 255), (255, 238, 214))


@dataclass(frozen=True)
class FinisherSlash:
    origin: tuple
    created_seconds: float
    size: float
    heavy: bool
    streaks: tuple              # (각, 시작 거리, 길이, 폭, 지연, 수명, 색 번호)
    embers: tuple               # (각, 속도, 수명, 크기, 낙하, 위상, 지연, 큰 조각)
    smears: tuple               # (각, 길이, 반폭, 지연, 옆으로 비킨 거리)

    @property
    def strength(self):
        return HEAVY if self.heavy else NORMAL


def _shape(random, along, strength):
    streaks = []
    for index in range(strength.streak_count):
        forward = index < strength.streak_count * FORWARD_RATIO
        angle = along + random.gauss(0, STREAK_SPREAD) if forward else random.uniform(0, tau)
        length = random.uniform(70, 300) if forward else random.uniform(40, 130)
        streaks.append((angle, random.uniform(14, 110) * strength.streak_scale, length * strength.streak_scale,
                        random.uniform(.6, 2.3), random.uniform(0, .05), random.uniform(.09, .2),
                        random.randrange(len(STREAK_COLORS))))
    embers = []
    for index in range(strength.ember_count):
        forward = index < strength.ember_count * FORWARD_RATIO
        angle = along + random.gauss(0, EMBER_SPREAD) if forward else random.uniform(0, tau)
        speed = random.uniform(260, 1750) if forward else random.uniform(220, 1000)
        big = index % 11 == 0
        embers.append((angle, speed * strength.ember_speed_scale, random.uniform(.16, .56),
                       random.uniform(5.5, 10) if big else random.uniform(1.2, 3.6), random.uniform(0, 80),
                       random.uniform(0, tau), random.uniform(0, .04), big))
    scale = strength.smear_scale
    smears = tuple((along + offset + random.uniform(-.06, .06), length * random.uniform(.9, 1.1) * scale,
                    width * scale, delay, side * scale)
                   for offset, length, width, delay, side in SMEARS[:strength.smear_count])
    return tuple(streaks), tuple(embers), smears


class FinisherSlashes:
    def __init__(self, *, seed=4021):
        self.seed = seed
        self.reset()

    def reset(self):
        self.random = Random(self.seed)
        self.items = []

    def prune(self, now_seconds):
        self.items = [item for item in self.items if now_seconds - item.created_seconds < FINISHER_SLASH_SECONDS]

    def spawn(self, origin, travel, cut_axis, size, heavy, now_seconds):
        """cut_axis의 화면 베임선을 따라 travel에 가까운 쪽으로 빠져나가는 검광을 만든다."""
        values = (*origin, *travel, *cut_axis, size)
        if not all(map(isfinite, values)) or size <= 0 or hypot(*cut_axis) < 1e-9:
            raise ValueError("피니셔 검광의 위치·방향은 유한하고 크기 배율은 양수다.")
        side = 1 if cut_axis[0] * travel[0] + cut_axis[1] * travel[1] >= 0 else -1
        along = atan2(cut_axis[1] * side, cut_axis[0] * side)
        # 강타 상한을 넘는 몫은 약타 강도로 낮춘다.
        heavy = bool(heavy) and sum(item.heavy for item in self.items) < MAX_HEAVY_SLASHES
        shape = _shape(self.random, along, HEAVY if heavy else NORMAL)
        self.items.append(FinisherSlash(tuple(origin), now_seconds, size, heavy, *shape))
        del self.items[:-MAX_SLASHES]
