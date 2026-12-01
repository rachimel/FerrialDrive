"""미니맵 아래의 직사각형 목표 패널. 목표 문구와 남은 거리만 받으며 게임 상태를 읽지 않는다."""

from .components import Rect

PANEL_SIZE = (330, 72)
# 미니맵 패널 아래의 MAP 글자를 지난 간격
GAP_PIXELS = 78
PADDING_PIXELS = 16
BAR_WIDTH_PIXELS = 3
# 패널 아래 알림과 패널 사이의 간격
NOTICE_GAP_PIXELS = 12


def panel_rect(minimap, map_scale):
    """미니맵 설정 사각형 (x, y, 폭, 높이)과 표시 배율에서 패널 위치를 정한다."""
    x, y, _, height = minimap
    return Rect(x, round(y + height * map_scale + GAP_PIXELS), *PANEL_SIZE)


def draw_panel_notice(view, text, opacity):
    """목표 패널 바로 아래의 한 줄 알림(예: 체크포인트 저장됨)."""
    rect = panel_rect(view.layout["minimap"], view.style["map_scale"])
    view.renderer.text(text, rect.x + PADDING_PIXELS, rect.y + rect.height + NOTICE_GAP_PIXELS, "objective_label",
                       view.ui_accent, opacity)


def draw_objective_panel(view, text, distance_m, opacity):
    """`distance_m`이 None이면 거리를 표시하지 않는다."""
    renderer, colors = view.renderer, view.config.colors
    rect = panel_rect(view.layout["minimap"], view.style["map_scale"])
    fill = colors[view.config.data["popup_style"]["fill_color_role"]]
    # 면의 투명도는 미니맵 패널의 설정을 따른다.
    renderer.rect(rect, fill, opacity * view.style["panel_scanlines"]["minimap"]["surface_opacity"])
    renderer.rect(Rect(rect.x, rect.y, BAR_WIDTH_PIXELS, rect.height), view.ui_accent, opacity)
    left, right = rect.x + PADDING_PIXELS, rect.x + rect.width - PADDING_PIXELS
    renderer.text("OBJECTIVE", left, rect.y + 10, "objective_label", view.ui_accent, opacity)
    if distance_m is not None:
        renderer.text(f"{distance_m:.0f} m", right, rect.y + 8, "objective_distance", colors["muted"], opacity,
                      align="right", dynamic=True)
    renderer.text(text, left, rect.y + 35, "objective_text", colors["text"], opacity,
                  max_width=rect.width - PADDING_PIXELS * 2)
