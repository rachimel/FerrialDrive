"""씬 점프 전에 현재 씬의 요약을 보여 주는 팝업의 배치와 표시."""

from ferrial_drive.ui.components import Button, Rect


PANEL = Rect(410, 190, 1100, 700)
HEADER_HEIGHT_PIXELS = 88
BODY_X_PIXELS = PANEL.x + 80
BODY_WIDTH_PIXELS = PANEL.width - 160
TITLE_ROLE = "jump_title"
FONT_SIZES = {TITLE_ROLE: 66}
FONT_FILES = {TITLE_ROLE: "SUITE-Bold.otf"}
# 헤더 아래와 구분선 사이에서 제목 글자가 세로 중앙에 오는 위치
TITLE_TOP_PIXELS = PANEL.y + 110
DIVIDER_TOP_PIXELS = PANEL.y + 214
BODY_TOP_PIXELS = PANEL.y + 250
BODY_LINE_PIXELS = 48
PARAGRAPH_GAP_PIXELS = 18
BUTTON_TOP_PIXELS = PANEL.y + PANEL.height - 112
CANCEL_BUTTON = Rect(PANEL.x + 220, BUTTON_TOP_PIXELS, 300, 68)
CONFIRM_BUTTON = Rect(PANEL.x + PANEL.width - 520, BUTTON_TOP_PIXELS, 300, 68)
DIM_OPACITY = 0.68
PANEL_COLOR, HEADER_COLOR, EDGE_COLOR = "#17222C", "#22323F", "#4A6070"
CANCEL_COLOR, CONFIRM_COLOR = "#2B3946", "#3D6A85"
TITLE_COLOR, BODY_COLOR, NOTE_COLOR = "#FFFFFF", "#DCE3EA", "#9FB0BF"


def jump_buttons(label):
    """label(ko, en)은 현재 언어의 문구를 고른다."""
    return [Button("close", "close", label("취소", "Cancel"), CANCEL_BUTTON),
            Button("jump_confirm", "jump_confirm", label("점프", "Jump"), CONFIRM_BUTTON)]


def draw_jump_panel(renderer, summary, label, wrap):
    """장면 위를 어둡게 덮고 요약을 그린다. 버튼 글자는 호출자가 그 위에 그린다."""
    renderer.rect(Rect(0, 0, 1920, 1080), "#000000", DIM_OPACITY)
    renderer.rect(PANEL, PANEL_COLOR)
    renderer.rect(Rect(PANEL.x, PANEL.y, PANEL.width, HEADER_HEIGHT_PIXELS), HEADER_COLOR)
    renderer.rect(PANEL, EDGE_COLOR, filled=False)
    center_x = PANEL.x + PANEL.width / 2
    renderer.text(label("씬 요약", "Scene Summary"), center_x, PANEL.y + 26, "small", TITLE_COLOR, align="center")
    if summary is None:
        renderer.text(label("이 씬에는 요약이 없다.", "No summary for this scene."),
                      center_x, BODY_TOP_PIXELS, "small", NOTE_COLOR, align="center")
    else:
        renderer.text(summary.title, center_x, TITLE_TOP_PIXELS, TITLE_ROLE, TITLE_COLOR,
                      align="center", max_width=BODY_WIDTH_PIXELS)
        renderer.rect(Rect(BODY_X_PIXELS, DIVIDER_TOP_PIXELS, BODY_WIDTH_PIXELS, 2), EDGE_COLOR)
        y = BODY_TOP_PIXELS
        for paragraph in summary.text.split("\n"):
            for line in wrap(paragraph, BODY_WIDTH_PIXELS, "small"):
                renderer.text(line, BODY_X_PIXELS, y, "small", BODY_COLOR)
                y += BODY_LINE_PIXELS
            y += PARAGRAPH_GAP_PIXELS
    renderer.text(label("점프하면 이 씬의 남은 부분을 건너뛴다.", "Jumping skips the rest of this scene."),
                  center_x, BUTTON_TOP_PIXELS - 52, "small", NOTE_COLOR, align="center")
    renderer.rect(CANCEL_BUTTON, CANCEL_COLOR)
    renderer.rect(CONFIRM_BUTTON, CONFIRM_COLOR)
