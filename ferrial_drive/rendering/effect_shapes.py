"""전투 효과가 늘이고 돌려 쓰는 흰색 도형의 RGBA 픽셀. 색과 불투명도는 그릴 때 곱한다.

큰 삼각형·원을 가로줄이나 선분 단위로 그리지 않고 도형 하나를 한 번에 제출하기 위한 원본이다.
"""

from math import atan2, degrees, hypot, pi, radians


def _streak(u, v):
    """가로로 긴 마름모. 중심에서 양 끝으로 뾰족해진다."""
    return 1 - abs(u) - abs(v)


def _disc(u, v):
    return 1 - hypot(u, v)


def _ring(u, v):
    """바깥 가장자리에 붙은 얇은 띠. 두께는 반지름의 약 8%다."""
    return .04 - abs(hypot(u, v) - .95)


def _pad_ring(u, v):
    """지점 발판의 바깥 테두리. 두께는 반지름의 2.5%다."""
    return .0125 - abs(hypot(u, v) - .9875)


def _hair_ring(u, v):
    """발판 안쪽의 가는 원."""
    return .006 - abs(hypot(u, v) - .992)


def _foot_ring(u, v):
    """깃발 지주 받침의 굵은 작은 원."""
    return .15 - abs(hypot(u, v) - .85)


# 도는 틈이 있는 발판 테두리: 틈 개수, 틈 반폭(도), 한 틈 간격 안에서 굽는 프레임 수
PAD_GAP_COUNT, _GAP_HALF_DEGREES, PAD_GAP_FRAMES = 4, 4.0, 36
_GAP_PERIOD_DEGREES = 360 / PAD_GAP_COUNT


def pad_gap_shape_name(angle_degrees):
    """틈이 `angle_degrees`만큼 돈 발판 테두리 도형의 이름. 틈 간격 안에서 프레임으로 올림하지 않고 내림한다."""
    frame = int((angle_degrees % _GAP_PERIOD_DEGREES) / _GAP_PERIOD_DEGREES * PAD_GAP_FRAMES)
    return f"pad_ring_gap_{frame}"


def _gap_distance(u, v, frame):
    """발판 테두리의 부호 있는 거리와 틈까지의 거리 중 작은 값. 틈 가장자리도 같은 폭으로 부드럽다."""
    ring = _pad_ring(u, v)
    offset = radians(frame * _GAP_PERIOD_DEGREES / PAD_GAP_FRAMES)
    step = 2 * pi / PAD_GAP_COUNT
    # 가장 가까운 틈 중심과의 각도 차(라디안)
    delta = abs((atan2(v, u) - offset + step / 2) % step - step / 2)
    return min(ring, (delta - radians(_GAP_HALF_DEGREES)) * hypot(u, v))


def _gap_function(frame):
    return lambda u, v: _gap_distance(u, v, frame)


# 발판 옆면의 깊이(세로 반지름 대비)와 판 이음새의 각도(도)·반폭(도)
PAD_RIM_DEPTH_RATIO = .1
_RIM_SEAM_DEGREES, _RIM_SEAM_HALF_DEGREES = (27, 63, 117, 153), 2


def _pad_rim(u, v):
    """타원 앞쪽 절반 아래로 내려온 옆면. 도형의 세로 범위는 위 -1에서 아래 1 + 깊이(반지름 단위)다."""
    y = (v + 1) / 2 * (2 + PAD_RIM_DEPTH_RATIO) - 1
    if y <= 0 or abs(u) >= 1:
        return -1.
    edge = (1 - u * u) ** .5
    angle = degrees(atan2(edge, u))
    if any(abs(angle - seam) <= _RIM_SEAM_HALF_DEGREES for seam in _RIM_SEAM_DEGREES):
        return -1.
    return min(y - edge, edge + PAD_RIM_DEPTH_RATIO * edge ** .6 - y)


# 이름: (너비, 높이, 부호 있는 거리 함수, 경계를 부드럽게 하는 폭)
SHAPES = {
    "streak": (256, 64, _streak, .06),
    "disc": (64, 64, _disc, .12),
    "glow": (64, 64, _disc, .97),
    "ring": (256, 256, _ring, .012),
    "pad_ring": (512, 256, _pad_ring, .008),
    "hair_ring": (512, 256, _hair_ring, .004),
    "foot_ring": (64, 32, _foot_ring, .1),
    "pad_rim": (512, 256, _pad_rim, .01),
}
for _frame in range(PAD_GAP_FRAMES):
    SHAPES[f"pad_ring_gap_{_frame}"] = (512, 256, _gap_function(_frame), .008)
_GAP_BAND = []


def _gap_band():
    """테두리 띠(알파가 0이 아닌 픽셀)만 모은 (x, y, u, v). 프레임마다 전체 픽셀을 계산하지 않기 위한 캐시다."""
    if not _GAP_BAND:
        width, height, _, softness = SHAPES["pad_ring"]
        for y in range(height):
            v = (y + .5) / height * 2 - 1
            for x in range(width):
                u = (x + .5) / width * 2 - 1
                if _pad_ring(u, v) > 0:
                    _GAP_BAND.append((x, y, u, v))
    return _GAP_BAND


def shape_rows(name):
    """(너비, 높이, 위에서부터의 RGBA 줄 목록)을 반환한다. -1~1 좌표를 픽셀 중심에서 표본화한다."""
    width, height, distance, softness = SHAPES[name]
    if name.startswith("pad_ring_gap_"):
        frame = int(name.rsplit("_", 1)[1])
        rows = [bytearray([255, 255, 255, 0] * width) for _ in range(height)]
        for x, y, u, v in _gap_band():
            rows[y][x * 4 + 3] = round(255 * min(1., max(0., _gap_distance(u, v, frame) / softness)))
        return width, height, [bytes(row) for row in rows]
    rows = []
    for y in range(height):
        v = (y + .5) / height * 2 - 1
        row = bytearray(b"\xff" * (width * 4))
        row[3::4] = bytes(round(255 * min(1., max(0., distance((x + .5) / width * 2 - 1, v) / softness)))
                          for x in range(width))
        rows.append(bytes(row))
    return width, height, rows
