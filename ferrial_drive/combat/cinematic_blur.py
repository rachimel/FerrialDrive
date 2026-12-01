"""피니셔·필살기의 카메라 워킹과 충격파에 쓰는 모션 블러 양. 렌더러와 독립이다.

평행 이동과 화면 킥은 방향성 블러, 확대 변화와 충격파는 한 점에서 퍼지는 방사형 블러다.
길이는 화면 픽셀, 방사형 양은 중심에서의 거리에 곱하는 비율이다.
"""

from dataclasses import dataclass, fields
from math import hypot, isfinite


@dataclass(frozen=True)
class CinematicBlurSettings:
    enabled: bool = True
    # 한 갱신의 화면 이동·확대 변화 가운데 번지게 할 비율
    shutter: float = .9
    zoom_shutter: float = 1.4
    max_length_pixels: float = 38
    max_zoom_amount: float = .11
    # 갱신마다 남는 비율. 타격 직후의 번짐이 몇 프레임 이어진다.
    release: float = .74
    samples: int = 33
    # 결정타 충격파가 옅어질수록 강해지는 방사형 블러: 최대 양과 (시작, 최대, 끝) 초
    wave_zoom_amount: float = .13
    wave_seconds: tuple = (.08, .55, 1.05)

    @classmethod
    def from_config(cls, config):
        values = dict(config or {})
        if "wave_seconds" in values:
            values["wave_seconds"] = tuple(values["wave_seconds"])
        unknown = set(values) - {field.name for field in fields(cls)}
        if unknown:
            raise ValueError(f"지원하지 않는 연출 블러 설정: {sorted(unknown)}")
        return cls(**values)

    def __post_init__(self):
        amounts = (self.shutter, self.zoom_shutter, self.max_length_pixels, self.max_zoom_amount, self.wave_zoom_amount)
        if (type(self.enabled) is not bool or any(not isfinite(v) or v < 0 for v in amounts)
                or not 0 <= self.release < 1 or type(self.samples) is not int or not 2 <= self.samples <= 65
                or len(self.wave_seconds) != 3 or not 0 <= self.wave_seconds[0] < self.wave_seconds[1]
                < self.wave_seconds[2]):
            raise ValueError("연출 블러의 길이·비율·표본·충격파 시각 설정이 올바르지 않다.")


def _smooth(value):
    value = min(1., max(0., value))
    return value * value * (3 - 2 * value)


class CinematicBlur:
    """갱신 사이의 카메라 변화를 기록한다."""

    # 이보다 작은 번짐은 필터를 걸지 않는다.
    MIN_LENGTH_PIXELS = .6
    MIN_ZOOM_AMOUNT = .004

    def __init__(self, settings=None):
        self.settings = settings or CinematicBlurSettings()
        self.reset()

    def reset(self):
        self.previous = None
        self.displacement = 0., 0.
        self.zoom_amount = 0.

    def track(self, position_world, zoom, offset_pixels, *, active):
        """카메라를 갱신한 뒤 한 번 호출한다. 연출 밖에서는 기록을 비운다."""
        if not active or not self.settings.enabled:
            self.reset()
            return
        current = tuple(position_world), zoom, tuple(offset_pixels)
        previous, self.previous = self.previous, current
        if previous is None:
            return
        settings = self.settings
        # 카메라가 오른쪽으로 가면 화면 속 세계는 왼쪽으로 흐른다. 화면 킥은 그대로 더한다.
        moved = tuple((before - after) * zoom + kick - old_kick for before, after, kick, old_kick
                      in zip(previous[0], current[0], current[2], previous[2]))
        length = hypot(*moved)
        scale = min(settings.shutter, settings.max_length_pixels / length) if length > 1e-9 else 0.
        fresh = moved[0] * scale, moved[1] * scale
        kept = self.displacement[0] * settings.release, self.displacement[1] * settings.release
        self.displacement = max(fresh, kept, key=lambda value: hypot(*value))
        zoomed = min(settings.max_zoom_amount, abs(zoom / previous[1] - 1) * settings.zoom_shutter)
        self.zoom_amount = max(zoomed, self.zoom_amount * settings.release)

    def wave_amount(self, age_seconds):
        """충격파가 옅어지며 커지고, 다 사라질 때 풀리는 방사형 블러 양."""
        start, peak, end = self.settings.wave_seconds
        if not self.settings.enabled or not start < age_seconds < end:
            return 0.
        rise = _smooth((age_seconds - start) / (peak - start))
        return self.settings.wave_zoom_amount * rise * (1 - _smooth((age_seconds - peak) / (end - peak)))

    def request(self, screen_center, wave_age_seconds=None, wave_center=None):
        """(방향 변위, 방사형 양, 방사 중심). 번짐이 없으면 None이다."""
        wave = 0. if wave_age_seconds is None else self.wave_amount(wave_age_seconds)
        amount = max(wave, self.zoom_amount)
        center = wave_center if wave > self.zoom_amount else screen_center
        displacement = self.displacement
        if hypot(*displacement) < self.MIN_LENGTH_PIXELS:
            displacement = 0., 0.
        if amount < self.MIN_ZOOM_AMOUNT:
            amount = 0.
        if displacement == (0., 0.) and not amount:
            return None
        return displacement, amount, tuple(center)
