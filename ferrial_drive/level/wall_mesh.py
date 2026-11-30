"""바닥 외곽에 세우는 벽과 닫힌 게이트의 사각형 목록. 렌더러와 독립이다.

꼭짓점은 (지면 x, 지면 y, 높이) 월드 미터다. 카메라는 화면 아래(+y)에서 보는 직교 시점이라
남쪽을 향한 면과 윗면만 보인다. `depth`가 작은 것부터 그리면 뒤에서 앞으로 겹친다.
"""

from dataclasses import dataclass, replace
from math import ceil

from .border import boundary_loops, screen_offset
from .gates import gate_rect, leaf_rects, leaf_travel, long_axis

SIDE_PIECE_METERS = 4.0
EPSILON = 1e-6
# 가림 판정의 몸체 상자를 반지름보다 이만큼 줄인다. 충돌로 벽·문에 딱 붙으면 변이 맞닿아
# 부동소수점 오차에 따라 겹침 판정이 프레임마다 바뀐다.
COVER_MARGIN_M = 0.3
# 벽 아틀라스의 영역별 (위, 아래) 픽셀 행. 굽기 도구와 그리기가 함께 쓴다.
ATLAS_SIZE = (256, 1120)
ATLAS_ROWS = {"face": (0, 192), "cap": (192, 208), "edge": (208, 224), "gate_top": (224, 288), "gate_face": (288, 480),
              "pillar": (480, 672), "door_lead": (672, 864),
              "door_top_lead": (864, 928), "gate_end": (928, 1120)}


@dataclass(frozen=True)
class WallQuad:
    depth: float
    points: tuple
    region: str
    uv: tuple
    shade: float = 1.0
    # 앞뒤 판정 기준. 벽과 가로 문은 지면의 벽선, 세로 문은 문짝의 북쪽 끝 y를 쓴다.
    line: tuple | None = None
    north: float | None = None


def lift(point, height):
    return point[0], point[1], height


def lerp(a, b, ratio):
    return a[0] + (b[0] - a[0]) * ratio, a[1] + (b[1] - a[1]) * ratio


def edge_height(a, b, height, side_height, front_height):
    """`signed_area`가 양수인 경계에서 x가 늘면 뒤쪽, 같으면 옆, 줄면 카메라 앞쪽 벽이다."""
    run = b[0] - a[0]
    if run > EPSILON:
        return height
    return front_height if run < -EPSILON else side_height


def bay_pieces(a, b, height, bay_pixels, pillar_pixels, pixels_per_meter, depth_a, depth_b, shade):
    """벽 한 면을 같은 폭의 칸으로 나누고 칸 경계와 양 끝에 일정한 폭의 기둥을 세운다."""
    run = abs(b[0] - a[0]) * pixels_per_meter
    count = max(1, round(run / bay_pixels))

    def quad(first, last, region, order):
        p, q = lerp(a, b, first), lerp(a, b, last)
        # 기둥은 같은 위치의 벽면보다 나중에 그린다.
        depth = depth_a + (depth_b - depth_a) * (first + last) / 2 + order
        return WallQuad(depth, (lift(p, height), lift(q, height), lift(q, 0), lift(p, 0)), region,
                        ((0, 0), (1, 0), (1, 1), (0, 1)), shade)

    quads = [quad(index / count, (index + 1) / count, "face", 0.0) for index in range(count)]
    if run < pillar_pixels * 2:
        return quads
    width = pillar_pixels / run
    # 경사 벽에서도 기둥이 모든 벽면 칸 위에 오도록 벽의 앞쪽 끝 깊이보다 뒤에 정렬한다.
    order = abs(depth_b - depth_a) + 1e-3
    for index in range(count + 1):
        first = min(1 - width, max(0.0, index / count - width / 2))
        quads.append(quad(first, first + width, "pillar", order))
    return quads


