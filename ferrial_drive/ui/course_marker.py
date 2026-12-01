"""훈련 코스 지점 마커. 위치·반지름은 호출자가 화면 좌표로 준다. 게임 상태를 읽지 않는다.

큰 고리·원반·빛기둥은 렌더러의 `effect_shape`(로딩에서 준비한 부드러운 도형 텍스처)를 늘여 한 번에 그린다.
선분·다각형으로 고리를 그리지 않는다([그래픽스 가이드라인](../../docs/graphics_guidelines.md)).
"""

from math import atan2, cos, degrees, hypot, sin, tau

# 바닥 표시: 넓은 빛·바닥면·안쪽 고리의 크기 비율과 불투명도
GLOW_SCALE, GLOW_OPACITY = 1.8, 0.08
FLOOR_OPACITY = 0.16
INNER_RING_SCALE, INNER_RING_OPACITY = 0.55, 0.35
CORE_RING_SCALE, CORE_RING_OPACITY = 0.97, 0.35  # 고리 안쪽의 흰 심
# 밖으로 퍼지는 맥동 고리: 주기(초), 마지막 크기 비율, 불투명도
PULSE_SECONDS, PULSE_END_SCALE, PULSE_OPACITY = 1.4, 1.6, 0.55
# 고리 위를 도는 눈금: 개수, 회전 속도(도/초), 길이(가로 반지름 비율), 두께(px)
TICK_COUNT, TICK_DEGREES_PER_SECOND, TICK_LENGTH_RATIO, TICK_THICKNESS = 4, 40, 0.24, 4
# 빛기둥: 높이·폭(px), 바깥 번짐과 심의 불투명도
BEAM_HEIGHT_PIXELS, BEAM_WIDTH_PIXELS, BEAM_CORE_PIXELS = 240, 26, 5
BEAM_GLOW_OPACITY, BEAM_CORE_OPACITY = 0.30, 0.75
# 기둥 위 마름모 표식: 반지름(px), 위아래 흔들림 폭(px)·속도(rad/s), 뒤 번짐 지름(px)
EMBLEM_PIXELS, EMBLEM_BOB_PIXELS, EMBLEM_BOB_SPEED, EMBLEM_GLOW_PIXELS = 9, 6, 2.4, 44
LABEL_GAP_PIXELS = 8
# 아직 차례가 아닌 지점과 경로 점선
LATER_SCALE, LATER_OPACITY = 0.7, 0.45
PATH_DOT_SPACING, PATH_DOT_PIXELS, PATH_OPACITY, PATH_FLOW_SPEED = 22, 5, 0.5, 30
# 지점에 닿을 때의 섬광: 수명(초), 마지막 크기 비율
REACH_FLASH_SECONDS, REACH_FLASH_SCALE = 0.55, 2.2
# 다음 지점이 화면 밖이면 화면 가장자리 여백 안쪽에 방향 화살표를 둔다(px).
EDGE_MARGIN_PIXELS = 72
ARROW_PIXELS = 20
ARROW_GLOW_PIXELS = 56
WHITE = "#FFFFFF"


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


def _chevron(view, x, y, ux, uy, size, color, opacity):
    """꼬리가 파인 화살촉. 끝점에서 부채꼴로 채우므로 오목한 꼬리도 그대로 그려진다."""
    tip = (x + ux * size, y + uy * size)
    back = (x - ux * size * .7, y - uy * size * .7)
    notch = (x - ux * size * .2, y - uy * size * .2)
    view.polygon([tip, (back[0] - uy * size * .75, back[1] + ux * size * .75), notch,
                  (back[0] + uy * size * .75, back[1] - ux * size * .75)], color, opacity, filled=True)


def draw_offscreen_arrow(view, point, opacity, elapsed_seconds=0.0, distance_m=None):
    window = view.config.window
    arrow = offscreen_arrow(point, window["width"], window["height"])
    if arrow is None:
        return
    renderer, accent = view.renderer, view.ui_accent
    (x, y), (ux, uy) = arrow
    # 가리키는 쪽으로 살짝 밀었다 돌아오며 눈길을 끈다.
    push = 4 * (1 + sin(elapsed_seconds * 5)) / 2
    x, y = x + ux * push, y + uy * push
    renderer.effect_shape("disc", x, y, ARROW_GLOW_PIXELS, ARROW_GLOW_PIXELS, accent, opacity * .35)
    _chevron(view, x, y, ux, uy, ARROW_PIXELS, accent, opacity)
    _chevron(view, x + ux * 2, y + uy * 2, ux, uy, ARROW_PIXELS * .5, WHITE, opacity * .85)
    if distance_m is not None:
        text = f"{distance_m:.0f} m"
        renderer.text(text, x - ux * 46, y - uy * 46 - renderer.text_size(text, "hud_small")[1] / 2, "hud_small",
                      WHITE, opacity, align="center")


def _ellipse_ring(renderer, center, radii, scale, color, opacity):
    renderer.effect_shape("ring", *center, 2 * radii[0] * scale, 2 * radii[1] * scale, color, opacity)


def _draw_path(renderer, points, accent, opacity, elapsed_seconds):
    """다음 지점부터 이어지는 점선. 점이 진행 방향으로 흐른다."""
    flow = (elapsed_seconds * PATH_FLOW_SPEED) % PATH_DOT_SPACING
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        length = hypot(bx - ax, by - ay)
        if length <= 0:
            continue
        distance = flow
        while distance < length:
            ratio = distance / length
            # 양 끝은 고리와 겹치므로 옅게 한다.
            fade = min(1, distance / 60, (length - distance) / 60)
            renderer.effect_shape("disc", ax + (bx - ax) * ratio, ay + (by - ay) * ratio,
                                  PATH_DOT_PIXELS, PATH_DOT_PIXELS, accent, opacity * PATH_OPACITY * fade)
            distance += PATH_DOT_SPACING


