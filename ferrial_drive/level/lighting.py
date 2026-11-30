"""바닥 라이트맵의 크기·표본 위치와 움직이는 문의 바닥 그림자 형상. 렌더러와 독립이다.

고정 벽의 그림자와 음영은 굽기 도구가 라이트맵 한 장에 담고, 문 그림자만 실행 중에 만든다.
"""

from math import ceil

from .gates import gate_rect, leaf_rects, long_axis
from .layout import offset_polygon, signed_area

EPSILON = 1e-6
# 겹치는 층의 번짐 위치(번짐 폭의 배수). 모두 겹친 안쪽이 설정한 어둠이 된다.
FEATHER_STEPS = (1.0, 0.0, -1.0)


def lightmap_size(layout):
    """((열, 행), 덮는 월드 크기 m). 텍셀 한 칸은 확대 1.0의 화면에서 가로·세로가 같다."""
    border, texel = layout.border, layout.lighting["texel_pixels"]
    meters = texel / border["pixels_per_meter"], texel / (border["pixels_per_meter"] * border["y_scale"])
    count = tuple(ceil(layout.size_m[axis] / meters[axis]) for axis in range(2))
    return count, tuple(count[axis] * meters[axis] for axis in range(2))


def lightmap_pieces(layout):
    """구역 다각형과 라이트맵 UV. 바닥 밖의 띠와 배경은 어둡게 하지 않는다."""
    _, (width, height) = lightmap_size(layout)
    return [(zone.polygon, tuple((x / width, y / height) for x, y in zone.polygon)) for zone in layout.zones]


def convex_hull(points):
    points = sorted(set(points))

    def half(ordered):
        chain = []
        for point in ordered:
            while len(chain) > 1 and ((chain[-1][0] - chain[-2][0]) * (point[1] - chain[-2][1])
                                      - (chain[-1][1] - chain[-2][1]) * (point[0] - chain[-2][0])) <= EPSILON:
                chain.pop()
            chain.append(point)
        return chain[:-1]

    return tuple(half(points) + half(reversed(points)))


def clip_convex(polygon, window):
    """`polygon` 중 볼록 다각형 `window` 안쪽. 겹치지 않으면 빈 목록이다."""
    side = 1 if signed_area(window) > 0 else -1
    result = list(polygon)
    for a, b in zip(window, window[1:] + window[:1]):
        def inside(point):
            return side * ((b[0] - a[0]) * (point[1] - a[1]) - (b[1] - a[1]) * (point[0] - a[0]))

        clipped = []
        for index, current in enumerate(result):
            previous = result[index - 1]
            now, before = inside(current), inside(previous)
            if (now >= 0) != (before >= 0):
                ratio = before / (before - now)
                clipped.append(tuple(p + (c - p) * ratio for p, c in zip(previous, current)))
            if now >= 0:
                clipped.append(current)
        result = clipped
        if len(result) < 3:
            return []
    return result


def subtract_convex(polygon, hole):
    """`polygon`에서 볼록 다각형 `hole`을 뺀 나머지를 서로 겹치지 않는 볼록 조각으로 반환한다."""
    if not clip_convex(polygon, hole):
        return [list(polygon)]
    side = 1 if signed_area(hole) > 0 else -1
    rest, pieces = list(polygon), []
    for a, b in zip(hole, hole[1:] + hole[:1]):
        # 변의 바깥쪽을 한 조각으로 떼고, 안쪽만 다음 변으로 넘긴다.
        reach = 1 + max(abs(value) for point in (*rest, *hole) for value in point)
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = (dx * dx + dy * dy) ** 0.5
        ux, uy = dx / length, dy / length
        far = reach * 4
        start, end = (a[0] - ux * far, a[1] - uy * far), (a[0] + ux * far, a[1] + uy * far)
        normal = -uy * side * far, ux * side * far
        inner = (start, end, (end[0] + normal[0], end[1] + normal[1]), (start[0] + normal[0], start[1] + normal[1]))
        outer = (start, end, (end[0] - normal[0], end[1] - normal[1]), (start[0] - normal[0], start[1] - normal[1]))
        outside = clip_convex(rest, outer)
        if outside and abs(signed_area(outside)) > EPSILON:
            pieces.append(outside)
        rest = clip_convex(rest, inner)
        if not rest:
            break
    return pieces


def leaf_shadow(rect, cast_m):
    """문짝의 지면 사각형을 그림자 방향으로 쓸어낸 볼록 다각형."""
    left, top, right, bottom = rect
    corners = ((left, top), (right, top), (right, bottom), (left, bottom))
    return convex_hull([*corners, *((x + cast_m[0], y + cast_m[1]) for x, y in corners)])


def gate_shadow_layers(layout, openness):
    """겹쳐 그릴 (바닥 다각형 목록, 알파 0~255)의 층. 바깥층부터이며 구역 밖은 잘라 낸다."""
    settings, border = layout.lighting, layout.border
    # 번짐은 화면 픽셀 거리라 화면 비율의 좌표에서 늘리고 월드로 되돌린다.
    scale = border["pixels_per_meter"], border["pixels_per_meter"] * border["y_scale"]
    alpha = round(255 * (1 - (1 - settings["gate_shadow_strength"]) ** (1 / len(FEATHER_STEPS))))
    shadows = []
    for gate in layout.gates:
        rect = gate_rect(gate)
        axis = long_axis(rect, border["y_scale"])
        value = openness[gate.gate_id]
        # 닫힌 두 문짝은 한 덩어리로 계산해야 번짐 가장자리의 이음새에 턱이 생기지 않는다.
        stub_m = layout.walls["gate_open_stub_m"]
        for leaf in ((rect,) if value <= EPSILON else leaf_rects(rect, axis, value, stub_m)):
            if min(leaf[2] - leaf[0], leaf[3] - leaf[1]) > EPSILON:
                shadows.append(leaf_shadow(leaf, settings["gate_cast_m"]))
    layers = []
    for step in FEATHER_STEPS:
        pieces, covered = [], []
        for shadow in shadows:
            screen = tuple((x * scale[0], y * scale[1]) for x, y in shadow)
            grown = offset_polygon(screen, step * settings["gate_feather_pixels"])
            world = tuple((x / scale[0], y / scale[1]) for x, y in grown)
            # 문짝 그림자가 겹치는 자리를 두 번 합성하면 줄무늬가 생기므로 앞서 덮은 영역을 뺀다.
            remaining = [list(world)]
            for hole in covered:
                remaining = [part for piece in remaining for part in subtract_convex(piece, hole)]
            covered.append(world)
            for piece in remaining:
                for zone in layout.zones:
                    clipped = clip_convex(piece, zone.polygon)
                    if clipped and abs(signed_area(clipped)) > EPSILON:
                        pieces.append(tuple(clipped))
        layers.append((pieces, alpha))
    return layers
