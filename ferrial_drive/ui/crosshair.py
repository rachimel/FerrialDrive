"""무기 상태에 맞춘 크로스헤어 도형. 전투 상태와 렌더러를 갖지 않는다."""

from dataclasses import dataclass
from functools import lru_cache
from math import ceil, cos, degrees, radians, sin, tan


@dataclass(frozen=True)
class CrosshairState:
    """kind는 melee·smg·shotgun이다. 거리는 총구에서 조준점까지의 화면 픽셀이다."""
    kind: str = "melee"
    spread_degrees: float = 0.0
    distance_pixels: float = 0.0
    ammo_ratio: float = 1.0


DOT_RADIUS = 2.0
STROKE = 2.0
OUTLINE, OUTLINE_OPACITY = 1.25, 0.72
FEATHER = 1.0                                    # 가장자리 계단을 줄이는 알파 감쇠 폭
MELEE_RADIUS, MELEE_HALF_DEGREES = 13.0, 42.0
GAP_MIN, GAP_MAX = 11.0, 90.0                    # 좌우 원호의 중앙 거리
SMG_HALF_DEGREES = 28.0
SHOTGUN_HALF_DEGREES, SHOTGUN_ARC_LENGTH = 32.0, 900.0
TICK_INNER, TICK_OUTER = 3.0, 9.0
GAUGE_RADIUS, GAUGE_WIDTH, GAUGE_TROUGH_OPACITY = 27.0, 3.0, 0.55
GAUGE_START_DEGREES, GAUGE_END_DEGREES = 55.0, 125.0   # 화면 아래가 90도다.
LOW_AMMO_RATIO = 0.25


def spread_gap(state):
    gap = state.distance_pixels * tan(radians(state.spread_degrees))
    return max(GAP_MIN, min(GAP_MAX, gap))


@lru_cache(maxsize=256)
def _arc(radius, start, end, width):
    """원점 중심 원호의 삼각형 꼭짓점 (x, y, 불투명도 배율)."""
    half = width / 2
    bands = ((radius - half - FEATHER / 2, 0), (radius - half + FEATHER / 2, 1),
             (radius + half - FEATHER / 2, 1), (radius + half + FEATHER / 2, 0))
    steps = max(4, ceil(radians(end - start) * radius / 3))
    angles = [radians(start + (end - start) * index / steps) for index in range(steps + 1)]
    columns = [tuple((cos(angle) * r, sin(angle) * r, alpha) for r, alpha in bands) for angle in angles]
    return _stitch(columns)


def _line(first, second, width):
    (x1, y1), (x2, y2) = first, second
    length = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** .5
    nx, ny = -(y2 - y1) / length, (x2 - x1) / length
    half = width / 2
    offsets = ((-half - FEATHER / 2, 0), (-half + FEATHER / 2, 1), (half - FEATHER / 2, 1), (half + FEATHER / 2, 0))
    return _stitch([tuple((x + nx * d, y + ny * d, alpha) for d, alpha in offsets) for x, y in (first, second)])


def _stitch(columns):
    vertices = []
    for left, right in zip(columns, columns[1:]):
        for index in range(len(left) - 1):
            a, b, c, d = left[index], left[index + 1], right[index + 1], right[index]
            vertices.extend((a, b, c, a, c, d))
    return tuple(vertices)


@lru_cache(maxsize=8)
def _dot(radius):
    return _arc(radius / 2, 0, 360, radius)


class _Layers:
    """외곽선을 모두 깐 뒤 본선을 올려, 겹친 곳의 외곽선이 본선을 덮지 않게 한다."""

    def __init__(self, x, y, color, outline_color, opacity):
        self.x, self.y = x, y
        self.color, self.outline_color, self.opacity = color, outline_color, opacity
        self.back, self.front = [], []

    def _add(self, target, shape, color, opacity):
        target.extend((self.x + x, self.y + y, color, opacity * alpha) for x, y, alpha in shape)

    def outline(self, shape):
        self._add(self.back, shape, self.outline_color, self.opacity * OUTLINE_OPACITY)

    def fill(self, shape, color=None, opacity=1):
        self._add(self.front, shape, color or self.color, self.opacity * opacity)

    def arc(self, radius, start, end, width=STROKE):
        pad = degrees(OUTLINE / radius)
        self.outline(_arc(radius, start - pad, end + pad, width + 2 * OUTLINE))
        self.fill(_arc(radius, start, end, width))

    def line(self, first, second, width=STROKE):
        (x1, y1), (x2, y2) = first, second
        length = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** .5
        ux, uy = (x2 - x1) / length * OUTLINE, (y2 - y1) / length * OUTLINE
        self.outline(_line((x1 - ux, y1 - uy), (x2 + ux, y2 + uy), width + 2 * OUTLINE))
        self.fill(_line(first, second, width))


def crosshair_vertices(x, y, state, *, color, outline_color, low_color, opacity=1):
    """(x, y, 색, 불투명도) 삼각형 꼭짓점 목록. 셋씩 한 삼각형이며 입력 순서가 겹침 순서다."""
    layers = _Layers(x, y, color, outline_color, opacity)
    layers.outline(_dot(DOT_RADIUS + OUTLINE))
    layers.fill(_dot(DOT_RADIUS))
    if state.kind == "melee":
        for middle in (0, 180):
            layers.arc(MELEE_RADIUS, middle - MELEE_HALF_DEGREES, middle + MELEE_HALF_DEGREES)
        return layers.back + layers.front
    gap = spread_gap(state)
    half = (SMG_HALF_DEGREES if state.kind == "smg"
            else min(SHOTGUN_HALF_DEGREES, SHOTGUN_ARC_LENGTH / gap))
    for middle in (0, 180):
        layers.arc(gap, middle - half, middle + half)
    if state.kind == "smg":
        # 좌우 눈금은 기관단총만 갖는다.
        for sign in (-1, 1):
            layers.line((sign * (gap + TICK_INNER), 0), (sign * (gap + TICK_OUTER), 0))
    pad = degrees(OUTLINE / GAUGE_RADIUS)
    layers.outline(_arc(GAUGE_RADIUS, GAUGE_START_DEGREES - pad, GAUGE_END_DEGREES + pad,
                        GAUGE_WIDTH + 2 * OUTLINE))
    layers.fill(_arc(GAUGE_RADIUS, GAUGE_START_DEGREES, GAUGE_END_DEGREES, GAUGE_WIDTH),
                outline_color, GAUGE_TROUGH_OPACITY)
    ratio = max(0.0, min(1.0, state.ammo_ratio))
    if ratio > 0:
        # 원호 길이 캐시를 위해 반 퍼센트 단위로 맞춘다.
        ratio = max(1, round(ratio * 200)) / 200
        start = GAUGE_END_DEGREES - (GAUGE_END_DEGREES - GAUGE_START_DEGREES) * ratio
        layers.fill(_arc(GAUGE_RADIUS, start, GAUGE_END_DEGREES, GAUGE_WIDTH),
                    low_color if ratio <= LOW_AMMO_RATIO else None)
    return layers.back + layers.front
