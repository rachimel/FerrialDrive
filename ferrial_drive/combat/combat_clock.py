"""타격 정지와 슬로를 전투 시간에만 적용하는 시계. 시간은 초이며 창을 소유하지 않는다.

카메라·화면 충격·섬광·파편은 실제 시간을 쓰고, 이동·공격·판정·제압 타이머는 advance의 결과를 쓴다.
"""

from math import isfinite


class CombatClock:
    def __init__(self):
        self.hold_enabled = True  # 사용자 설정의 타격 정지·슬로
        self.reset()

    def reset(self):
        self.stop_remaining_seconds = 0.
        self.slow_remaining_seconds = 0.
        self.slow_scale = 1.
        self.recover_seconds = 0.

    def hold(self, stop_seconds, slow_seconds=0., slow_scale=1., recover_seconds=0.):
        """정지 뒤 슬로를 예약한다. 진행 중이면 각 구간의 남은 시간 중 긴 쪽을 쓴다.

        recover_seconds는 슬로의 마지막 구간에서 원래 속도로 돌아오는 시간이다.
        """
        if (not all(map(isfinite, (stop_seconds, slow_seconds, slow_scale, recover_seconds)))
                or min(stop_seconds, slow_seconds, recover_seconds) < 0 or not 0 < slow_scale <= 1
                or recover_seconds > slow_seconds):
            raise ValueError("정지·슬로 시간은 0 이상, 배율은 0 초과 1 이하, 복귀는 슬로 시간 이내다.")
        if not self.hold_enabled:
            return
        self.stop_remaining_seconds = max(self.stop_remaining_seconds, stop_seconds)
        if slow_seconds >= self.slow_remaining_seconds:
            self.slow_remaining_seconds = slow_seconds
            self.slow_scale, self.recover_seconds = slow_scale, recover_seconds

    def advance(self, real_seconds):
        """실제 경과 시간 가운데 전투가 진행하는 시간을 반환한다. 완전히 멈추면 0이다."""
        stopped = min(real_seconds, self.stop_remaining_seconds)
        self.stop_remaining_seconds -= stopped
        if self.stop_remaining_seconds < 1e-9:
            self.stop_remaining_seconds = 0.
        remaining = real_seconds - stopped
        if remaining < 1e-9:
            return 0.
        slowed = min(remaining, self.slow_remaining_seconds)
        if slowed <= 0:
            return remaining
        scale = self.slow_scale
        if self.recover_seconds and self.slow_remaining_seconds < self.recover_seconds:
            scale += (1 - scale) * (1 - self.slow_remaining_seconds / self.recover_seconds)
        self.slow_remaining_seconds -= slowed
        if self.slow_remaining_seconds < 1e-9:
            self.slow_remaining_seconds = 0.
        return slowed * scale + remaining - slowed
