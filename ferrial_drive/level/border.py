"""바닥 합집합의 바깥 경계와 그 안팎의 테두리 형상. 렌더러와 독립이다.

테두리 두께는 **화면 픽셀**로 정한다. 세로를 `y_scale`로 줄인 평면에서 계산한 뒤 월드 미터로 되돌려
가로 변과 세로 변이 게임 화면에서 같은 두께로 보인다.
"""

from math import ceil, floor, hypot

from .layout import contains, offset_polygon, signed_area

PROBE_METERS = 1e-3
EPSILON = 1e-7


def edges(polygon):
    return zip(polygon, polygon[1:] + polygon[:1])


def split_ratios(start, end, polygons):
    """다른 변과 만나는 위치를 선분의 0~1 비율로 모은다."""
    dx, dy = end[0] - start[0], end[1] - start[1]
    squared = dx * dx + dy * dy
    ratios = {0.0, 1.0}
    for polygon in polygons:
        for c, d in edges(polygon):
            ex, ey = d[0] - c[0], d[1] - c[1]
            cross = dx * ey - dy * ex
            if abs(cross) > EPSILON:
                ratio = ((c[0] - start[0]) * ey - (c[1] - start[1]) * ex) / cross
                other = ((c[0] - start[0]) * dy - (c[1] - start[1]) * dx) / cross
                if -EPSILON <= other <= 1 + EPSILON and 0 < ratio < 1:
                    ratios.add(ratio)
                continue
            # 평행한 변은 같은 직선에 놓인 끝점에서 나눈다.
            for point in (c, d):
                if abs(dx * (point[1] - start[1]) - dy * (point[0] - start[0])) <= EPSILON * max(1.0, squared):
                    ratio = ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / squared
                    if 0 < ratio < 1:
                        ratios.add(ratio)
    return sorted(ratios)


def boundary_segments(polygons):
    """볼록 다각형들을 합친 영역의 바깥 경계 선분. 구역이 만나는 출입구의 선은 제외한다.

    선분의 진행 방향은 `signed_area`가 양수인 순서다.
    """
    polygons = [tuple(polygon) if signed_area(tuple(polygon)) > 0 else tuple(polygon)[::-1] for polygon in polygons]
    segments = {}
    for polygon in polygons:
        for start, end in edges(polygon):
            dx, dy = end[0] - start[0], end[1] - start[1]
            length = hypot(dx, dy)
            normal = dy / length, -dx / length
            ratios = split_ratios(start, end, polygons)
            for low, high in zip(ratios, ratios[1:]):
                if (high - low) * length <= PROBE_METERS:
                    continue
                a = start[0] + dx * low, start[1] + dy * low
                b = start[0] + dx * high, start[1] + dy * high
                probe = tuple((a[axis] + b[axis]) / 2 + normal[axis] * PROBE_METERS for axis in range(2))
                if any(contains(other, probe) for other in polygons):
                    continue
                key = tuple(sorted(tuple(round(value, 4) for value in point) for point in (a, b)))
                segments[key] = (a, b)
    return tuple(segments.values())


def boundary_loops(polygons):
    """바깥 경계를 닫힌 꼭짓점 목록으로 잇고 같은 직선에 놓인 점을 지운다."""
    def key(point):
        return round(point[0], 3), round(point[1], 3)

    remaining = {key(a): (a, b) for a, b in boundary_segments(polygons)}
    loops = []
    while remaining:
        first = next(iter(remaining))
        points, current = [], first
        while current in remaining:
            start, end = remaining.pop(current)
            points.append(start)
            current = key(end)
        if current != first:
            raise ValueError("바닥 경계가 닫히지 않는다.")
        corners = []
        for index, point in enumerate(points):
            previous, following = points[index - 1], points[(index + 1) % len(points)]
            cross = ((point[0] - previous[0]) * (following[1] - point[1])
                     - (point[1] - previous[1]) * (following[0] - point[0]))
            if abs(cross) > 1e-4:
                corners.append(point)
        loops.append(tuple(corners))
    return tuple(loops)


def screen_offset(loop, pixels, pixels_per_meter, y_scale):
    """경계를 화면에서 `pixels`만큼 바깥(음수는 안쪽)으로 옮긴 월드 꼭짓점."""
    flat = tuple((x, y * y_scale) for x, y in loop)
    return tuple((x, y / y_scale) for x, y in offset_polygon(flat, pixels / pixels_per_meter))


def clip_linear(polygon, value, limit, keep_above):
    result = []
    for index, current in enumerate(polygon):
        previous = polygon[index - 1]
        a, b = value(previous), value(current)
        current_in = b >= limit if keep_above else b <= limit
        previous_in = a >= limit if keep_above else a <= limit
        if current_in != previous_in:
            ratio = (limit - a) / (b - a)
            result.append(tuple(p + (c - p) * ratio for p, c in zip(previous, current)))
        if current_in:
            result.append(current)
    return result


