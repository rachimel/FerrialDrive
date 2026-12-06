"""훈련 코스 지점 마커와 화면 밖 방향 표시. 위치·반지름은 호출자가 화면 좌표로 준다. 게임 상태를 읽지 않는다.

큰 고리·원반·발판 옆면은 렌더러의 `effect_shape`(로딩에서 준비한 부드러운 도형 텍스처)를 늘여 한 번에 그린다.
선분·다각형으로 고리를 그리지 않는다([그래픽스 가이드라인](../../docs/graphics_guidelines.md)).
방향 표시의 `filtered_polygons`는 기준점을 정수 픽셀에 맞춰 같은 도형 텍스처를 재사용한다.
"""

from math import cos, hypot, pi, sin

from ferrial_drive.rendering.effect_shapes import PAD_RIM_DEPTH_RATIO, pad_gap_shape_name

from .slant_plate import draw_tag, draw_value, ink, slab, tag_width, value_width, LEAN_RATIO, VALUE_ROLE, VALUE_SCALE

# 현재 지점의 발판: 바닥면·안쪽 원·옆면 불투명도, 안쪽 원과 지주 받침의 크기 비율
FLOOR_OPACITY, INSET_SCALE, INSET_OPACITY, RIM_OPACITY = 0.13, 0.9, 0.4, 0.75
FOOT_SCALE, FOOT_OPACITY = 0.09, 0.8
# 번호 깃발: 지주 높이·두께(px), 번호판의 글자 위아래 여백(px), 마감 조각
POLE_PIXELS, POLE_WIDTH_PIXELS, POLE_OPACITY = 108, 2, 0.85
TAG_HEIGHT_PADDING_PIXELS, END_PIECE_PIXELS, END_PIECE_OPACITY = 8, 3, 0.8
# 아직 차례가 아닌 지점
LATER_SCALE, LATER_OPACITY, LATER_INSET_SCALE, LATER_INSET_OPACITY = 0.7, 0.5, 0.86, 0.25
LATER_TAG_OPACITY = 0.55
# 지점 사이의 정적 점선: 길이·간격·두께(px), 양 끝에서 비우는 길이(px)
DASH_PIXELS, DASH_SPACING_PIXELS, DASH_WIDTH_PIXELS, DASH_END_PIXELS = 18, 40, 3, 70
DASH_FADE_PIXELS = 40
PATH_OPACITY = 0.55
# 상시 애니메이션: 맥동 주기(초)·크기 변화 비율·맥동 밝기 변화 폭, 테두리 틈이 한 바퀴 도는 시간(초)
PULSE_SECONDS, PULSE_SCALE, PULSE_GLOW = 5.0, 0.1, 0.3
SPIN_SECONDS = 25.0
# 발판 조명: 발판 아래 번짐의 지름 배율·불투명도(맥동에서 더해지는 폭), 발판 안을 도는 광점의 궤도 비율·지름 비율(발판 지름 기준)·불투명도·색
LIGHT_BLOOM_SCALE, LIGHT_BLOOM_OPACITY, LIGHT_BLOOM_PULSE = 1.6, 0.16, 0.1
LIGHT_SPOT_ORBIT, LIGHT_SPOT_SCALE, LIGHT_SPOT_OPACITY, LIGHT_SPOT_COLOR = 0.5, 0.8, 0.3, "#A0FFDC"
# 뒤 지점의 맥동: 앞 지점보다 늦는 위상(주기 비율)과 변화 비율
LATER_PULSE_PHASE, LATER_PULSE_SCALE = 0.2, 0.06
# 등장: 발판이 커지는 시간(초), 지주가 올라오는 시작 지연 비율, 뒤 지점이 차례로 늦게 뜨는 간격(초)
APPEAR_SECONDS, APPEAR_POLE_DELAY_SECONDS, LATER_STAGGER_SECONDS = 0.5, 0.1, 0.08
# 지점에 닿을 때의 섬광: 수명(초), 마지막 크기 비율
REACH_FLASH_SECONDS = 0.9
# 퇴장: 테두리가 퍼지는 시간(초)·바깥 호/안쪽 호의 최대 확대 비율, 바닥 섬광 시간(초),
# 깃발이 지주와 함께 내려가는 시간(초)·흐려지는 시간(초)
REACH_SPREAD_SECONDS, REACH_SPREAD_OUTER, REACH_SPREAD_INNER = 0.7, 1.8, 1.1
REACH_DISC_SECONDS, REACH_FLAG_LOWER_SECONDS, REACH_FLAG_FADE_SECONDS = 0.3, 0.6, 0.5
# 퇴장 중 바깥 호 네 조각이 도는 각도(도). 안쪽 테두리는 끊기지 않고 돌지 않는다.
REACH_SPIN_DEGREES = 135
# 화면 밖 방향 표시: 가장자리 여백, 좌우 가장자리의 위·아래 한계, 위·아래 가장자리의 좌우 한계(px)
EDGE_MARGIN_PIXELS = 18
EDGE_TOP_PIXELS, EDGE_BOTTOM_PIXELS, EDGE_SIDE_PIXELS = 110, 130, 130
# 왼쪽 위 HUD(미니맵·목표 패널)를 피할 때 더하는 여유(px)
EDGE_KEEP_OUT_PIXELS = 84
EDGE_DETAIL_OPACITY, EDGE_SEAM_OPACITY, EDGE_PLATE_OPACITY = 0.65, 0.8, 0.9
EDGE_PLATE_DEPTH_PIXELS = 40
WHITE = "#FFFFFF"


