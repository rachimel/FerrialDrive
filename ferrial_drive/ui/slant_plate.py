"""목표 패널·지점 마커·방향 표시가 함께 쓰는 사선 판 조형. 화면 좌표와 표시 값만 받는다."""

# 판의 기울기: 높이에 대한 가로 이동 비율
LEAN_RATIO = 0.3
# 거리·남은 수의 숫자 배율, 단위 배율, 둘 사이 간격(px)
VALUE_SCALE, UNIT_SCALE, UNIT_GAP_PIXELS = 1.35, 0.9, 3
UNIT_OPACITY = 0.75
# 지점 번호판의 좌우 합계 여백(px)
TAG_PADDING_PIXELS = 16
VALUE_ROLE = "v2_weapon_name"


def ink(view):
    """강조색 판 위의 글자와 어두운 판의 면 색."""
    return view.config.colors["background"]


def slab(view, x, y, width, height, color, opacity, lean=None):
    """윗변이 오른쪽으로 기운 평행사변형. (x, y)는 아랫변 왼쪽 끝의 x와 윗변의 y다."""
    lean = height * LEAN_RATIO if lean is None else lean
    view.polygon(((x + lean, y), (x + width + lean, y), (x + width, y + height), (x, y + height)),
                 color, opacity, filled=True)


def value_width(view, value, unit):
    renderer = view.renderer
    return (renderer.text_size(value, VALUE_ROLE)[0] * VALUE_SCALE + UNIT_GAP_PIXELS
            + renderer.text_size(unit, VALUE_ROLE)[0] * UNIT_SCALE)


def draw_value(view, value, unit, x, baseline, color, opacity):
    """숫자는 크게, 단위는 작게 같은 바닥선에 놓는다."""
    renderer = view.renderer
    width, height = renderer.text_size(value, VALUE_ROLE)
    unit_height = renderer.text_size(unit, VALUE_ROLE)[1]
    renderer.text(value, x, baseline - height * VALUE_SCALE, VALUE_ROLE, color, opacity,
                  scale_x=VALUE_SCALE, scale_y=VALUE_SCALE, dynamic=True)
    renderer.text(unit, x + width * VALUE_SCALE + UNIT_GAP_PIXELS,
                  baseline - unit_height * UNIT_SCALE - height * (VALUE_SCALE - 1) * 0.12, VALUE_ROLE, color,
                  opacity * UNIT_OPACITY, scale_x=UNIT_SCALE, scale_y=UNIT_SCALE)


def tag_width(view, number):
    return view.renderer.text_size(number, VALUE_ROLE)[0] + TAG_PADDING_PIXELS


def draw_tag(view, x, y, height, number, opacity):
    """지점 번호를 담은 강조색 판. 판의 폭을 반환한다."""
    renderer = view.renderer
    text_height = renderer.text_size(number, VALUE_ROLE)[1]
    width = tag_width(view, number)
    slab(view, x, y, width, height, view.ui_accent, opacity)
    renderer.text(number, x + (width + height * LEAN_RATIO) / 2, y + (height - text_height) / 2, VALUE_ROLE,
                  ink(view), opacity, align="center")
    return width
