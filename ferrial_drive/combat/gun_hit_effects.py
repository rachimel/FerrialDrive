"""총탄 직격 한 번의 섬광·화염·먼지·불꽃 모양을 정한다. 판정·렌더링과 독립이다.

평타와 강타를 구분한다. 강타만 화염·지면 빛·2차 섬광·파면과 둥근 먼지를 낸다.
Overdrive는 에너지 폭발이 주역이라 2차 섬광을 빼고 불꽃 소나기와 도탄을 덜어낸다.
길이·속도의 단위는 월드 픽셀, 각도는 라디안, 시간은 초다.
"""

from dataclasses import dataclass
from math import atan2, tau
from random import Random

# 마지막까지 남는 강타 먼지의 수명. 이 시간이 지나면 피격 기록을 지운다.
GUN_HIT_SECONDS = .36
# 강타는 직전 강타 뒤 최소 세 발이 지나야 하며, 다섯 발째에는 반드시 낸다.
ACCENT_MIN_HITS = 3
ACCENT_MAX_HITS = 5
ACCENT_CHANCE = .45
# 샷건처럼 한 순간에 여러 발이 맞아도 화염이 몰리지 않게 하는 간격
ACCENT_MIN_SECONDS = .12
# Overdrive 직격에 남기는 불꽃 소나기(강타, 평타)와 도탄 수
OVERDRIVE_ACCENT_SHOWER, OVERDRIVE_NORMAL_SHOWER = 10, 3
OVERDRIVE_RICOCHETS = 2


@dataclass(frozen=True)
class GunHit:
    contact: tuple          # 실제 접점
    center: tuple           # 같은 그림이 겹치지 않게 흔든 표시 중심
    back_angle: float       # 탄이 온 쪽
    created_seconds: float
    size: float
    accent: bool
    turn: float             # 화염·파면·먼지 변형을 고르는 각
    spikes: tuple           # (각, 길이, 폭)
    ricochets: tuple        # (각, 속도, 수명, 꼬리 시간, 폭)
    puffs: tuple            # (오프셋 x, y, 각, 속도, 반경, 시작 회전, 회전 속도)
    pops: tuple             # (지연, x, y, 회전, 크기)
    shower: tuple           # (각, 속도, 초기 상승, 수명, 폭)
    overdrive: bool = False  # 화염·먼지를 Overdrive 색으로 그린다.


class GunHitSpawner:
    def __init__(self, seed=907):
        self.seed = seed
        self.reset()

    def reset(self):
        self.random = Random(self.seed)
        self.hits_since_accent = 0
        self.last_accent_seconds = -1.

    def _next_is_accent(self, now_seconds):
        self.hits_since_accent += 1
        if (self.hits_since_accent < ACCENT_MIN_HITS
                or 0 <= now_seconds - self.last_accent_seconds < ACCENT_MIN_SECONDS):
            return False
        if not (self.random.random() < ACCENT_CHANCE or self.hits_since_accent >= ACCENT_MAX_HITS):
            return False
        self.hits_since_accent = 0
        self.last_accent_seconds = now_seconds
        return True

    def spawn(self, position, direction, now_seconds, *, overdrive=False):
        """direction은 정규화한 탄 진행 방향이다."""
        rng = self.random
        back = atan2(-direction.y, -direction.x)
        x, y = position.x + rng.uniform(-15, 15), position.y + rng.uniform(-13, 13)
        accent = self._next_is_accent(now_seconds)
        spikes = []
        for index in range(rng.randint(5, 7) + (3 if accent else 0)):
            if index < 3:  # 탄이 온 쪽으로 뿜는 긴 가시
                angle, length = back + rng.uniform(-.85, .85), rng.uniform(62, 112)
            else:
                angle, length = rng.uniform(0, tau), rng.uniform(24, 50)
            spikes.append((angle, length, rng.uniform(6.5, 11)))
        ricochets = []
        for index in range(rng.randint(3, 4)):
            side = rng.choice((-1, 1)) * rng.uniform(.35, 1.55)
            long = index == 0 and rng.random() < .55
            ricochets.append((back + side, rng.uniform(1900, 2800) if long else rng.uniform(900, 1650),
                              rng.uniform(.09, .17), rng.uniform(.060, .085) if long else rng.uniform(.030, .048),
                              rng.uniform(3.2, 4.6)))
        puffs = tuple((rng.uniform(-10, 10), rng.uniform(-9, 7), back + rng.uniform(-.9, .9), rng.uniform(45, 130),
                       rng.uniform(34, 52), rng.uniform(0, tau), rng.uniform(-1.4, 1.4))
                      for _ in range(2))
        pops = tuple((rng.uniform(.028, .095), x + rng.uniform(-30, 30), y + rng.uniform(-24, 20), rng.uniform(0, tau),
                      rng.uniform(12, 22)) for _ in range(3 if accent else 0))
        shower = []
        for _ in range(28 if accent else 8):
            angle = back + rng.gauss(0, .85)
            shower.append((angle, rng.uniform(260, 900), rng.uniform(-240, 60), rng.uniform(.16, .42),
                           rng.uniform(1.1, 2.4)))
        size = rng.uniform(.82, 1.18) * (1.34 if accent else 1)
        if overdrive:
            # 난수 순서를 평상시와 같게 두려고 모두 뽑은 뒤 덜어낸다.
            shower = shower[:OVERDRIVE_ACCENT_SHOWER if accent else OVERDRIVE_NORMAL_SHOWER]
            ricochets, pops = ricochets[:OVERDRIVE_RICOCHETS], ()
        return GunHit((position.x, position.y), (x, y), back, now_seconds, size, accent, rng.uniform(0, tau),
                      tuple(spikes), tuple(ricochets), puffs, pops, tuple(shower), overdrive)
