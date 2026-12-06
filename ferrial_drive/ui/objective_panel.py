"""미니맵 아래의 한 줄 목표 패널. 목표 문구와 표시 값만 받으며 게임 상태를 읽지 않는다.

왼쪽 어두운 판은 목표 문구, 그 오른쪽 강조색 판은 남은 거리나 남은 적 수다. 아래 받침선은 코스 목표에서는
지점 수만큼의 진행 칸, 격파 목표에서는 남은 비율의 연속 게이지다.
"""

from .components import Rect
from .slant_plate import draw_value, ink, slab, value_width

# 판 높이와 기본 폭(px). 폭은 문구 길이에 따라 달라진다.
PANEL_SIZE = (330, 40)
# 미니맵 아래 간격, 미니맵을 숨겼을 때의 위쪽 간격(px)
GAP_PIXELS, HIDDEN_MINIMAP_GAP_PIXELS = 14, 8
# 강조 판의 최소 폭, 값이 없을 때의 폭, 값 좌우 여백, 두 판 사이 간격(px)
HEAD_MIN_PIXELS, HEAD_EMPTY_PIXELS, HEAD_PADDING_PIXELS, PLATE_GAP_PIXELS = 92, 14, 34, 5
# 문구 판의 좌우 합계 여백, 문구의 왼쪽 여백, 문구 최대 폭(px)
BODY_PADDING_PIXELS, TEXT_INSET_PIXELS, TEXT_MAX_PIXELS = 46, 25, 520
LEAN_PIXELS = 13
# 판 윗선·오른쪽 마감 조각
TOP_LINE_OPACITY, END_PIECE_PIXELS, END_PIECE_OPACITY = 0.55, 3, 0.8
BODY_OPACITY = 0.9
# 받침선: 판과의 간격, 두께(px), 코스 칸 사이 간격(px)
BASE_GAP_PIXELS, BASE_PIXELS, CELL_GAP_PIXELS = 4, 5, 4
PLAIN_BASE_PIXELS, PLAIN_BASE_OPACITY = 2, 0.7
DONE_OPACITY, LATER_OPACITY, GAUGE_TRACK_OPACITY = 0.85, 0.5, 0.22
# 코스 지점 번호 `01/03`의 문구 뒤 간격(px)
COUNT_GAP_PIXELS, COUNT_PADDING_PIXELS = 18, 30
NOTICE_GAP_PIXELS, NOTICE_INSET_PIXELS = 12, 16


def panel_rect(minimap, map_scale, minimap_shown=True):
    """미니맵 설정 사각형 (x, y, 폭, 높이)과 표시 배율에서 패널 위치를 정한다."""
    x, y, _, height = minimap
    top = round(y + height * map_scale + GAP_PIXELS) if minimap_shown else y + HIDDEN_MINIMAP_GAP_PIXELS
    return Rect(x, top, *PANEL_SIZE)


def view_panel_rect(view):
    return panel_rect(view.layout["minimap"], view.style["map_scale"], view.shows("minimap"))


def draw_panel_notice(view, text, opacity):
    """목표 패널 바로 아래의 한 줄 알림(예: 체크포인트 저장됨)."""
    rect = view_panel_rect(view)
    view.renderer.text(text, rect.x + NOTICE_INSET_PIXELS,
                       rect.y + rect.height + BASE_GAP_PIXELS + BASE_PIXELS + NOTICE_GAP_PIXELS, "objective_label",
                       view.ui_accent, opacity)


def draw_objective_panel(view, text, distance_m, opacity, *, course=None, remaining=None):
    """`distance_m`이 None이면 거리를 표시하지 않는다.

    `course`는 (다음 지점 번호, 전체 지점 수), `remaining`은 (남은 적 수, 전체 적 수, 단위 문구)다.
    """
    renderer, colors, accent = view.renderer, view.config.colors, view.ui_accent
    rect = view_panel_rect(view)
    x, y, height = rect.x, rect.y, rect.height
    value, unit = "", "m"
    if remaining is not None:
        value, unit = str(remaining[0]), remaining[2]
    elif distance_m is not None:
        value = f"{distance_m:.0f}"
    head = max(HEAD_MIN_PIXELS, value_width(view, value, unit) + HEAD_PADDING_PIXELS) if value else HEAD_EMPTY_PIXELS
    text_width = min(TEXT_MAX_PIXELS, renderer.text_size(text, "objective_text")[0])
    count = "" if course is None else f"{course[0] + 1:02}/{course[1]:02}"
    count_width = renderer.text_size(count, "v2_weapon_name")[0] + COUNT_PADDING_PIXELS if count else 0
    body = text_width + count_width + BODY_PADDING_PIXELS

    slab(view, x, y, END_PIECE_PIXELS, height, accent, opacity * END_PIECE_OPACITY, LEAN_PIXELS)
    left = x + END_PIECE_PIXELS + PLATE_GAP_PIXELS - 1
    slab(view, left, y, body, height, ink(view), opacity * BODY_OPACITY, LEAN_PIXELS)
    view.polygon(((left + LEAN_PIXELS, y), (left + body + LEAN_PIXELS, y),
                  (left + body + LEAN_PIXELS, y + 1), (left + LEAN_PIXELS, y + 1)),
                 accent, opacity * TOP_LINE_OPACITY, filled=True)
    head_x = left + body + PLATE_GAP_PIXELS
    slab(view, head_x, y, head, height, accent, opacity, LEAN_PIXELS)
    if value:
        draw_value(view, value, unit, head_x + LEAN_PIXELS / 2 + (head - value_width(view, value, unit)) / 2,
                   y + height - 8, ink(view), opacity)
    text_height = renderer.text_size(text, "objective_text")[1]
    renderer.text(text, left + TEXT_INSET_PIXELS, y + (height - text_height) / 2, "objective_text", colors["text"],
                  opacity, max_width=TEXT_MAX_PIXELS)
    if count:
        count_height = renderer.text_size(count, "v2_weapon_name")[1]
        renderer.text(count, left + TEXT_INSET_PIXELS + text_width + COUNT_GAP_PIXELS,
                      y + (height - count_height) / 2, "v2_weapon_name", colors["muted"], opacity)
    _draw_base(view, x - 2, y + height + BASE_GAP_PIXELS, head + body + PLATE_GAP_PIXELS + 8, opacity,
               course, remaining)


def _draw_base(view, x, y, width, opacity, course, remaining):
    accent = view.ui_accent
    if remaining is not None:
        left, total = remaining[:2]
        slab(view, x, y, width, BASE_PIXELS, accent, opacity * GAUGE_TRACK_OPACITY)
        if left > 0:
            slab(view, x, y, width * left / total, BASE_PIXELS, accent, opacity)
        return
    if course is None:
        slab(view, x + 1, y, width, PLAIN_BASE_PIXELS, accent, opacity * PLAIN_BASE_OPACITY)
        return
    current, total = course
    cell = (width - CELL_GAP_PIXELS * (total - 1)) / total
    for index in range(total):
        if index == current:
            color, alpha, thickness = view.config.colors["text"], 1, BASE_PIXELS
        else:
            color = accent
            alpha, thickness = ((DONE_OPACITY, BASE_PIXELS) if index < current
                                else (LATER_OPACITY, BASE_PIXELS - 1))
        slab(view, x + index * (cell + CELL_GAP_PIXELS), y, cell, thickness, color, opacity * alpha)
