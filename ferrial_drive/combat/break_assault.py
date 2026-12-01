"""Break Assault 피니셔의 이동·타격·동작 재배치·연출 시각. 시간은 초이며 창을 소유하지 않는다.

연출 시각(cast)은 게임에서 흐르는 시간이고, 동작 시각(motion)은 기존 플레이어 동작의 재생 위치다.
motion_curve가 둘을 잇고, 같은 동작 시각이 이어지는 구간은 자세를 멈춘 정적이다.
"""

from bisect import bisect_right
from dataclasses import dataclass, fields
from math import isfinite

from ferrial_drive.animation import ease_out_quint

from .assault_camera import AssaultCameraSettings
from .geometry import Vec2


KATANA_MOTION = "break_assault_katana"
SHOTGUN_MOTION = "break_assault_shotgun"
CURVE_FIELDS = ("travel_curve_m", "hits", "motion_curve", "victim_lift_pixels", "fade_curve",
                "victim_push_m", "follow_push_m", "shotgun_motion_curve")


def sample_curve(curve, seconds):
    """(초, 값) 꺾은선의 값. 범위 밖은 양 끝 값을 유지한다."""
    right = bisect_right(curve, (seconds, float("inf")))
    if right == 0 or right == len(curve):
        return curve[max(0, right - 1)][1]
    a, x = curve[right - 1]
    b, y = curve[right]
    return x + (y - x) * (seconds - a) / (b - a)


def sample_eased(curve, seconds):
    """(초, 값) 지점 사이를 easeOutQuint로 잇는다. 구간 초반에 튀어 나가고 끝에서 감긴다."""
    right = bisect_right(curve, (seconds, float("inf")))
    if right == 0 or right == len(curve):
        return curve[max(0, right - 1)][1]
    a, x = curve[right - 1]
    b, y = curve[right]
    return x + (y - x) * ease_out_quint((seconds - a) / (b - a))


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
    # (시각, 암전 불투명도) 꺾은선과 피니셔 전용 카메라
    fade_curve: tuple
    camera: AssaultCameraSettings
    # (시각, 시전 방향 누적 거리 m). 주 대상은 타격에 밀려나고 플레이어는 한 박자 늦게 쫓아간다.
    # 타격 시점과 결정타 이후에는 두 값이 같아 접촉 간격이 유지된다.
    victim_push_m: tuple
    follow_push_m: tuple
    # 결정타가 주 대상을 날려 보내는 거리와 시간
    primary_throw_m: float
    primary_throw_seconds: float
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
        if isinstance(values.get("camera"), dict):
            values["camera"] = AssaultCameraSettings.from_config(values["camera"])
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
        self._validate_push(hit_times)
        for key in ("motion_curve", "victim_lift_pixels", "fade_curve", "victim_push_m", "follow_push_m"):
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
        if (any(not isfinite(v) or v <= 0 for v in (self.sweep_radius_m, self.splash_throw_m, self.primary_throw_m,
                                                 self.primary_throw_seconds))
                or type(self.splash_damage) is not int or self.splash_damage < 0
                or not 0 < self.cripple_health_ratio < 1
                or not hit_times[-1] <= self.aftermath_seconds <= self.duration_seconds):
            raise ValueError("Break Assault 휩쓸기·빈사·여운 설정이 올바르지 않다.")

    def _validate_push(self, hit_times):
        victim, follow = self.victim_push_m, self.follow_push_m
        for curve in (victim, follow):
            if (not curve or not self._ordered(curve) or curve[0] != (0, 0)
                    or any(a[1] > b[1] for a, b in zip(curve, curve[1:]))):
                raise ValueError("밀림과 추격 거리는 0에서 시작해 줄지 않는다.")
        times = sorted({time for time, _ in (*victim, *follow)} | set(hit_times))
        for time in times:
            gap = sample_eased(victim, time) - sample_eased(follow, time)
            if gap < -1e-6 or ((time in hit_times or time >= hit_times[-1]) and abs(gap) > 1e-6):
                raise ValueError("추격은 대상을 앞지르지 않고, 타격 시점과 결정타 이후에는 따라붙는다.")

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
    target_start_m: Vec2 | None = None
    # 맵 끝에 가까우면 밀림과 추격을 같은 비율로 줄인다.
    push_scale: float = 1.0
    # 주 대상이 지형과 교전 구역 안에서 갈 수 있는 직선 거리. 밀림과 비행이 이를 넘지 않는다.
    room_m: float = float("inf")
    dust_distance_m: float = 0.0
    # 결정타가 닿은 순간의 주 대상 위치. 닿지 않았으면 비어 있다.
    throw_from_m: Vec2 | None = None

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

    def victim_position_at(self, seconds):
        """결정타까지 밀려난 주 대상 위치. 결정타 뒤의 비행은 넉백이 맡는다."""
        seconds = min(seconds, self.settings.hits[-1][0])
        return self.target_start_m + self.direction * (
            sample_eased(self.settings.victim_push_m, seconds) * self.push_scale)

    def thrown_position(self):
        """결정타 뒤 날아가는 주 대상 위치."""
        progress = (self.elapsed_seconds - self.settings.hits[-1][0]) / self.settings.primary_throw_seconds
        pushed = self.settings.victim_push_m[-1][1] * self.push_scale
        distance = min(self.settings.primary_throw_m * self.push_scale, max(0.0, self.room_m - pushed))
        return self.throw_from_m + self.direction * (distance * ease_out_quint(min(1.0, max(0.0, progress))))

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
            # 물러남은 처음에 크게 빠지고 감기며 멈춘다.
            retreat = launch - settings.travel(settings.duration_seconds)
            progress = (seconds - settings.launch_seconds) / (settings.duration_seconds - settings.launch_seconds)
            distance = self.approach_m + self.dash_m - retreat * ease_out_quint(min(1.0, progress))
        distance += sample_eased(settings.follow_push_m, seconds) * self.push_scale
        return self.origin + self.direction * distance

    def advance(self, seconds):
        previous = self.elapsed_seconds
        elapsed = previous + seconds
        duration = self.settings.duration_seconds
        self.elapsed_seconds = duration if elapsed + 1e-9 >= duration else elapsed
        return tuple(index for index, (time, _) in enumerate(self.settings.hits)
                     if previous + 1e-9 < time <= self.elapsed_seconds + 1e-9)
