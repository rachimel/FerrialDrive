"""훈련 코스 지점 마커. 바닥에 놓인 타원 고리와 번호를 그린다. 위치·반지름은 호출자가 화면 좌표로 준다."""

from math import cos, sin, tau

ELLIPSE_SEGMENTS = 40
# 다음 지점 고리 안쪽에서 퍼지는 고리의 주기(초)와 최소 크기 비율
PULSE_SECONDS = 1.2
PULSE_MIN_RATIO = 0.35
FILL_OPACITY = 0.18
LATER_OPACITY = 0.35  # 아직 차례가 아닌 지점
LINK_OPACITY = 0.25  # 다음 지점부터 이어지는 경로 선
LABEL_GAP_PIXELS = 10
# 다음 지점 위의 빛기둥: 높이·반폭(px), 아래에서 위로 옅어지는 단 수, 불투명도, 꼭대기 마름모 반지름(px)
BEACON_HEIGHT_PIXELS = 150
BEACON_HALF_WIDTH = 3
BEACON_SEGMENTS = 6
BEACON_OPACITY = 0.55
DIAMOND_PIXELS = 7
# 다음 지점이 화면 밖이면 화면 가장자리 여백 안쪽에 방향 화살표를 둔다(px).
EDGE_MARGIN_PIXELS = 72
ARROW_PIXELS = 16


def ellipse(center, radius_x, radius_y, segments=ELLIPSE_SEGMENTS):
    x, y = center
    return [(x + cos(tau * index / segments) * radius_x, y + sin(tau * index / segments) * radius_y)
            for index in range(segments)]


def offscreen_arrow(point, width, height, margin=EDGE_MARGIN_PIXELS):
    """화면 밖 지점을 가리키는 (화살표 위치, 방향 단위 벡터). 화면 안이면 None."""
    x, y = point
    if margin <= x <= width - margin and margin <= y <= height - margin:
        return None
    cx, cy = width / 2, height / 2
    dx, dy = x - cx, y - cy
    # 화면 중심에서 지점으로 가는 선이 여백 안쪽 사각형과 만나는 곳에 둔다.
    scale = min((cx - margin) / abs(dx) if dx else float("inf"), (cy - margin) / abs(dy) if dy else float("inf"))
    length = (dx * dx + dy * dy) ** .5
    return (cx + dx * scale, cy + dy * scale), (dx / length, dy / length)


def draw_offscreen_arrow(view, point, opacity):
    window = view.config.window
    arrow = offscreen_arrow(point, window["width"], window["height"])
    if arrow is None:
        return
    (x, y), (ux, uy) = arrow
    size = ARROW_PIXELS
    tip = (x + ux * size, y + uy * size)
    back = (x - ux * size * .6, y - uy * size * .6)
    view.polygon([tip, (back[0] - uy * size * .8, back[1] + ux * size * .8),
                  (back[0] + uy * size * .8, back[1] - ux * size * .8)], view.ui_accent, opacity, filled=True)


def draw_course_markers(view, points, next_index, radii, elapsed_seconds, opacity):
    """`points`는 화면 좌표, `radii`는 (가로, 세로) 화면 반지름이다. 지난 지점은 그리지 않는다."""
    renderer, colors = view.renderer, view.config.colors
    accent = view.ui_accent
    radius_x, radius_y = radii
    remaining = points[next_index:]
    for first, second in zip(remaining, remaining[1:]):
        renderer.line(*first, *second, accent, opacity * LINK_OPACITY)
    for offset, center in enumerate(remaining):
        current = offset == 0
        alpha = opacity * (1 if current else LATER_OPACITY)
        ring = ellipse(center, radius_x, radius_y)
        if current:
            view.polygon(ring, accent, alpha * FILL_OPACITY, filled=True)
            phase = (elapsed_seconds / PULSE_SECONDS) % 1
            ratio = PULSE_MIN_RATIO + (1 - PULSE_MIN_RATIO) * phase
            view.polygon(ellipse(center, radius_x * ratio, radius_y * ratio), accent,
                         alpha * (1 - phase) * .8)
        view.polygon(ring, accent, alpha)
        label_bottom = center[1] - radius_y - LABEL_GAP_PIXELS
        if current:
            # 지면 고리만으로는 멀리서 읽기 어려워 세로 빛기둥과 마름모 표식을 세운다.
            x, y = center
            top = y - BEACON_HEIGHT_PIXELS
            for step in range(BEACON_SEGMENTS):
                lower = y - BEACON_HEIGHT_PIXELS * step / BEACON_SEGMENTS
                upper = y - BEACON_HEIGHT_PIXELS * (step + 1) / BEACON_SEGMENTS
                fade = 1 - step / BEACON_SEGMENTS
                view.polygon([(x - BEACON_HALF_WIDTH, upper), (x + BEACON_HALF_WIDTH, upper),
                              (x + BEACON_HALF_WIDTH, lower), (x - BEACON_HALF_WIDTH, lower)],
                             accent, alpha * BEACON_OPACITY * fade, filled=True)
            size = DIAMOND_PIXELS
            view.polygon([(x, top - size), (x + size, top), (x, top + size), (x - size, top)], accent, alpha,
                         filled=True)
            label_bottom = min(label_bottom, top - size - LABEL_GAP_PIXELS / 2)
            draw_offscreen_arrow(view, center, alpha)
        label = f"{next_index + offset + 1:02}"
        renderer.text(label, center[0], label_bottom - renderer.text_size(label, "hud_small")[1], "hud_small",
                      colors["text"] if current else accent, alpha, align="center")

