"""연사가 끊긴 시점을 한 번만 알려 총성의 울림 꼬리를 붙인다. 재생과 사격 규칙은 소유하지 않는다."""


class BurstTail:
    def __init__(self, margin_seconds=.012):
        # 다음 발이 와야 할 시각보다 이만큼 늦으면 연사가 끝난 것으로 본다.
        self.margin_seconds = margin_seconds
        self.reset()

    def reset(self):
        self.seen_shots = 0
        self.pending = False

    def update(self, shots_fired, shot_age_seconds, interval_seconds):
        if shots_fired != self.seen_shots:
            # 발사 수가 줄면 총이 초기화된 것이라 남은 꼬리를 버린다.
            self.pending = shots_fired > self.seen_shots
            self.seen_shots = shots_fired
            return False
        if not self.pending or shot_age_seconds < interval_seconds + self.margin_seconds:
            return False
        self.pending = False
        return True
