"""Overdrive 표현 전환과 미세 진동. 전투 배율·입력·게임 시간은 변경하지 않는다."""

from math import isfinite, sin, tau

from ferrial_drive.animation import ScalarAnimation


class OverdriveFeedback:
    def __init__(self, *, enabled=True, enter_seconds=0.35, exit_seconds=0.55,
                 shake_pixels=2.2, shake_hz=17, afterimage_opacity=0.16):
        if (not all(isfinite(v) and v > 0 for v in (enter_seconds, exit_seconds, shake_hz))
                or not isfinite(shake_pixels) or shake_pixels < 0
                or not isfinite(afterimage_opacity) or not 0 <= afterimage_opacity < 1):
            raise ValueError("Overdrive 표현의 시간·진동·잔상 범위 오류")
        self.enabled = enabled
        self.enter_seconds, self.exit_seconds = enter_seconds, exit_seconds
        self.shake_pixels, self.shake_hz = shake_pixels, shake_hz
        self.afterimage_opacity = afterimage_opacity
        self.reset(False)

    def reset(self, active):
        self.active = bool(active)
        self.animation = ScalarAnimation(float(active), float(active), self.enter_seconds)
        self.rim_animation = ScalarAnimation(float(active), float(active), self.enter_seconds)
        self.elapsed_seconds = 0
        self.delta_seconds = 1 / 60

    def update(self, active, seconds, *, ready=False, standby_rim_strength=0.25):
        if not isfinite(seconds) or seconds < 0:
            raise ValueError("Overdrive 표현 시간은 0 이상의 유한한 초 단위다.")
        if bool(active) != self.active:
            self.active = bool(active)
            self.animation = ScalarAnimation(self.ratio, float(active),
                                             self.enter_seconds if active else self.exit_seconds)
        self.animation.update(seconds)
        rim_target = 1 if active else standby_rim_strength if ready else 0
        if rim_target != self.rim_animation.end_value:
            self.rim_animation = ScalarAnimation(self.rim_animation.value, rim_target,
                                                 self.enter_seconds if rim_target else self.exit_seconds)
        self.rim_animation.update(seconds)
        self.elapsed_seconds += seconds
        self.delta_seconds = seconds

    @property
    def ratio(self):
        return self.animation.value if self.enabled else float(self.active)

    @property
    def offset_pixels(self):
        phase = tau * self.shake_hz * self.elapsed_seconds
        strength = self.shake_pixels * self.ratio if self.enabled else 0
        return (strength * (0.7 * sin(phase) + 0.3 * sin(phase * 1.73)),
                strength * (0.7 * sin(phase * 1.19 + 0.8) + 0.3 * sin(phase * 2.11)))

    @property
    def rim_ratio(self):
        return self.rim_animation.value

    @property
    def history_opacity(self):
        # 60Hz 기준의 감쇠 시간을 유지한다. 긴 프레임에는 오래된 잔상을 줄인다.
        return self.ratio * self.afterimage_opacity ** max(0.01, self.delta_seconds * 60)