def band_tiles(quad, width_pixels, length_pixels, pixels_per_meter, y_scale):
    """화면 평면의 띠 하나를 변 방향 타일로 자른다. 앞의 두 점이 바깥 변이다.

    타일 경계는 화면 원점에서 잰 길이의 배수라, 같은 직선의 띠끼리는 칸 위치가 이어진다.
    """
    width, length = width_pixels / pixels_per_meter, length_pixels / pixels_per_meter
    dx, dy = quad[1][0] - quad[0][0], quad[1][1] - quad[0][1]
    size = hypot(dx, dy)
    ux, uy = dx / size, dy / size
    origin = quad[0]

    def along(point):
        return point[0] * ux + point[1] * uy

    def depth(point):
        return (point[0] - origin[0]) * -uy + (point[1] - origin[1]) * ux

    distances = [along(point) for point in quad]
    pieces = []
    for column in range(floor(min(distances) / length), ceil(max(distances) / length)):
        clipped = clip_linear(quad, along, column * length, True)
        clipped = clip_linear(clipped, along, (column + 1) * length, False) if clipped else []
        if len(clipped) < 3 or abs(signed_area(clipped)) < 1e-6:
            continue
        uv = tuple((min(1.0, max(0.0, along(point) / length - column)),
                    min(1.0, max(0.0, depth(point) / width))) for point in clipped)
        pieces.append((tuple((x, y / y_scale) for x, y in clipped), uv))
    return pieces


def border_tiles(loop, width_pixels, length_pixels, pixels_per_meter, y_scale):
    """경계 안쪽 띠를 변 방향으로 같은 화면 길이의 타일 조각으로 자른다.

    반환은 (월드 꼭짓점, UV) 목록이다. U는 변 방향, V는 바깥(0)에서 안쪽(1)이다.
    """
    inner = screen_offset(loop, -width_pixels, pixels_per_meter, y_scale)
    pieces = []
    for index, (a, b) in enumerate(edges(loop)):
        quad = [(x, y * y_scale) for x, y in (a, b, inner[(index + 1) % len(loop)], inner[index])]
        pieces += band_tiles(quad, width_pixels, length_pixels, pixels_per_meter, y_scale)
    return pieces


def threshold_tiles(start, end, width_pixels, length_pixels, pixels_per_meter, y_scale):
    """출입구에서 방의 테두리를 잇는 문턱. 양 끝의 모서리 타일은 남기고 그 사이만 채운다.

    `start`→`end`는 방 다각형의 변 방향(`signed_area`가 양수인 순서)이며 띠는 방 안쪽에 놓인다.
    """
    a, b = (start[0], start[1] * y_scale), (end[0], end[1] * y_scale)
    length = hypot(b[0] - a[0], b[1] - a[1])
    width = width_pixels / pixels_per_meter
    if length <= width * 2:
        raise ValueError("문턱을 넣기에 출입구가 좁다.")
    ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    first = a[0] + ux * width, a[1] + uy * width
    last = b[0] - ux * width, b[1] - uy * width
    inward = -uy * width, ux * width
    quad = [first, last, (last[0] + inward[0], last[1] + inward[1]), (first[0] + inward[0], first[1] + inward[1])]
    return band_tiles(quad, width_pixels, length_pixels, pixels_per_meter, y_scale)


def fitted_tiles(polygon, segment_pixels, pixels_per_meter, y_scale):
    """축에 맞춘 직사각형을 긴 방향의 같은 길이 칸으로 나눈다. 양 끝 칸이 잘리지 않는다.

    반환은 (월드 꼭짓점, UV) 목록이다. U는 화면에서 긴 방향, V는 짧은 방향이다.
    """
    xs, ys = zip(*polygon)
    left, top, right, bottom = min(xs), min(ys), max(xs), max(ys)
    across_screen = (right - left) * pixels_per_meter
    down_screen = (bottom - top) * pixels_per_meter * y_scale
    vertical = down_screen >= across_screen
    count = max(1, round(max(across_screen, down_screen) / segment_pixels))
    step = ((bottom - top) if vertical else (right - left)) / count
    pieces = []
    for index in range(count):
        if vertical:
            a, b = top + step * index, top + step * (index + 1)
            points = (left, a), (left, b), (right, b), (right, a)
        else:
            a, b = left + step * index, left + step * (index + 1)
            points = (a, top), (b, top), (b, bottom), (a, bottom)
        pieces.append((points, ((0, 0), (1, 0), (1, 1), (0, 1))))
    return pieces
