"""전투 효과가 늘이고 돌려 쓰는 흰색 도형의 RGBA 픽셀. 색과 불투명도는 그릴 때 곱한다.

큰 삼각형·원을 가로줄이나 선분 단위로 그리지 않고 도형 하나를 한 번에 제출하기 위한 원본이다.
"""

from math import hypot


def _streak(u, v):
    """가로로 긴 마름모. 중심에서 양 끝으로 뾰족해진다."""
    return 1 - abs(u) - abs(v)


def _disc(u, v):
    return 1 - hypot(u, v)


def _ring(u, v):
    """바깥 가장자리에 붙은 얇은 띠. 두께는 반지름의 약 8%다."""
    return .04 - abs(hypot(u, v) - .95)


# 이름: (너비, 높이, 부호 있는 거리 함수, 경계를 부드럽게 하는 폭)
SHAPES = {
    "streak": (256, 64, _streak, .06),
    "disc": (64, 64, _disc, .12),
    "ring": (256, 256, _ring, .012),
}


def shape_rows(name):
    """(너비, 높이, 위에서부터의 RGBA 줄 목록)을 반환한다. -1~1 좌표를 픽셀 중심에서 표본화한다."""
    width, height, distance, softness = SHAPES[name]
    rows = []
    for y in range(height):
        v = (y + .5) / height * 2 - 1
        row = bytearray(b"\xff" * (width * 4))
        row[3::4] = bytes(round(255 * min(1., max(0., distance((x + .5) / width * 2 - 1, v) / softness)))
                          for x in range(width))
        rows.append(bytes(row))
    return width, height, rows
