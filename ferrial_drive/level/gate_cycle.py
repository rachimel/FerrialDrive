"""여러 게이트를 시간차를 두고 주기적으로 여닫는 규칙. 실제 문 움직임·충돌은 호출자의 GateMotion이 맡는다."""

from math import isfinite


class GateCycle:
    """게이트마다 `offset_seconds`가 지난 뒤부터 `period_seconds` 주기로 앞 `open_seconds` 동안 연다."""

    def __init__(self, gates, *, period_seconds, open_seconds, offsets_seconds):
        self.gates = tuple(gates)
        self.offsets = tuple(offsets_seconds)
        values = (period_seconds, open_seconds, *self.offsets)
        if (not self.gates or len(self.offsets) != len(self.gates) or len(set(self.gates)) != len(self.gates)
                or not all(isfinite(value) for value in values)
                or not 0 < open_seconds < period_seconds or min(self.offsets) < 0):
            raise ValueError("문 주기는 게이트마다 0 이상의 시차와, 주기보다 짧은 양의 열림 시간이 필요하다.")
        self.period_seconds, self.open_seconds = period_seconds, open_seconds
        self.elapsed_seconds = 0.0
        self.opened = {}  # 마지막으로 알린 게이트별 열림 여부

    def is_open(self, gate_id, elapsed_seconds=None):
        elapsed = self.elapsed_seconds if elapsed_seconds is None else elapsed_seconds
        local = elapsed - self.offsets[self.gates.index(gate_id)]
        return local >= 0 and local % self.period_seconds < self.open_seconds

    def update(self, seconds):
        """시간을 흘리고 열림이 바뀐 (게이트 id, 열기)를 반환한다. 첫 호출은 모든 게이트의 상태를 알린다."""
        if not isfinite(seconds) or seconds < 0:
            raise ValueError("경과 시간은 0 이상의 유한한 초다.")
        self.elapsed_seconds += seconds
        changes = []
        for gate_id in self.gates:
            opened = self.is_open(gate_id)
            if self.opened.get(gate_id) != opened:
                self.opened[gate_id] = opened
                changes.append((gate_id, opened))
        return changes