def top_pieces(a, b, outer_a, outer_b, height, region):
    """벽 두께의 윗면을 앞뒤 정렬이 가능하도록 y 방향으로 나눈다."""
    count = max(1, ceil(abs(b[1] - a[1]) / SIDE_PIECE_METERS))
    quads = []
    for index in range(count):
        first, last = index / count, (index + 1) / count
        points = (lerp(a, b, first), lerp(a, b, last), lerp(outer_a, outer_b, last), lerp(outer_a, outer_b, first))
        quads.append(WallQuad(max(points[0][1], points[1][1]), tuple(lift(point, height) for point in points),
                              region, ((0.5, 0.5),) * 4))
    return quads


def wall_quads(layout):
    settings, border = layout.walls, layout.border
    pixels_per_meter, y_scale = border["pixels_per_meter"], border["y_scale"]
    height, side, front = settings["height_m"], settings["side_height_m"], settings["front_height_m"]
    quads = []
    for loop in boundary_loops([zone.polygon for zone in layout.zones]):
        outer = screen_offset(loop, settings["thickness_pixels"], pixels_per_meter, y_scale)
        lip = screen_offset(loop, settings["thickness_pixels"] - settings["edge_pixels"], pixels_per_meter, y_scale)
        count = len(loop)
        heights = [edge_height(loop[i], loop[(i + 1) % count], height, side, front) for i in range(count)]
        for index in range(count):
            following = (index + 1) % count
            a, b, tall = loop[index], loop[following], heights[index]
            if tall <= 0:
                continue
            first = len(quads)
            if b[0] - a[0] > EPSILON:
                # 방 안쪽으로 향한 뒤쪽 벽의 면. 비스듬한 벽은 조금 어둡게 한다.
                shade = 1.0 if abs(b[1] - a[1]) <= EPSILON else 0.82
                quads += bay_pieces(a, b, tall, settings["bay_pixels"], settings["pillar_pixels"], pixels_per_meter,
                                    a[1], b[1], shade)
            quads += top_pieces(a, b, lip[index], lip[following], tall, "cap")
            quads += top_pieces(lip[index], lip[following], outer[index], outer[following], tall, "edge")
            # 더 낮은 벽과 만나는 끝은 잘린 단면을 막아 평평한 띠와 잇는다.
            for corner, neighbor in ((index, (index - 1) % count), (following, following)):
                if heights[neighbor] < tall:
                    point, far = loop[corner], outer[corner]
                    quads.append(WallQuad(max(point[1], far[1]),
                                          (lift(point, tall), lift(far, tall), lift(far, heights[neighbor]),
                                           lift(point, heights[neighbor])), "cap", ((0.5, 0.5),) * 4, 0.8))
            quads[first:] = [replace(quad, line=(a, b)) for quad in quads[first:]]
    return quads