def _draw_current(view, center, radii, elapsed_seconds, alpha, label):
    renderer, accent = view.renderer, view.ui_accent
    x, y = center
    radius_x, radius_y = radii
    renderer.effect_shape("disc", x, y, 2 * radius_x * GLOW_SCALE, 2 * radius_y * GLOW_SCALE, accent,
                          alpha * GLOW_OPACITY)
    renderer.effect_shape("disc", x, y, 2 * radius_x, 2 * radius_y, accent, alpha * FLOOR_OPACITY)
    phase = (elapsed_seconds / PULSE_SECONDS) % 1
    _ellipse_ring(renderer, center, radii, 1 + (PULSE_END_SCALE - 1) * phase, accent,
                  alpha * PULSE_OPACITY * (1 - phase) ** 2)
    _ellipse_ring(renderer, center, radii, INNER_RING_SCALE, accent, alpha * INNER_RING_OPACITY)
    _ellipse_ring(renderer, center, radii, 1, accent, alpha)
    _ellipse_ring(renderer, center, radii, CORE_RING_SCALE, WHITE, alpha * CORE_RING_OPACITY)
    # 고리를 따라 도는 눈금. 바닥 원의 접선 방향으로 눕힌다.
    start = tau * elapsed_seconds * TICK_DEGREES_PER_SECOND / 360
    for index in range(TICK_COUNT):
        angle = start + tau * index / TICK_COUNT
        tx, ty = x + cos(angle) * radius_x * 1.12, y + sin(angle) * radius_y * 1.12
        heading = degrees(atan2(cos(angle) * radius_y, -sin(angle) * radius_x))
        renderer.effect_shape("streak", tx, ty, radius_x * TICK_LENGTH_RATIO, TICK_THICKNESS, WHITE,
                              alpha * .85, heading)
    # 멀리서도 읽히는 빛기둥과 떠 있는 표식
    beam_middle = y - BEAM_HEIGHT_PIXELS / 2
    renderer.effect_shape("streak", x, beam_middle, BEAM_HEIGHT_PIXELS, BEAM_WIDTH_PIXELS, accent,
                          alpha * BEAM_GLOW_OPACITY, 90)
    renderer.effect_shape("streak", x, beam_middle, BEAM_HEIGHT_PIXELS * .92, BEAM_CORE_PIXELS, WHITE,
                          alpha * BEAM_CORE_OPACITY, 90)
    top = y - BEAM_HEIGHT_PIXELS - EMBLEM_PIXELS + sin(elapsed_seconds * EMBLEM_BOB_SPEED) * EMBLEM_BOB_PIXELS
    renderer.effect_shape("disc", x, top, EMBLEM_GLOW_PIXELS, EMBLEM_GLOW_PIXELS, accent, alpha * .45)
    size = EMBLEM_PIXELS
    diamond = [(x, top - size * 1.3), (x + size, top), (x, top + size * 1.3), (x - size, top)]
    view.polygon(diamond, accent, alpha, filled=True)
    view.polygon([(px * .5 + x * .5, py * .5 + top * .5) for px, py in diamond], WHITE, alpha, filled=True)
    text_height = renderer.text_size(label, "hud_small")[1]
    renderer.text(label, x, top - size * 1.3 - LABEL_GAP_PIXELS - text_height, "hud_small", WHITE, alpha,
                  align="center")


def draw_course_markers(view, points, next_index, radii, elapsed_seconds, opacity, *, distance_m=None):
    """`points`는 화면 좌표, `radii`는 (가로, 세로) 화면 반지름이다. 지난 지점은 그리지 않는다."""
    renderer, accent = view.renderer, view.ui_accent
    remaining = points[next_index:]
    if not remaining:
        return
    _draw_path(renderer, remaining, accent, opacity, elapsed_seconds)
    for offset in range(len(remaining) - 1, 0, -1):
        # 뒤 지점부터 그려 다음 지점이 위에 온다.
        center = remaining[offset]
        _ellipse_ring(renderer, center, radii, LATER_SCALE, accent, opacity * LATER_OPACITY)
        renderer.effect_shape("disc", *center, 2 * radii[0] * LATER_SCALE, 2 * radii[1] * LATER_SCALE, accent,
                              opacity * LATER_OPACITY * .25)
        label = f"{next_index + offset + 1:02}"
        renderer.text(label, center[0], center[1] - radii[1] * LATER_SCALE - LABEL_GAP_PIXELS
                      - renderer.text_size(label, "hud_small")[1], "hud_small", accent, opacity * LATER_OPACITY,
                      align="center")
    _draw_current(view, remaining[0], radii, elapsed_seconds, opacity, f"{next_index + 1:02}")
    draw_offscreen_arrow(view, remaining[0], opacity, elapsed_seconds, distance_m)


def draw_reach_flash(view, center, radii, age_seconds, opacity):
    """지점에 닿은 뒤 `age_seconds`가 지난 섬광. 고리가 밖으로 퍼지며 사라진다."""
    if not 0 <= age_seconds < REACH_FLASH_SECONDS:
        return
    progress = age_seconds / REACH_FLASH_SECONDS
    fade = (1 - progress) ** 2
    renderer = view.renderer
    renderer.effect_shape("disc", *center, 2 * radii[0] * (1 + progress), 2 * radii[1] * (1 + progress),
                          WHITE, opacity * .35 * fade)
    _ellipse_ring(renderer, center, radii, 1 + (REACH_FLASH_SCALE - 1) * progress, view.ui_accent, opacity * fade)
    _ellipse_ring(renderer, center, radii, 1 + (REACH_FLASH_SCALE - 1) * progress * .7, WHITE, opacity * .6 * fade)
