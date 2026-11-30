"""좌우로 열리는 자동문의 열림 정도와 문짝 영역. 렌더러·입력과 독립이며 시간 갱신은 실행하는 쪽이 한다."""

from math import hypot

from ferrial_drive.animation import ScalarAnimation, ease_out_quint

EPSILON = 1e-6


def gate_rect(gate):
    xs, ys = zip(*gate.polygon)
    return min(xs), min(ys), max(xs), max(ys)


def long_axis(rect, y_scale):
    """문이 갈라지는 축. 화면에서 더 긴 방향이며 0은 x, 1은 y다."""
    left, top, right, bottom = rect
    return 1 if (bottom - top) * y_scale >= right - left else 0


def leaf_travel(half, openness, stub_m):
    """문짝 하나가 이음새에서 벽 쪽으로 이동한 거리. 다 열려도 `stub_m`은 문 자리에 남는다."""
    return (half - min(stub_m, half)) * max(0.0, min(1.0, openness))


def leaf_rects(rect, axis, openness, stub_m=0.0):
    """중앙에서 갈라져 양 끝으로 물러난 두 문짝의 보이는 영역. 남기는 길이가 0이면 다 열렸을 때 없다."""
    low, high = rect[axis], rect[axis + 2]
    half = (high - low) / 2
    remaining = half - leaf_travel(half, openness, stub_m)
    if remaining <= EPSILON:
        return ()
    leaves = []
    for start, end in ((low, low + remaining), (high - remaining, high)):
        leaf = list(rect)
        leaf[axis], leaf[axis + 2] = start, end
        leaves.append(tuple(leaf))
    return tuple(leaves)


def overlaps_body(rect, position, radius):
    left, top, right, bottom = rect
    near = max(left, min(right, position[0])), max(top, min(bottom, position[1]))
    return hypot(position[0] - near[0], position[1] - near[1]) < radius


class GateMotion:
    """게이트별 열림 정도(0 닫힘, 1 열림)를 초 단위로 움직이고 충돌에 반영한다."""

    def __init__(self, collision, open_seconds):
        if open_seconds <= 0:
            raise ValueError("게이트 개폐 시간은 양수 초여야 한다.")
        self.collision, self.open_seconds = collision, open_seconds
        self.targets = {gate_id: collision.openness[gate_id] for gate_id in collision.gate_rects}
        self.animations = {}

    def is_opening(self, gate_id):
        """열렸거나 열리는 중이면 True."""
        return self.targets[gate_id] >= 1

    def command(self, gate_id, opened, *, position, radius, instant=False):
        """열기·닫기를 시작한다. 문 자리에 몸체가 있으면 닫지 않고 False를 반환한다."""
        if not opened and overlaps_body(self.collision.gate_rects[gate_id], position, radius):
            return False
        self._start(gate_id, 1.0 if opened else 0.0, instant)
        return True

    def _start(self, gate_id, target, instant=False):
        self.targets[gate_id] = target
        current = self.collision.openness[gate_id]
        if instant:
            self.animations.pop(gate_id, None)
            self.collision.set_openness(gate_id, target)
            return
        # 도중에 방향을 바꾸면 남은 거리에 비례한 시간으로 현재 위치에서 이어 간다.
        self.animations[gate_id] = ScalarAnimation(current, target, self.open_seconds * abs(target - current),
                                                   easing=ease_out_quint)

    def update(self, delta_seconds, *, position, radius):
        """움직인 게이트 id를 반환한다. 닫히는 문 사이에 몸체가 들어오면 다시 연다."""
        moved = []
        for gate_id in tuple(self.animations):
            if self.targets[gate_id] < 1 and overlaps_body(self.collision.gate_rects[gate_id], position, radius):
                self._start(gate_id, 1.0)
            animation = self.animations[gate_id]
            self.collision.set_openness(gate_id, animation.update(delta_seconds))
            moved.append(gate_id)
            if animation.finished:
                del self.animations[gate_id]
        return tuple(moved)
