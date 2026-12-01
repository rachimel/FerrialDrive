"""적이 하늘에서 떨어져 내리는 등장의 시간·높이. 그리기와 착지 효과는 호출자가 맡는다."""

from math import isfinite

# 화면 위쪽 밖에서 시작하는 높이(확대 1 기준 화면 픽셀)와 낙하 시간(초). 중력처럼 점점 빨라진다.
DROP_HEIGHT_PIXELS = 1100
DROP_SECONDS = 0.45
# 같은 웨이브 안에서 다음 적이 떨어지기 시작하는 간격(초)
DROP_STAGGER_SECONDS = 0.18


class EnemyDrops:
    def __init__(self, *, height_pixels=DROP_HEIGHT_PIXELS, fall_seconds=DROP_SECONDS):
        if not (isfinite(height_pixels) and height_pixels > 0 and isfinite(fall_seconds) and fall_seconds > 0):
            raise ValueError("낙하 높이와 시간은 양수다.")
        self.height_pixels, self.fall_seconds = height_pixels, fall_seconds
        self.elapsed = {}  # 적 ID → 낙하 시작부터 지난 시간(초). 시작 전이면 음수다.

    @property
    def active(self):
        return bool(self.elapsed)

    def start(self, enemy_ids, *, stagger_seconds=DROP_STAGGER_SECONDS):
        if not isfinite(stagger_seconds) or stagger_seconds < 0:
            raise ValueError("낙하 간격은 0 이상의 초다.")
        for index, enemy_id in enumerate(enemy_ids):
            self.elapsed[enemy_id] = -index * stagger_seconds

    def update(self, seconds):
        """시간을 흘리고 이번에 착지한 적 ID를 시작 순서대로 반환한다."""
        if not isfinite(seconds) or seconds < 0:
            raise ValueError("경과 시간은 0 이상의 유한한 초다.")
        landed = []
        for enemy_id in tuple(self.elapsed):
            self.elapsed[enemy_id] += seconds
            if self.elapsed[enemy_id] >= self.fall_seconds:
                del self.elapsed[enemy_id]
                landed.append(enemy_id)
        return landed

    def lift(self, enemy_id):
        """바닥에서의 높이(픽셀). 낙하 중이 아니면 0이다."""
        elapsed = self.elapsed.get(enemy_id)
        if elapsed is None:
            return 0.0
        progress = max(0.0, elapsed) / self.fall_seconds
        return self.height_pixels * (1 - progress * progress)

    def lifts(self):
        return {enemy_id: self.lift(enemy_id) for enemy_id in self.elapsed}

    def clear(self):
        self.elapsed.clear()