def offscreen_arrow(point, width, height, margin=EDGE_MARGIN_PIXELS):
    """화면 밖 지점을 가리키는 (표시 위치, 방향 단위 벡터). 여백 안이면 None."""
    x, y = point
    if margin <= x <= width - margin and margin <= y <= height - margin:
        return None
    cx, cy = width / 2, height / 2
    dx, dy = x - cx, y - cy
    # 화면 중심에서 지점으로 가는 선이 여백 안쪽 사각형과 만나는 곳에 둔다.
    scale = min((cx - margin) / abs(dx) if dx else float("inf"), (cy - margin) / abs(dy) if dy else float("inf"))
    length = (dx * dx + dy * dy) ** .5
    return (cx + dx * scale, cy + dy * scale), (dx / length, dy / length)


def edge_anchor(point, width, height, keep_out=(0, 0), keep_out_right=None):
    """화면 밖 지점의 (x, y, 바깥 법선). 화면 안이면 None. 기준점은 정수 픽셀이다.

    `keep_out`은 왼쪽 위에서 비워 둘 HUD 영역의 (오른쪽, 아래) 끝이다.
    `keep_out_right`는 오른쪽 위에서 비워 둘 영역의 (왼쪽, 아래) 끝이다.
    """
    if 0 <= point[0] <= width and 0 <= point[1] <= height:
        return None
    (x, y), (ux, uy) = offscreen_arrow(point, width, height)
    if abs(x - width / 2) >= width / 2 - EDGE_MARGIN_PIXELS - 1:
        top = EDGE_TOP_PIXELS
        if x < width / 2 and keep_out[1]:
            top = max(top, keep_out[1] + EDGE_KEEP_OUT_PIXELS)
        if x > width / 2 and keep_out_right:
            top = max(top, keep_out_right[1] + EDGE_KEEP_OUT_PIXELS)
        y = max(top, min(height - EDGE_BOTTOM_PIXELS, y))
        return round(x), round(y), (1 if ux > 0 else -1, 0)
    left = EDGE_SIDE_PIXELS
    if y < height / 2 and keep_out[0]:
        left = max(left, keep_out[0] + EDGE_KEEP_OUT_PIXELS)
    right = width - EDGE_SIDE_PIXELS
    if y < height / 2 and keep_out_right:
        right = min(right, keep_out_right[0] - EDGE_KEEP_OUT_PIXELS)
    x = max(left, min(right, x))
    return round(x), round(y), (0, 1 if uy > 0 else -1)


