"""검 명중 한 번의 충격파 모양. 벌어지는 베인 틈, 직각 파열, 직선 검광, 속도선, 불티로 이룬다.

판정·렌더링과 독립이다. 길이는 월드 픽셀, 속도는 월드 픽셀/초, 각도는 라디안, 시간은 초다.
"""

from dataclasses import dataclass, replace
from math import isfinite, pi, tau
from random import Random

# 마지막까지 남는 불티의 수명
SWORD_BURST_SECONDS = .66


@dataclass(frozen=True)
class BurstStrength:
    """평타와 강타의 차이. 개수와 크기 배율만 다르고 구성은 같다."""
    lance_count: int            # 큰 창 둘을 뺀 작은 쐐기 수(양옆 합)
    lance_scale: float
    line_count: int             # 직각 파열의 속도선
    seam_scale: float
    seam_spark_count: int
    streak_count: int           # 베어 나가는 쪽에 모인 속도선
    streak_scale: float
    ember_count: int
    ember_speed_scale: float
    smear_count: int            # 직선 검광 띠
    smear_scale: float
    flash_scale: float
    flash_opacity: float


HEAVY = BurstStrength(lance_count=8, lance_scale=1., line_count=16, seam_scale=1., seam_spark_count=30,
                      streak_count=96, streak_scale=1., ember_count=240, ember_speed_scale=1.,
                      smear_count=4, smear_scale=1., flash_scale=1., flash_opacity=1.)
NORMAL = BurstStrength(lance_count=4, lance_scale=.6, line_count=6, seam_scale=.66, seam_spark_count=12,
                       streak_count=30, streak_scale=.62, ember_count=60, ember_speed_scale=.72,
                       smear_count=1, smear_scale=.56, flash_scale=.55, flash_opacity=.7)

# 가로 쓸기: 베임선과 직각인 틈·파열·불티를 빼고 베는 방향의 긴 검광을 중심에 둔다.
# 요청한 쪽만 쓰며 지금은 Break Assault의 가로 타격이다.
SWEEP_HEAVY = replace(HEAVY, lance_count=0, line_count=0, seam_scale=0., seam_spark_count=0, smear_count=3,
                      flash_scale=.62)
SWEEP_NORMAL = replace(NORMAL, lance_count=0, line_count=0, seam_scale=0., seam_spark_count=0, smear_count=2,
                       smear_scale=.68, flash_scale=.4)
# 한 줄기가 두드러지고 나머지는 가늘게 따라간다. 형식은 SMEARS와 같다.
SWEEP_SMEARS = ((0., 900, 40, 0., 0.), (.04, 620, 13, .014, 30), (-.06, 460, 8, .024, -34))
# 속도선·불티 가운데 베어 나가는 쪽에 모으는 비율과 퍼짐(라디안)
SWEEP_FORWARD_RATIO, SWEEP_STREAK_SPREAD, SWEEP_EMBER_SPREAD = .88, .13, .3
# 직선 검광: (진행 방향과의 각 차이, 길이, 반폭, 지연, 옆으로 비킨 거리)
SMEARS = ((0., 560, 62, 0., 0.), (.27, 480, 38, .01, 48), (-.3, 430, 28, .018, -40), (.1, 340, 15, .026, 86))
STREAK_COLORS = ((255, 255, 255), (232, 244, 255), (255, 238, 214))


@dataclass(frozen=True)
class SwordBurst:
    origin: tuple
    along: float                # 검이 베어 나가는 방향
    cut: float                  # 화면에 그리는 베임선의 각
    created_seconds: float
    size: float
    heavy: bool
    lances: tuple               # (각, 길이, 폭, 지연)
    lines: tuple                # (각, 시작 거리, 길이, 폭, 지연)
    seam_sparks: tuple          # (베임선 위치 비율, 각, 속도, 수명, 길이, 폭)
    streaks: tuple              # (각, 시작 거리, 길이, 폭, 지연, 수명, 색 번호)
    embers: tuple               # (각, 속도, 수명, 크기, 낙하, 위상, 지연, 큰 조각)
    smears: tuple               # (각, 길이, 반폭, 지연, 옆으로 비킨 거리)
    sweep: bool = False         # 가로 쓸기 모양

    @property
    def strength(self):
        if self.sweep:
            return SWEEP_HEAVY if self.heavy else SWEEP_NORMAL
        return HEAVY if self.heavy else NORMAL


