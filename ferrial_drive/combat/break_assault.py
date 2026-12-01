"""Break Assault 피니셔의 이동·타격·동작 재배치·연출 시각. 시간은 초이며 창을 소유하지 않는다.

연출 시각(cast)은 게임에서 흐르는 시간이고, 동작 시각(motion)은 기존 플레이어 동작의 재생 위치다.
motion_curve가 둘을 잇고, 같은 동작 시각이 이어지는 구간은 자세를 멈춘 정적이다.
"""

from bisect import bisect_right
from dataclasses import dataclass, fields
from math import isfinite

from .geometry import Vec2


KATANA_MOTION = "break_assault_katana"
SHOTGUN_MOTION = "break_assault_shotgun"
CURVE_FIELDS = ("travel_curve_m", "hits", "motion_curve", "victim_lift_pixels", "zoom_steps", "fade_curve",
                "shotgun_motion_curve")


def sample_curve(curve, seconds):
    """(초, 값) 꺾은선의 값. 범위 밖은 양 끝 값을 유지한다."""
    right = bisect_right(curve, (seconds, float("inf")))
    if right == 0 or right == len(curve):
        return curve[max(0, right - 1)][1]
    a, x = curve[right - 1]
    b, y = curve[right]
    return x + (y - x) * (seconds - a) / (b - a)


@dataclass(frozen=True)
class BreakAssaultSettings:
    approach_end_seconds: float
    launch_seconds: float
    travel_curve_m: tuple
    hits: tuple
    max_range_m: float
    weak_contact_gap_m: float
    motion_curve: tuple
    # 타격마다 전투를 멈추는 시간. 마지막 값이 결정타다.
    hit_stops_seconds: tuple
    hit_shake_pixels: tuple
    # 첫 타격부터 결정타까지 주 대상을 화면에서 띄우는 높이(확대 전 픽셀)
    victim_lift_pixels: tuple
    # (시각, 카메라 확대) 단계와 (시각, 암전 불투명도) 꺾은선
    zoom_steps: tuple
    fade_curve: tuple
    # 결정타가 휩쓰는 주 대상 중심의 원. Break가 아닌 적은 피해를 받고 밀린다.
    sweep_radius_m: float
    splash_damage: int
    splash_throw_m: float
    cripple_health_ratio: float
    # 결정타 뒤 주 대상 자리에서 한 번 더 폭발하는 시각
    aftermath_seconds: float
    # 샷건 동작의 재배치 곡선. 비우면 motion_curve를 함께 쓴다.
    shotgun_motion_curve: tuple = ()

    @classmethod
    def from_config(cls, config):
        values = dict(config)
        for key in (key for key in CURVE_FIELDS if key in values):
            values[key] = tuple(tuple(row) for row in values[key])
        for key in ("hit_stops_seconds", "hit_shake_pixels"):
            values[key] = tuple(values[key])
        return cls(**values)

    def __post_init__(self):
        curve = self.travel_curve_m
        hit_times = tuple(t for t, _ in self.hits)
        if (len(curve) < 2 or curve[0] != (0, 0) or not self._ordered(curve)
                or len(hit_times) != 4 or any(a >= b for a, b in zip(hit_times, hit_times[1:]))
                or not 0 < self.approach_end_seconds <= hit_times[0] < hit_times[-1] < self.launch_seconds
                < self.duration_seconds
                or any(type(amount) is not int or amount < 1 for _, amount in self.hits)
                or not isfinite(self.max_range_m) or not isfinite(self.weak_contact_gap_m)
                or not 0 < self.weak_contact_gap_m < self.max_range_m
                or not 0 < self.travel(self.approach_end_seconds) < self.travel(self.launch_seconds)):
            raise ValueError("Break Assault 이동·타격 설정이 올바르지 않다.")
        for key in ("motion_curve", "victim_lift_pixels", "zoom_steps", "fade_curve"):
            rows = getattr(self, key)
            if not rows or not self._ordered(rows) or any(value < 0 for _, value in rows):
                raise ValueError(f"Break Assault {key}는 시각이 커지는 0 이상의 값이다.")
        for curve in (self.motion_curve, *((self.shotgun_motion_curve,) if self.shotgun_motion_curve else ())):
            if (not self._ordered(curve) or curve[0][0] != 0 or abs(curve[-1][0] - self.duration_seconds) > 1e-9
                    or any(a[1] > b[1] for a, b in zip(curve, curve[1:]))):
                raise ValueError("동작 시각은 연출 전체를 덮고 되감지 않는다.")
        if (len(self.hit_stops_seconds) != 4 or len(self.hit_shake_pixels) != 4
                or any(not isfinite(v) or v < 0 for v in (*self.hit_stops_seconds, *self.hit_shake_pixels))):
            raise ValueError("타격 정지와 화면 흔들림은 타격마다 0 이상의 값이다.")
        if (any(not isfinite(v) or v <= 0 for v in (self.sweep_radius_m, self.splash_throw_m))
                or type(self.splash_damage) is not int or self.splash_damage < 0
                or not 0 < self.cripple_health_ratio < 1
                or not hit_times[-1] <= self.aftermath_seconds <= self.duration_seconds):
            raise ValueError("Break Assault 휩쓸기·빈사·여운 설정이 올바르지 않다.")

    @staticmethod
    def _ordered(curve):
        return (all(len(row) == 2 and all(map(isfinite, row)) for row in curve)
                and all(a[0] < b[0] for a, b in zip(curve, curve[1:])))

    @property
    def duration_seconds(self):
        return self.travel_curve_m[-1][0]

    def travel(self, seconds):
        return sample_curve(self.travel_curve_m, seconds)

    def motion_seconds(self, seconds, motion=KATANA_MOTION):
        shotgun = motion == SHOTGUN_MOTION and self.shotgun_motion_curve
        return sample_curve(self.shotgun_motion_curve if shotgun else self.motion_curve, seconds)

    def zoom_at(self, seconds):
        return self.zoom_steps[max(0, bisect_right(self.zoom_steps, (seconds, float("inf"))) - 1)][1]

    def fade_at(self, seconds):
        return sample_curve(self.fade_curve, seconds)


