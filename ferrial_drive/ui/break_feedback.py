"""제압 게이지의 보간과 적별 록온 형태의 표식."""

from dataclasses import dataclass

from ferrial_drive.animation import ScalarAnimation, ease_in_quad, exponential_out
from .lock_on import LockOnMotion, LockOnVisual


BREAK_COLOR = "#FFBC69"
FILL_SECONDS = .22
FADE_SECONDS = .65


@dataclass(frozen=True, slots=True)
class BreakVisual:
    target_id: str
    body: object
    ratio: float
    opacity: float
    health_ratio: float
    marker: LockOnVisual | None


class BreakFeedback:
    def __init__(self):
        self.animation = ScalarAnimation(0, 0, FILL_SECONDS, elapsed_seconds=FILL_SECONDS)
        self.target_ratio = 0.0
        self.marker = None

    def update(self, target_id, body, ratio, broken, seconds, lock_settings):
        if broken or self.marker is not None:
            self.animation = ScalarAnimation(ratio, ratio, 0)
            self.target_ratio = ratio
        elif ratio != self.target_ratio:
            if ratio > self.target_ratio:
                self.animation = ScalarAnimation(self.animation.value, ratio, FILL_SECONDS, easing=exponential_out)
            elif ratio == 0:
                self.animation = ScalarAnimation(self.animation.value, 0, FADE_SECONDS, easing=ease_in_quad)
            else:
                self.animation = ScalarAnimation(ratio, ratio, FILL_SECONDS, elapsed_seconds=FILL_SECONDS)
            self.target_ratio = ratio
        self.animation.update(seconds)
        if broken:
            if self.marker is None:
                self.marker = LockOnMotion(**lock_settings)
            self.marker.select(target_id, body)
            self.marker.update(seconds)
        else:
            self.marker = None

    @property
    def opacity(self):
        value = self.animation.value
        if self.target_ratio == 0 and self.animation.start_value > .125:
            return max(0.0, 1 - self.animation.elapsed_seconds / FADE_SECONDS)
        return min(1.0, value * 8)
