"""한꺼번에 몰리는 표현 효과의 생성 수를 보관 상한과 수명에 맞춰 제한한다.

피해·판정에는 사용하지 않는다. 상한 안의 요청은 모두 허용한다.
"""

from math import isfinite


class EffectBudget:
    """처음에는 상한만큼 허용하고, 수명 동안 상한만큼 다시 채우는 토큰 버킷."""

    def __init__(self, capacity, lifetime_seconds):
        if type(capacity) is not int or capacity < 1:
            raise ValueError("효과 상한은 1 이상의 정수여야 한다.")
        if not isfinite(lifetime_seconds) or lifetime_seconds <= 0:
            raise ValueError("효과 수명은 양수인 초 단위 값이어야 한다.")
        self.capacity, self.lifetime_seconds = capacity, lifetime_seconds
        self.reset()

    def reset(self):
        self.tokens, self.time_seconds = float(self.capacity), None

    def take(self, requested, now_seconds):
        """이번에 만들 수를 돌려주고 그만큼 토큰을 쓴다."""
        if self.time_seconds is not None:
            elapsed = max(0.0, now_seconds - self.time_seconds)
            self.tokens = min(self.capacity, self.tokens + elapsed * self.capacity / self.lifetime_seconds)
        self.time_seconds = now_seconds
        allowed = min(requested, int(self.tokens + 1e-9))
        self.tokens -= allowed
        return allowed


def spread_indices(count, allowed):
    """0부터 count-1에서 allowed개를 고르게 고른다. 같은 입력은 같은 결과다."""
    if allowed >= count:
        return set(range(count))
    return {(2 * index + 1) * count // (2 * allowed) for index in range(allowed)}


def select_requests(budget, count, now_seconds, priority=()):
    """요청 count개 중 만들 번호. priority 번호는 예산이 없어도 만든다."""
    chosen = spread_indices(count, budget.take(count, now_seconds))
    missing = set(priority) - chosen
    if missing:
        # 우선 요청이 들어갈 자리를 고르게 뽑힌 일반 요청에서 비운다.
        for index in sorted(chosen - set(priority), reverse=True)[:len(missing)]:
            chosen.discard(index)
        chosen |= missing
    return chosen