@dataclass
class BreakAssaultCast:
    settings: BreakAssaultSettings
    target_id: str
    motion: str
    origin: Vec2
    direction: Vec2
    approach_m: float
    dash_m: float
    contact_radius_m: float
    elapsed_seconds: float = 0.0
    aftermath_done: bool = False
    target_ground_m: Vec2 | None = None

    @property
    def motion_seconds(self):
        return self.settings.motion_seconds(self.elapsed_seconds, self.motion)

    @property
    def victim_lift_pixels(self):
        """주 대상이 들려 있는 높이. 첫 타격 전과 결정타 뒤에는 None이다."""
        hits = self.settings.hits
        if not hits[0][0] <= self.elapsed_seconds < hits[-1][0]:
            return None
        return sample_curve(self.settings.victim_lift_pixels, self.elapsed_seconds)

    def position_at(self, seconds):
        settings = self.settings
        travel = settings.travel(seconds)
        approach = settings.travel(settings.approach_end_seconds)
        launch = settings.travel(settings.launch_seconds)
        if seconds <= settings.approach_end_seconds:
            distance = self.approach_m * travel / approach
        elif seconds < settings.launch_seconds:
            distance = self.approach_m + self.dash_m * (travel - approach) / (launch - approach)
        else:
            distance = self.approach_m + self.dash_m + travel - launch
        return self.origin + self.direction * distance

    def advance(self, seconds):
        previous = self.elapsed_seconds
        elapsed = previous + seconds
        duration = self.settings.duration_seconds
        self.elapsed_seconds = duration if elapsed + 1e-9 >= duration else elapsed
        return tuple(index for index, (time, _) in enumerate(self.settings.hits)
                     if previous + 1e-9 < time <= self.elapsed_seconds + 1e-9)
