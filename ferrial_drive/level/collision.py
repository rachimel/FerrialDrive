"""바닥 외곽 벽과 닫힌 게이트에 대한 원형 이동 충돌. 월드 미터 좌표이며 렌더러와 독립이다."""

from math import ceil, hypot

from .border import boundary_loops
from .gates import gate_rect, leaf_rects, long_axis, overlaps_body

# 한 번에 반지름의 절반까지만 옮긴다. 중심이 벽을 넘기 전에 밀어낼 수 있다.
STEP_RADIUS_RATIO = 0.5
RESOLVE_ITERATIONS = 4
EPSILON = 1e-9


def closest_on_segment(point, start, end):
    dx, dy = end[0] - start[0], end[1] - start[1]
    squared = dx * dx + dy * dy
    ratio = max(0.0, min(1.0, ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / squared))
    return start[0] + dx * ratio, start[1] + dy * ratio


def closest_on_rect(point, rect):
    left, top, right, bottom = rect
    return max(left, min(right, point[0])), max(top, min(bottom, point[1]))


class MapCollision:
    def __init__(self, layout, *, open_gates=()):
        loops = boundary_loops([zone.polygon for zone in layout.zones])
        self.walls = tuple((a, b) for loop in loops for a, b in zip(loop, loop[1:] + loop[:1]))
        self.gate_rects = {gate.gate_id: gate_rect(gate) for gate in layout.gates}
        self.gate_axes = {gate_id: long_axis(rect, layout.border["y_scale"])
                          for gate_id, rect in self.gate_rects.items()}
        self.stub_m = layout.walls["gate_open_stub_m"]
        self.openness = {}
        self.leaves = {}
        for gate_id in self.gate_rects:
            self.set_openness(gate_id, 0.0)
        for gate_id in open_gates:
            self.set_gate(gate_id, True)

    @property
    def open_gates(self):
        """완전히 열린 게이트."""
        return {gate_id for gate_id in self.openness if self.is_open(gate_id)}

    def is_open(self, gate_id):
        return self.openness[gate_id] >= 1

    def set_openness(self, gate_id, openness):
        """0 닫힘, 1 열림. 충돌은 남은 문짝 영역을 따른다."""
        self.leaves[gate_id] = leaf_rects(self.gate_rects[gate_id], self.gate_axes[gate_id], openness, self.stub_m)
        self.openness[gate_id] = openness

    def set_gate(self, gate_id, opened, *, position=None, radius=0):
        """게이트를 즉시 열고 닫는다. 닫는 자리에 몸체가 걸치면 닫지 않고 False를 반환한다."""
        if gate_id not in self.gate_rects:
            raise KeyError(gate_id)
        if not opened and position is not None and overlaps_body(self.gate_rects[gate_id], position, radius):
            return False
        self.set_openness(gate_id, 1.0 if opened else 0.0)
        return True

    def move(self, position, target, radius):
        """`position`에서 `target`으로 옮긴다. 벽을 따라 미끄러진 실제 위치를 반환한다."""
        if radius <= 0:
            raise ValueError("충돌 반지름은 양수여야 한다.")
        dx, dy = target[0] - position[0], target[1] - position[1]
        count = max(1, ceil(hypot(dx, dy) / (radius * STEP_RADIUS_RATIO)))
        current = position[0], position[1]
        for _ in range(count):
            current = self._resolve((current[0] + dx / count, current[1] + dy / count), current, radius)
        return current

    def _obstacle_points(self, point, radius):
        x, y = point
        for start, end in self.walls:
            if (min(start[0], end[0]) - radius <= x <= max(start[0], end[0]) + radius
                    and min(start[1], end[1]) - radius <= y <= max(start[1], end[1]) + radius):
                yield closest_on_segment(point, start, end)
        for gate_id, leaves in self.leaves.items():
            axis = self.gate_axes[gate_id]
            if len(leaves) == 2 and leaves[1][axis] - leaves[0][axis + 2] < radius * 2:
                # 몸체보다 좁은 틈은 닫힌 문으로 본다. 두 모서리를 차례로 풀면 옆으로 밀려난다.
                leaves = (self.gate_rects[gate_id],)
            for rect in leaves:
                yield closest_on_rect(point, rect)

    def _resolve(self, point, previous, radius):
        for _ in range(RESOLVE_ITERATIONS):
            pushed = False
            for near in self._obstacle_points(point, radius):
                away = point[0] - near[0], point[1] - near[1]
                distance = hypot(*away)
                if distance >= radius - EPSILON:
                    continue
                if distance <= EPSILON:
                    return previous
                point = near[0] + away[0] / distance * radius, near[1] + away[1] / distance * radius
                pushed = True
            if not pushed:
                return point
        # 좁은 모서리에서 수렴하지 않으면 이전의 안전한 위치에 남는다.
        return previous
