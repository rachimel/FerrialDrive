"""훈련용 Break Assault의 이동 곡선과 타격 시각."""

from bisect import bisect_right
from dataclasses import dataclass
from math import isfinite

from .geometry import Vec2


KATANA_MOTION = "break_assault_katana"
SHOTGUN_MOTION = "break_assault_shotgun"


@dataclass(frozen=True)
class BreakAssaultSettings:
    approach_end_seconds: float
    launch_seconds: float
    travel_curve_m: tuple
    hits: tuple
    max_range_m: float
    weak_contact_gap_m: float
    damage_multiplier: float

    @classmethod
    def from_config(cls, config):
        values = dict(config)
        for key in ("travel_curve_m", "hits"):
            values[key] = tuple(tuple(row) for row in values[key])
        return cls(**values)

    def __post_init__(self):
        curve = self.travel_curve_m
        times = tuple(t for t, _ in curve)
        hit_times = tuple(t for t, _ in self.hits)
        if (len(curve) < 2 or curve[0] != (0, 0) or any(a >= b for a, b in zip(times, times[1:]))
                or any(not isfinite(x) for row in curve for x in row)
                or len(hit_times) != 4 or any(a >= b for a, b in zip(hit_times, hit_times[1:]))
                or not 0 < self.approach_end_seconds <= hit_times[0] < hit_times[-1] < self.launch_seconds < times[-1]
                or any(type(amount) is not int or amount < 1 for _, amount in self.hits)
                or not isfinite(self.max_range_m) or not isfinite(self.weak_contact_gap_m)
                or not 0 < self.weak_contact_gap_m < self.max_range_m or not 0 < self.damage_multiplier <= 1
                or not 0 < self.travel(self.approach_end_seconds) < self.travel(self.launch_seconds)):
            raise ValueError("Break Assault 이동·타격 설정이 올바르지 않다.")

    @property
    def duration_seconds(self):
        return self.travel_curve_m[-1][0]

    def travel(self, seconds):
        curve = self.travel_curve_m
        right = bisect_right(curve, (seconds, float("inf")))
        if right == 0 or right == len(curve):
            return curve[max(0, right - 1)][1]
        a, x = curve[right - 1]
        b, y = curve[right]
        return x + (y - x) * (seconds - a) / (b - a)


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

    @property
    def airborne(self):
        return self.elapsed_seconds >= self.settings.launch_seconds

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