def draw_edge_marker(view, anchor, opacity, number, distance_m=None):
    """화면 가장자리의 레일과 바깥을 가리키는 돌출, 지점 번호와 거리."""
    x, y, (nx, ny) = anchor
    tx, ty = -ny, nx
    renderer, accent = view.renderer, view.ui_accent

    def at(along, depth):
        return x + tx * along - nx * depth, y + ty * along - ny * depth

    renderer.filtered_polygons(((at(-24, 21), at(-3, 1), at(3, 1), at(24, 21)),
                                (at(-58, 23), at(58, 23), at(52, 29), at(-52, 29))), accent, opacity, 2)
    renderer.filtered_polygons(((at(-11, 17), at(0, 7), at(11, 17), at(8, 17), at(0, 10), at(-8, 17)),), ink(view),
                               opacity * EDGE_SEAM_OPACITY, 2)
    details = [(at(-40, 33), at(40, 33), at(40, 35), at(-40, 35))]
    for side in (-1, 1):
        details.append((at(side * 62, 23), at(side * 70, 23), at(side * 65, 29), at(side * 57, 29)))
        details.append((at(side * 74, 23), at(side * 78, 23), at(side * 73, 29), at(side * 69, 29)))
    renderer.filtered_polygons(tuple(details), accent, opacity * EDGE_DETAIL_OPACITY, 2)

    value = "" if distance_m is None else f"{distance_m:.0f}"
    text_height = renderer.text_size(number, VALUE_ROLE)[1] * VALUE_SCALE
    height = text_height + 10
    number_width = tag_width(view, number)
    plate = value_width(view, value, "m") + 20 if value else 0
    full = number_width + plate + 2
    cx, cy = at(0, EDGE_PLATE_DEPTH_PIXELS + (height / 2 if ny else full / 2 + 8))
    left, top = cx - full / 2, cy - height / 2
    draw_tag(view, left - 4, top, height, number, opacity)
    if value:
        slab(view, left + number_width, top, plate, height, ink(view), opacity * EDGE_PLATE_OPACITY,
             height * LEAN_RATIO)
        slab(view, left + number_width + plate + 3, top, END_PIECE_PIXELS, height, accent,
             opacity * END_PIECE_OPACITY, height * LEAN_RATIO)
        draw_value(view, value, "m", left + number_width + 14, top + height - 6, view.config.colors["text"], opacity)


def _ease_out(progress):
    """끝에서 부드럽게 멈추는 5차(quint) 감속 곡선. 모든 등장·퇴장 보간이 쓴다."""
    progress = min(1.0, max(0.0, progress))
    return 1 - (1 - progress) ** 5


def _ease_expo(progress):
    """처음에 급히 떨어지는 지수 곡선(1에서 0으로 가는 값의 보수)."""
    progress = min(1.0, max(0.0, progress))
    return 1.0 if progress >= 1 else 1 - 2 ** (-10 * progress)


def _pulse_wave(time_seconds, phase=0.0):
    """0에서 1 사이를 PULSE_SECONDS 주기로 오가는 값."""
    return (1 - cos((time_seconds / PULSE_SECONDS - phase) * 2 * pi)) / 2


def flow_speed_pixels(radii):
    """점선이 흐르는 속도(px/초). 가로 반지름 둘레를 SPIN_SECONDS에 한 바퀴 도는 속도로, 틈의 회전과 맞는다."""
    return 2 * pi * radii[0] / SPIN_SECONDS


def _draw_path(view, points, opacity, time_seconds=0.0, speed_pixels=0.0):
    """다음 지점부터 이어지는 점선. 화면 밖 조각은 제출하지 않는다. 점선은 다음 지점 쪽으로 흐른다."""
    window = view.config.window
    flow = (time_seconds * speed_pixels) % DASH_SPACING_PIXELS
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        length = hypot(bx - ax, by - ay)
        if length <= 0:
            continue
        ux, uy = (bx - ax) / length, (by - ay) / length
        side_x, side_y = -uy * DASH_WIDTH_PIXELS / 2, ux * DASH_WIDTH_PIXELS / 2
        end = length - DASH_END_PIXELS
        distance = DASH_END_PIXELS - DASH_SPACING_PIXELS + flow
        while distance < end:
            # 양 끝에서는 점선을 잘라 내고, 끝 가까이에서는 흐려진다.
            start, stop = max(distance, DASH_END_PIXELS), min(distance + DASH_PIXELS, end)
            distance += DASH_SPACING_PIXELS
            if stop <= start:
                continue
            fade = min(1.0, (start - DASH_END_PIXELS) / DASH_FADE_PIXELS + .3, (end - stop) / DASH_FADE_PIXELS + .3)
            x, y = ax + ux * start, ay + uy * start
            if -DASH_PIXELS <= x <= window["width"] + DASH_PIXELS and -DASH_PIXELS <= y <= window["height"] + DASH_PIXELS:
                ex, ey = ax + ux * stop, ay + uy * stop
                view.polygon(((x + side_x, y + side_y), (ex + side_x, ey + side_y),
                              (ex - side_x, ey - side_y), (x - side_x, y - side_y)),
                             view.ui_accent, opacity * PATH_OPACITY * max(0.0, fade), filled=True)


