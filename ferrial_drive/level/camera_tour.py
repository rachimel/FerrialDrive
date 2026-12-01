"""훈련 목표 위치를 차례로 비추고 돌아오는 카메라 경로. 카메라·창과 독립이며 실행부가 위치를 카메라에 넣는다."""

from math import isfinite

from ferrial_drive.animation import smooth_step

# 지점 사이 이동, 지점마다 머무는 시간, 마지막 지점에서 출발점으로 돌아오는 시간(초)
TOUR_PAN_SECONDS = 0.75
TOUR_DWELL_SECONDS = 0.5
TOUR_RETURN_SECONDS = 0.7


def tour_seconds(point_count):
    """지점 `point_count`개를 비추고 돌아오는 데 걸리는 시간(초)."""
    if type(point_count) is not int or point_count < 0:
        raise ValueError("비출 지점 수는 0 이상의 정수다.")
    if point_count == 0:
        return 0.0
    return point_count * (TOUR_PAN_SECONDS + TOUR_DWELL_SECONDS) + TOUR_RETURN_SECONDS


class CameraTour:
    """출발점 → 각 지점(머묾) → 출발점 순서로 움직이는 카메라 중심. 좌표 단위는 호출자가 정한다."""

    def __init__(self, start, points):
        self.start = tuple(start)
        self.points = tuple(tuple(point) for point in points)
        if not self.points or not all(isfinite(value) for point in (self.start, *self.points) for value in point):
            raise ValueError("카메라 경로에는 유한한 출발점과 지점이 하나 이상 필요하다.")
        self.duration_seconds = tour_seconds(len(self.points))
        self.elapsed_seconds = 0.0

    @property
    def finished(self):
        return self.elapsed_seconds >= self.duration_seconds

    def update(self, seconds):
        if not isfinite(seconds) or seconds < 0:
            raise ValueError("경과 시간은 0 이상의 유한한 초다.")
        self.elapsed_seconds = min(self.duration_seconds, self.elapsed_seconds + seconds)
        return self.position

    @property
    def position(self):
        elapsed, previous = self.elapsed_seconds, self.start
        for point in self.points:
            if elapsed < TOUR_PAN_SECONDS:
                return _between(previous, point, elapsed / TOUR_PAN_SECONDS)
            elapsed -= TOUR_PAN_SECONDS
            if elapsed < TOUR_DWELL_SECONDS:
                return point
            elapsed -= TOUR_DWELL_SECONDS
            previous = point
        return _between(previous, self.start, min(1.0, elapsed / TOUR_RETURN_SECONDS))


def _between(start, end, ratio):
    weight = smooth_step(ratio)
    return tuple(a + (b - a) * weight for a, b in zip(start, end))
