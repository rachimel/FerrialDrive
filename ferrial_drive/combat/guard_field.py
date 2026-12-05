"""자동 가드 막의 피격 구멍과 표시 시간. 판정·렌더러와 독립이다.

막은 맞을 때만 드러나고 연타 동안 하나를 유지한다. 구멍은 맞은 쪽에 생기며 눌림과 되튕김이 없다.
"""

from dataclasses import dataclass
from math import exp, hypot, isfinite, pi

# 셰이더의 배열 크기와 같아야 한다.
MAX_HOLES = 8


@dataclass(frozen=True)
class GuardFieldSettings:
    """각도는 구 위의 구멍 반각(라디안), 시간은 초다. 약·강 값은 타격 피해에 따라 보간한다."""

    enabled: bool = True
    weak_damage: float = 20
    light_hold_seconds: float = .016
    heavy_hold_seconds: float = .036
    light_hole_radians: float = .14
    heavy_hole_radians: float = .40
    travel_seconds: float = .03
    close_seconds: float = .17
    linger_seconds: float = .14
    fade_seconds: float = .085
    hole_lifetime_seconds: float = .45
    break_hold_seconds: float = .115
    break_hole_radians: float = .46
    break_spread_seconds: float = .3
    break_fade_start_seconds: float = .3
    break_fade_seconds: float = .2
    # 플레이어 표시 영역 높이에 대한 구의 반지름과 중심 높이
    radius_height_ratio: float = .62
    center_height_ratio: float = .52
    # 경감한 타격의 피해가 이 값 이상이면 강타 효과음을 쓴다.
    heavy_sound_damage: float = 50

    def __post_init__(self):
        for name, value in vars(self).items():
            if name != "enabled" and (not isfinite(value) or value <= 0):
                raise ValueError(f"가드 막 설정은 양수 유한값이어야 한다. {name}")


def smooth(value):
    value = max(0.0, min(1.0, value))
    return value * value * (3 - 2 * value)


@dataclass(frozen=True)
class GuardHit:
    aim: tuple  # 구 중심에서 접점을 향한 단위 벡터. x 오른쪽, y 아래, z 화면 앞
    born_seconds: float
    strength: float  # 0 약타 ~ 1 돌파 직전
    broken: bool
    seed: int


class GuardField:
    def __init__(self, settings=None, *, break_threshold=150):
        self.settings = GuardFieldSettings(**(settings or {}))
        self.break_threshold = break_threshold
        self.reset()

    def reset(self):
        self.time_seconds = 0.0
        self.hits = []
        self.appeared_seconds = None
        self.sequence = 0

    @property
    def active(self):
        return self.appeared_seconds is not None

    def absorb(self, direction, damage):
        """가드가 경감한 타격. direction은 공격이 나아가는 화면 방향이고 없으면 오른쪽에서 온 것으로 본다."""
        return self._add(direction, damage, False)

    def shatter(self, direction, damage):
        """가드를 돌파한 타격. 구멍이 구 전체로 번지고 막이 사라진다."""
        return self._add(direction, damage, True)

    def _add(self, direction, damage, broken):
        if not self.settings.enabled:
            return None
        dx, dy = direction or (-1.0, 0.0)
        length = hypot(dx, dy)
        dx, dy = (dx / length, dy / length) if length > 1e-9 else (-1.0, 0.0)
        # 접점은 공격이 온 쪽이며, 구멍이 보이도록 화면 앞쪽으로 조금 돌린다.
        aim = (-dx * .86, -dy * .86, .51)
        norm = hypot(*aim)
        span = max(1e-9, self.break_threshold - self.settings.weak_damage)
        strength = max(0.0, min(1.0, (damage - self.settings.weak_damage) / span))
        if self.appeared_seconds is None or any(hit.broken for hit in self.hits):
            self.hits = []
            self.appeared_seconds = self.time_seconds
        self.sequence += 1
        hit = GuardHit(tuple(value / norm for value in aim), self.time_seconds, strength, broken, self.sequence)
        self.hits.append(hit)
        if len(self.hits) > MAX_HOLES:
            del self.hits[0]
        return hit

    def update(self, seconds):
        if not isfinite(seconds) or seconds < 0:
            raise ValueError("가드 막 갱신 시간은 0 이상의 유한한 초다.")
        self.time_seconds += seconds
        if self.appeared_seconds is None:
            return
        shattered = next((hit for hit in self.hits if hit.broken), None)
        if shattered is not None:
            if self.age(shattered) >= max(self.settings.break_fade_start_seconds + self.settings.break_fade_seconds, .85):
                self.hits, self.appeared_seconds = [], None
            return
        last = self.hits[-1]
        self.hits = [hit for hit in self.hits if hit is last or self.age(hit) < self.settings.hole_lifetime_seconds]
        if self.age(last) >= self.settings.hole_lifetime_seconds and self.visibility() < .01:
            self.hits, self.appeared_seconds = [], None

    def age(self, hit):
        return self.time_seconds - hit.born_seconds

    def hold_seconds(self, hit):
        s = self.settings
        return s.break_hold_seconds if hit.broken else (
            s.light_hold_seconds + (s.heavy_hold_seconds - s.light_hold_seconds) * hit.strength)

    def peak_angle(self, hit):
        s = self.settings
        return s.break_hole_radians if hit.broken else (
            s.light_hole_radians + (s.heavy_hole_radians - s.light_hole_radians) * hit.strength)

    def hole_angle(self, hit, age=None):
        """구멍은 공격이 밀고 들어오며 벌어지고, 지나간 뒤 되튕김 없이 오므라든다."""
        s = self.settings
        age = self.age(hit) if age is None else age
        hold, peak = self.hold_seconds(hit), self.peak_angle(hit)
        start = hold * .35
        opened = peak * smooth((age - start) / (hold - start + s.travel_seconds))
        if hit.broken:
            return opened + (pi * 1.05 - peak) * smooth((age - s.break_hold_seconds) / s.break_spread_seconds)
        return opened * (1 - smooth((age - hold - .07) / s.close_seconds))

    def push(self, hit):
        """막이 안쪽으로 눌린 정도. 한 번 눌렸다 풀린다."""
        age, hold = self.age(hit), self.hold_seconds(hit)
        return smooth(age / (hold + self.settings.travel_seconds)) * (1 - smooth((age - hold - .05) / .15))

    def visibility(self):
        if self.appeared_seconds is None or not self.hits:
            return 0.0
        s = self.settings
        shattered = next((hit for hit in self.hits if hit.broken), None)
        if shattered is not None:
            return 1 - smooth((self.age(shattered) - s.break_fade_start_seconds) / s.break_fade_seconds)
        appear = min(1.0, (self.time_seconds - self.appeared_seconds + .004) / .012)
        return appear * exp(-max(0.0, self.age(self.hits[-1]) - s.linger_seconds) / s.fade_seconds)