def _draw_later(view, center, radii, number, opacity, time_seconds=0.0, step=1):
    """아직 차례가 아닌 지점. 앞 지점일수록 먼저 맥동해 순서가 보인다."""
    renderer, accent = view.renderer, view.ui_accent
    x, y = center
    if opacity <= 0:
        return
    wave = _pulse_wave(time_seconds, LATER_PULSE_PHASE * step)
    scale = LATER_SCALE * (1 + LATER_PULSE_SCALE * wave)
    width, height = 2 * radii[0] * scale, 2 * radii[1] * scale
    renderer.effect_shape("ring", x, y, width, height, accent, opacity * LATER_OPACITY * (.75 + .5 * wave))
    renderer.effect_shape("hair_ring", x, y, width * LATER_INSET_SCALE, height * LATER_INSET_SCALE, accent,
                          opacity * LATER_INSET_OPACITY * (.7 + .6 * wave))
    tag_height = renderer.text_size(number, VALUE_ROLE)[1] + 4
    draw_tag(view, x - (tag_width(view, number) + tag_height * LEAN_RATIO) / 2, y - tag_height / 2, tag_height,
             number, opacity * LATER_TAG_OPACITY)


def _draw_current(view, center, radii, number, opacity, time_seconds=0.0, appear_seconds=None):
    """판정 반지름 그대로의 낮은 원형 발판과 번호 깃발.

    `time_seconds`는 맥동·회전의 기준 시간, `appear_seconds`는 등장 후 경과(None이면 이미 등장함)이다.
    """
    renderer, accent = view.renderer, view.ui_accent
    x, y = center
    grow = fade = pole_progress = 1.0
    if appear_seconds is not None:
        grow = _ease_out(appear_seconds / APPEAR_SECONDS)
        fade = _ease_out(appear_seconds / (APPEAR_SECONDS * .6))
        pole_progress = _ease_out((appear_seconds - APPEAR_POLE_DELAY_SECONDS) / (APPEAR_SECONDS * .8))
    if fade <= 0 or grow <= 0:
        return
    wave = _pulse_wave(time_seconds)
    size = grow * (1 + PULSE_SCALE * wave)
    rx, ry = radii[0] * size, radii[1] * size
    glow = 1 - PULSE_GLOW + PULSE_GLOW * wave
    opacity *= fade
    # 발판의 조명: 바닥에 번지는 빛, 그 위의 바닥면, 발판 안을 도는 광점
    renderer.effect_shape("glow", x, y, 2 * rx * LIGHT_BLOOM_SCALE, 2 * ry * LIGHT_BLOOM_SCALE, accent,
                          opacity * (LIGHT_BLOOM_OPACITY + LIGHT_BLOOM_PULSE * wave))
    renderer.effect_shape("disc", x, y, 2 * rx, 2 * ry, accent, opacity * FLOOR_OPACITY * (.6 + .8 * wave))
    orbit = time_seconds / SPIN_SECONDS * 2 * pi
    renderer.effect_shape("glow", x + cos(orbit) * rx * LIGHT_SPOT_ORBIT, y + sin(orbit) * ry * LIGHT_SPOT_ORBIT,
                          rx * LIGHT_SPOT_SCALE, ry * LIGHT_SPOT_SCALE, LIGHT_SPOT_COLOR,
                          opacity * LIGHT_SPOT_OPACITY * (.6 + .4 * wave))
    # 테두리의 틈이 SPIN_SECONDS에 한 바퀴 돈다. 틈 모양만 다른 도형을 프레임으로 바꿔 그린다.
    renderer.effect_shape(pad_gap_shape_name(time_seconds / SPIN_SECONDS * 360), x, y, 2 * rx, 2 * ry, accent,
                          opacity * glow)
    renderer.effect_shape("hair_ring", x, y, 2 * rx * INSET_SCALE, 2 * ry * INSET_SCALE, accent,
                          opacity * INSET_OPACITY * (.7 + .6 * wave))
    renderer.effect_shape("pad_rim", x, y + ry * PAD_RIM_DEPTH_RATIO / 2, 2 * rx, ry * (2 + PAD_RIM_DEPTH_RATIO),
                          accent, opacity * RIM_OPACITY)
    renderer.effect_shape("foot_ring", x, y, 2 * rx * FOOT_SCALE, 2 * ry * FOOT_SCALE, accent,
                          opacity * FOOT_OPACITY)
    pole = POLE_PIXELS * pole_progress
    if pole >= TAG_HEIGHT_PADDING_PIXELS * 2:
        _draw_flag(view, x, y, number, opacity, pole, y - pole)


