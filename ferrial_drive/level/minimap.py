"""맵 배치를 HUD 미니맵의 입력(패널 안 0~1 좌표)으로 바꾼다. 렌더러와 독립이다."""

from .border import boundary_segments


class MinimapFit:
    """맵 전체를 가로세로 비율을 유지해 미니맵 패널 가운데에 맞춘다."""

    def __init__(self, size_m, panel_size_pixels, *, padding_pixels=18):
        width, height = panel_size_pixels
        usable = width - padding_pixels * 2, height - padding_pixels * 2
        if min(size_m) <= 0 or min(usable) <= 0:
            raise ValueError("미니맵의 맵·패널 크기가 유효하지 않다.")
        self.pixels_per_meter = min(usable[0] / size_m[0], usable[1] / size_m[1])
        self.panel_size = width, height
        self.offset = tuple((self.panel_size[axis] - size_m[axis] * self.pixels_per_meter) / 2 for axis in range(2))

    def point(self, point_m):
        """HUD의 `player_position`과 `map_walls`가 쓰는 패널 안 0~1 좌표."""
        return tuple((self.offset[axis] + point_m[axis] * self.pixels_per_meter) / self.panel_size[axis]
                     for axis in range(2))

    def wall_lines(self, segments):
        """`v2.map_walls` 형식의 [x1, y1, x2, y2] 목록."""
        return [[*self.point(start), *self.point(end)] for start, end in segments]


def map_walls(layout, fit, *, open_gates=()):
    segments = boundary_segments([zone.polygon for zone in layout.zones])
    return fit.wall_lines(segments + tuple(gate.line for gate in layout.gates if gate.gate_id not in open_gates))