def gate_quads(gate, layout, openness=0.0):
    """열림 정도에 따른 두 문짝의 윗면과 남쪽 면.

    문짝의 칸은 닫힌 위치에서 나눈 뒤 문짝과 함께 밀고, 벽 속으로 들어간 부분을 잘라 UV도 함께 자른다.
    """
    settings = layout.walls
    pixels_per_meter, y_scale = layout.border["pixels_per_meter"], layout.border["y_scale"]
    height = settings["gate_height_m"]
    rect = gate_rect(gate)
    left, top, right, bottom = rect
    axis = long_axis(rect, y_scale)
    low, high = rect[axis], rect[axis + 2]
    half = (high - low) / 2
    stub = settings["gate_open_stub_m"]
    shift = leaf_travel(half, openness, stub)
    screen_scale = pixels_per_meter * (y_scale if axis else 1)
    leaves = leaf_rects(rect, axis, openness, stub)
    quads = []

    gate_line = None if axis else ((left, top), (right, top))

    def add_face(a, b, u0, u1, south, region="gate_face", north=None):
        quads.append(WallQuad(south, ((a, south, height), (b, south, height), (b, south, 0), (a, south, 0)),
                              region, ((u0, 0), (u1, 0), (u1, 1), (u0, 1)), line=gate_line, north=north))

    def sliding(side, leaf, scale, body_pixels):
        """이음새 칸은 한 번, 몸통 칸은 바깥으로 반복해 문짝과 함께 민 뒤 남은 문짝 범위로 자른다."""
        # near·far는 가운데 이음새에서 바깥으로 잰 거리다. u=0이 이음새라 왼쪽 문짝은 좌우가 뒤집힌다.
        direction = -1 if side == 0 else 1
        seam = low + half + direction * shift
        for near, far, span, is_lead in leaf_face_spans(half, settings["door_lead_pixels"] / scale, body_pixels / scale):
            (a, u_a), (b, u_b) = sorted(((seam + direction * near, 0.0), (seam + direction * far, (far - near) / span)))
            first, last = max(a, leaf[axis]), min(b, leaf[axis + 2])
            if last - first > EPSILON:
                yield first, last, *(u_a + (u_b - u_a) * (value - a) / (b - a) for value in (first, last)), is_lead

    for side, leaf in enumerate(leaves):
        for first, last, u0, u1, is_lead in sliding(side, leaf, screen_scale, settings["segment_pixels"]):
            if axis:
                points = (left, first), (left, last), (right, last), (right, first)
            else:
                points = (first, top), (last, top), (last, bottom), (first, bottom)
            quads.append(WallQuad(max(y for _, y in points), tuple(lift(point, height) for point in points),
                                  "door_top_lead" if is_lead else "gate_top", ((u0, 0), (u1, 0), (u1, 1), (u0, 1)),
                                  line=gate_line, north=leaf[1] if axis else None))
        if axis:
            # 세로 문은 문짝마다 남쪽 끝면이 보인다. 위쪽 문짝의 끝면은 열릴수록 위로 올라간다.
            add_face(left, right, 0.0, 1.0, leaf[3], "gate_end", north=leaf[1])
        else:
            for first, last, u0, u1, is_lead in sliding(side, leaf, pixels_per_meter, settings["door_body_pixels"]):
                add_face(first, last, u0, u1, bottom, "door_lead" if is_lead else "gate_face")
    return quads


def leaf_face_spans(half, lead, body):
    """문짝의 (시작, 끝, 원래 칸 길이, 이음새 여부). 이음새에서 바깥 방향의 거리다."""
    spans = [(0.0, min(lead, half), lead, True)]
    near = lead
    while near < half - EPSILON:
        spans.append((near, min(near + body, half), body, False))
        near += body
    return spans


def in_front(quad, position_m, radius_m):
    """지면 위치의 몸체보다 앞(카메라 쪽)에 그려야 하는 면이면 True.

    비스듬한 벽은 한 면이 y로 수십 m에 걸치므로 대표 y가 아니라 몸체 x에서의 벽선 y와 비교한다.
    세로 문은 문 옆에 선 몸체를 가리지 않는다. 문 폭 안에서 문짝 전체가 몸체보다 남쪽일 때만 앞이다.
    """
    x, y = position_m
    if quad.line is not None:
        (ax, ay), (bx, by) = quad.line
        ratio = (max(min(ax, bx), min(max(ax, bx), x)) - ax) / (bx - ax)
        return ay + (by - ay) * ratio > y
    xs = [point[0] for point in quad.points]
    reach = radius_m - COVER_MARGIN_M
    return x + reach > min(xs) and x - reach < max(xs) and quad.north > y


def body_screen_rect(foot, radius_m, pixels_per_meter_x, height_pixels):
    """가림 판정에 쓰는 몸체의 화면 사각형. `foot`은 지면 위치의 화면 좌표다."""
    half = (radius_m - COVER_MARGIN_M) * pixels_per_meter_x
    margin = COVER_MARGIN_M * pixels_per_meter_x
    return foot[0] - half, foot[1] - height_pixels, foot[0] + half, foot[1] - margin


def covers(quad_screen, body_screen):
    """화면의 외접 사각형이 겹치는지 판정한다. 기체를 가리는 앞쪽 면의 반투명 처리에 쓴다."""
    xs, ys = zip(*quad_screen)
    left, top, right, bottom = body_screen
    return min(xs) < right and max(xs) > left and min(ys) < bottom and max(ys) > top