def _draw_flag(view, x, y, number, opacity, pole, tag_top):
    """바닥 (x, y)에서 `pole` 높이로 선 지주와 `tag_top`에 걸린 번호판."""
    accent = view.ui_accent
    height = view.renderer.text_size(number, VALUE_ROLE)[1] + TAG_HEIGHT_PADDING_PIXELS
    half = POLE_WIDTH_PIXELS / 2
    view.polygon(((x - half, y - pole), (x + half, y - pole), (x + half, y), (x - half, y)), accent,
                 opacity * POLE_OPACITY, filled=True)
    width = draw_tag(view, x + half, tag_top, height, number, opacity)
    slab(view, x + half + width + 4, tag_top, END_PIECE_PIXELS, height, accent, opacity * END_PIECE_OPACITY,
         height * LEAN_RATIO)


def draw_course_markers(view, points, next_index, radii, opacity, *, distance_m=None, keep_out=(0, 0),
                        keep_out_right=None, time_seconds=0.0, appear_seconds=None):
    """`points`는 화면 좌표, `radii`는 (가로, 세로) 화면 반지름이다. 지난 지점은 그리지 않는다.

    `time_seconds`는 맥동·회전·점선 흐름의 기준 시간이다. `appear_seconds`는 이 코스의 현재 지점이 나타난 뒤
    경과 시간이고, None이면 이미 나타나 있다. 뒤 지점은 순서대로 조금씩 늦게 나타난다.

    다음 지점이 화면 밖이라 가장자리에 방향과 거리를 표시했으면 참을 반환한다.
    """
    remaining = points[next_index:]
    if not remaining:
        return False
    _draw_path(view, remaining, opacity, time_seconds, flow_speed_pixels(radii))
    for offset in range(len(remaining) - 1, 0, -1):
        # 뒤 지점부터 그려 다음 지점이 위에 온다.
        fade = 1.0
        if appear_seconds is not None:
            fade = _ease_out((appear_seconds - offset * LATER_STAGGER_SECONDS) / (APPEAR_SECONDS * .8))
        _draw_later(view, remaining[offset], radii, f"{next_index + offset + 1:02}", opacity * fade, time_seconds, offset)
    number = f"{next_index + 1:02}"
    _draw_current(view, remaining[0], radii, number, opacity, time_seconds, appear_seconds)
    window = view.config.window
    anchor = edge_anchor(remaining[0], window["width"], window["height"], keep_out, keep_out_right)
    if anchor is None:
        return False
    draw_edge_marker(view, anchor, opacity, number, distance_m)
    return distance_m is not None


def draw_reach_flash(view, center, radii, age_seconds, opacity, *, number="", phase_seconds=0.0):
    """지점에 닿은 뒤 `age_seconds`가 지난 퇴장 연출.

    닿은 순간의 틈 위치(`phase_seconds`는 그때의 마커 시계)에서 시작한 테두리 호 네 조각이 동시에 퍼지며 돌고 흐려진다.
    바깥 호만 `REACH_SPIN_DEGREES`만큼 돌고, 안쪽 테두리는 끊기지 않은 원이 돌지 않고 퍼진다.
    `number`가 있으면 깃발이 지주와 함께 아래로 내려가며 흐려진다. 모든 보간은 quint·지수 곡선이다.
    """
    if not 0 <= age_seconds < REACH_FLASH_SECONDS:
        return
    renderer = view.renderer
    spread = _ease_out(age_seconds / REACH_SPREAD_SECONDS)
    fade = (1 - min(1.0, age_seconds / REACH_SPREAD_SECONDS)) ** 1.5
    flash = 1 - _ease_expo(age_seconds / REACH_DISC_SECONDS)
    renderer.effect_shape("disc", *center, 2 * radii[0] * (1 + .9 * spread), 2 * radii[1] * (1 + .9 * spread),
                          WHITE, opacity * .3 * flash)
    outer = 1 + REACH_SPREAD_OUTER * spread
    arcs = pad_gap_shape_name(phase_seconds / SPIN_SECONDS * 360 + REACH_SPIN_DEGREES * spread)
    renderer.effect_shape(arcs, *center, 2 * radii[0] * outer, 2 * radii[1] * outer, view.ui_accent,
                          opacity * .95 * fade)
    inner = 1 + REACH_SPREAD_INNER * spread
    renderer.effect_shape("pad_ring", *center, 2 * radii[0] * inner, 2 * radii[1] * inner, view.ui_accent,
                          opacity * .5 * fade)
    if number:
        x, y = center
        flag_opacity = opacity * (1 - age_seconds / REACH_FLAG_FADE_SECONDS)
        pole = POLE_PIXELS * (1 - _ease_out(age_seconds / REACH_FLAG_LOWER_SECONDS))
        if flag_opacity > 0 and pole >= TAG_HEIGHT_PADDING_PIXELS * 2:
            _draw_flag(view, x, y, number, flag_opacity, pole, y - pole)