def _shape(random, along, cut, strength, sweep=False):
    normal = cut + pi / 2
    scale = strength.lance_scale
    lances = [] if sweep else [(normal + random.uniform(-.12, .12), random.uniform(190, 235) * scale,
               random.uniform(13, 17) * scale, 0.),
              (normal + pi + random.uniform(-.12, .12), random.uniform(150, 200) * scale,
               random.uniform(11, 15) * scale, .008)]
    for index in range(strength.lance_count):
        side = 0 if index < strength.lance_count // 2 else pi
        lances.append((normal + side + random.uniform(-.75, .75), random.uniform(70, 165) * scale,
                       random.uniform(3, 7) * scale, random.uniform(0, .022)))
    lines = tuple((normal + random.choice((0, pi)) + random.uniform(-1.1, 1.1), random.uniform(60, 120) * scale,
                   random.uniform(40, 130) * scale, random.uniform(1.2, 2.4), random.uniform(0, .035))
                  for _ in range(strength.line_count))
    seam_sparks = tuple((random.uniform(-.7, .7), cut + random.choice((-1, 1)) * (pi / 2) + random.uniform(-.5, .5),
                         random.uniform(170, 620), random.uniform(.08, .22), random.uniform(14, 40),
                         random.uniform(1.4, 3.2)) for _ in range(strength.seam_spark_count))
    streak_ratio, streak_spread = (SWEEP_FORWARD_RATIO, SWEEP_STREAK_SPREAD) if sweep else (.69, .42)
    ember_ratio, ember_spread = (SWEEP_FORWARD_RATIO, SWEEP_EMBER_SPREAD) if sweep else (.625, .72)
    # 속도선과 불티는 약 70%를 베어 나가는 쪽에 몰고 나머지는 사방으로 흩는다.
    streaks = []
    for index in range(strength.streak_count):
        forward = index < strength.streak_count * streak_ratio
        angle = along + random.gauss(0, streak_spread) if forward else random.uniform(0, tau)
        length = random.uniform(70, 300) if forward else random.uniform(40, 130)
        streaks.append((angle, random.uniform(14, 110) * strength.streak_scale, length * strength.streak_scale,
                        random.uniform(.6, 2.3), random.uniform(0, .05), random.uniform(.09, .2),
                        random.randrange(len(STREAK_COLORS))))
    embers = []
    for index in range(strength.ember_count):
        forward = index < strength.ember_count * ember_ratio
        angle = along + random.gauss(0, ember_spread) if forward else random.uniform(0, tau)
        speed = random.uniform(260, 1750) if forward else random.uniform(220, 1000)
        big = index % 11 == 0
        embers.append((angle, speed * strength.ember_speed_scale, random.uniform(.16, .56),
                       random.uniform(5.5, 10) if big else random.uniform(1.2, 3.6), random.uniform(0, 80),
                       random.uniform(0, tau), random.uniform(0, .04), big))
    scale = strength.smear_scale
    smears = tuple((along + offset + random.uniform(-.06, .06), length * random.uniform(.9, 1.1) * scale,
                    width * scale, delay, side * scale)
                   for offset, length, width, delay, side in (SWEEP_SMEARS if sweep else SMEARS)[:strength.smear_count])
    return tuple(lances), lines, seam_sparks, tuple(streaks), tuple(embers), smears


class SwordBursts:
    def __init__(self, settings=None, *, seed=4021):
        settings = settings or {}
        self.enabled = settings.get("enabled", True)
        self.max_count = settings.get("max_count", 8)
        self.max_heavy = settings.get("max_heavy", 3)
        if (type(self.enabled) is not bool or type(self.max_count) is not int or self.max_count < 1
                or type(self.max_heavy) is not int or not 0 <= self.max_heavy <= self.max_count):
            raise ValueError("검 충격파의 활성·동시 상한·강타 상한 설정 오류")
        self.seed = seed
        self.reset()

    def reset(self):
        self.random = Random(self.seed)
        self.items = []

    def prune(self, now_seconds):
        self.items = [item for item in self.items if now_seconds - item.created_seconds < SWORD_BURST_SECONDS]

    def spawn(self, origin, along, cut, size, heavy, now_seconds, *, sweep=False):
        if not isfinite(along) or not isfinite(cut) or not isfinite(size) or size <= 0:
            raise ValueError("검 충격파의 방향은 유한한 라디안, 크기 배율은 양수다.")
        if not self.enabled:
            return
        # 여러 적을 한꺼번에 베면 강타 상한을 넘는 몫은 평타 강도로 낮춘다.
        heavy = bool(heavy) and sum(item.heavy for item in self.items) < self.max_heavy
        strength = (SWEEP_HEAVY if heavy else SWEEP_NORMAL) if sweep else (HEAVY if heavy else NORMAL)
        shape = _shape(self.random, along, cut, strength, sweep)
        self.items.append(SwordBurst(tuple(origin), along, cut, now_seconds, size, heavy, *shape, sweep))
        if len(self.items) > self.max_count:
            del self.items[:-self.max_count]
