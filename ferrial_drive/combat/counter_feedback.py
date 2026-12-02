"""카운터 성공의 수치와 화면 연출 시각. 확대·섬광은 실제 초로 진행하며 렌더러와 독립이다."""

from dataclasses import dataclass, field, fields
from math import isfinite


@dataclass(frozen=True)
class CounterFeedbackSettings:
    stop_seconds: float = .08
    # 슬로 중에는 적 자세 갱신도 느려져 끊겨 보이므로 카운터에는 쓰지 않는다.
    slow_seconds: float = 0
    slow_scale: float = .3
    slow_recover_seconds: float = 0
    zoom_multiplier: float = 1.25
    zoom_hold_seconds: float = .45
    shake_pixels: float = 44
    landing_shake_pixels: float = 24
    flash_seconds: float = .09
    flash_opacity: float = .6
    # 범위 카운터. 캡슐은 플레이어에서 받아친 적 방향으로 뻗는다.
    capsule_length_m: float = 30
    capsule_radius_m: float = 10
    ripple_seconds: float = .03
    throw_seconds: float = .35
    throw_distance_m_by_kind: dict = field(default_factory=lambda: {"small": 6., "medium": 4.5, "humanoid": 4., "drone": 4.})

    @classmethod
    def from_config(cls, config):
        return cls(**(config or {}))

    def __post_init__(self):
        positive = ("zoom_multiplier", "capsule_length_m", "capsule_radius_m", "throw_seconds", "flash_seconds",
                    "slow_scale")
        for row in fields(self):
            if row.name == "throw_distance_m_by_kind":
                continue
            value = getattr(self, row.name)
            if not isfinite(value) or value < 0 or (row.name in positive and value == 0):
                raise ValueError(f"카운터 연출 설정 {row.name}의 값이 범위를 벗어났다.")
        if self.slow_scale > 1 or self.slow_recover_seconds > self.slow_seconds or self.flash_opacity > 1:
            raise ValueError("슬로 배율·복귀 시간·섬광 불투명도가 범위를 벗어났다.")
        if any(not isfinite(value) or value <= 0 for value in self.throw_distance_m_by_kind.values()):
            raise ValueError("카운터로 밀리는 거리는 양수 유한값이다.")


class CounterFeedback:
    def __init__(self, settings):
        self.settings = settings
        self.reset()

    def reset(self):
        self.elapsed_seconds = None
        self.focus_m = None
        self.peak_opacity = self.settings.flash_opacity

    def start(self, focus_m, *, flash_opacity=None):
        """flash_opacity를 주면 이번 섬광만 그 세기로 낸다."""
        self.elapsed_seconds, self.focus_m = 0., focus_m
        self.peak_opacity = self.settings.flash_opacity if flash_opacity is None else flash_opacity

    def update(self, real_seconds):
        if self.elapsed_seconds is None:
            return
        self.elapsed_seconds += real_seconds
        if self.elapsed_seconds >= max(self.settings.zoom_hold_seconds, self.settings.flash_seconds):
            self.reset()

    @property
    def framing(self):
        """두 기체를 확대해 잡는 구간인지 여부."""
        return self.elapsed_seconds is not None and self.elapsed_seconds < self.settings.zoom_hold_seconds

    @property
    def flash_opacity(self):
        if self.elapsed_seconds is None or self.elapsed_seconds >= self.settings.flash_seconds:
            return 0.
        return self.peak_opacity * (1 - self.elapsed_seconds / self.settings.flash_seconds) ** 2
