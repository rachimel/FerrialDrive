"""연사 중간에 도탄음을 섞을 발을 불규칙하게 고른다. 재생과 명중 판정은 소유하지 않는다."""

from random import Random


class RicochetGate:
    def __init__(self, min_shots=5, max_shots=11, seed=523):
        if not 1 <= min_shots <= max_shots:
            raise ValueError("도탄 간격은 1발 이상이고 최소가 최대보다 크지 않아야 한다.")
        self.min_shots, self.max_shots = min_shots, max_shots
        self.random = Random(seed)
        self.reset()

    def reset(self):
        self.remaining = self.random.randint(self.min_shots, self.max_shots)

    def update(self, new_shots):
        """이번 갱신에 나간 발 수를 받아 도탄음을 낼 차례인지 알린다."""
        self.remaining -= new_shots
        if self.remaining > 0:
            return False
        self.reset()
        return True
