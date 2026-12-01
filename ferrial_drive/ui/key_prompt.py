"""새로 쓸 수 있게 된 조작을 화면 가운데에 키 모양 아이콘과 함께 알리는 팝업. 게임 상태를 읽지 않는다.

항목은 (키 목록, 설명)이다. 키 이름 `LMB`는 마우스 왼쪽 버튼 그림으로, 나머지는 키캡으로 그린다.
시간은 실행부가 교전이 진행되는 동안에만 흘린다.
"""

from dataclasses import dataclass
from math import isfinite

from .components import Rect

SHOW_SECONDS = 4.5
FADE_SECONDS = 0.3
KEY_HEIGHT_PIXELS = 44
KEY_MIN_WIDTH_PIXELS = 44
KEY_PADDING_PIXELS = 14
KEY_GAP_PIXELS = 8
ROW_GAP_PIXELS = 16
LABEL_GAP_PIXELS = 22
PANEL_PADDING_PIXELS = 28
TITLE_GAP_PIXELS = 18
MOUSE_SIZE = (32, 44)
# 화면 위쪽 가운데(세로 비율). 화면 중앙의 기체와 아래 대화창을 가리지 않는다.
CENTER_Y_RATIO = 0.22
PANEL_OPACITY = 0.82
KEY_FILL_OPACITY = 0.9


@dataclass(frozen=True)
class KeyPrompt:
    title: str
    rows: tuple  # ((키, ...), 설명)


class KeyPrompts:
    """대기열의 팝업을 하나씩 보여 준다."""

    def __init__(self, *, show_seconds=SHOW_SECONDS):
        self.show_seconds = show_seconds
        self.queue = []
        self.elapsed_seconds = 0.0

    @property
    def current(self):
        return self.queue[0] if self.queue else None

    def push(self, prompt):
        self.queue.append(prompt)

    def clear(self):
        self.queue.clear()
        self.elapsed_seconds = 0.0

    def update(self, seconds):
        if not isfinite(seconds) or seconds < 0:
            raise ValueError("경과 시간은 0 이상의 유한한 초다.")
        if not self.queue:
            return
        self.elapsed_seconds += seconds
        if self.elapsed_seconds >= self.show_seconds:
            self.queue.pop(0)
            self.elapsed_seconds = 0.0

    @property
    def opacity(self):
        if not self.queue:
            return 0.0
        t = self.elapsed_seconds
        return max(0.0, min(1.0, t / FADE_SECONDS, (self.show_seconds - t) / FADE_SECONDS))


def key_width(renderer, key):
    if key == "LMB":
        return MOUSE_SIZE[0]
    return max(KEY_MIN_WIDTH_PIXELS, renderer.text_size(key, "objective_text")[0] + KEY_PADDING_PIXELS * 2)


def draw_key(view, key, x, y, opacity):
    """키 하나를 (x, y) 왼쪽 위부터 그리고 폭을 반환한다."""
    renderer, colors, accent = view.renderer, view.config.colors, view.ui_accent
    if key == "LMB":
        width, height = MOUSE_SIZE
        top = y + (KEY_HEIGHT_PIXELS - height) / 2
        renderer.rect(Rect(x, top, width, height), colors["panel_surface"], opacity * KEY_FILL_OPACITY)
        renderer.rect(Rect(x, top, width / 2, height * .45), accent, opacity)
        outline = [(x, top), (x + width, top), (x + width, top + height), (x, top + height)]
        view.stroke(outline + outline[:1], colors["text"], opacity, 2)
        view.stroke([(x + width / 2, top), (x + width / 2, top + height * .45)], colors["text"], opacity, 2)
        view.stroke([(x, top + height * .45), (x + width, top + height * .45)], colors["text"], opacity, 2)
        return width
    width = key_width(renderer, key)
    renderer.rect(Rect(x, y, width, KEY_HEIGHT_PIXELS), colors["panel_surface"], opacity * KEY_FILL_OPACITY)
    # 키캡 아래 두께를 강조색 띠로 보인다.
    renderer.rect(Rect(x, y + KEY_HEIGHT_PIXELS - 5, width, 5), accent, opacity * .8)
    outline = [(x, y), (x + width, y), (x + width, y + KEY_HEIGHT_PIXELS), (x, y + KEY_HEIGHT_PIXELS)]
    view.stroke(outline + outline[:1], colors["text"], opacity, 2)
    text_height = renderer.text_size(key, "objective_text")[1]
    renderer.text(key, x + width / 2, y + (KEY_HEIGHT_PIXELS - 5 - text_height) / 2, "objective_text",
                  colors["text"], opacity, align="center")
    return width


def draw_key_prompt(view, prompt, opacity):
    if prompt is None or opacity <= 0:
        return
    renderer, colors = view.renderer, view.config.colors
    keys_widths = [sum(key_width(renderer, key) for key in keys) + KEY_GAP_PIXELS * (len(keys) - 1)
                   for keys, _ in prompt.rows]
    keys_column = max(keys_widths)
    label_column = max(renderer.text_size(text, "objective_text")[0] for _, text in prompt.rows)
    title_height = renderer.text_size(prompt.title, "heading")[1]
    width = max(keys_column + LABEL_GAP_PIXELS + label_column, renderer.text_size(prompt.title, "heading")[0])
    width += PANEL_PADDING_PIXELS * 2
    height = (PANEL_PADDING_PIXELS * 2 + title_height + TITLE_GAP_PIXELS
              + len(prompt.rows) * KEY_HEIGHT_PIXELS + (len(prompt.rows) - 1) * ROW_GAP_PIXELS)
    window = view.config.window
    left = (window["width"] - width) / 2
    top = window["height"] * CENTER_Y_RATIO - height / 2
    fill = colors[view.config.data["popup_style"]["fill_color_role"]]
    renderer.rect(Rect(left, top, width, height), fill, opacity * PANEL_OPACITY)
    renderer.rect(Rect(left, top, width, 3), view.ui_accent, opacity)
    renderer.text(prompt.title, left + width / 2, top + PANEL_PADDING_PIXELS, "heading", view.ui_accent, opacity,
                  align="center")
    y = top + PANEL_PADDING_PIXELS + title_height + TITLE_GAP_PIXELS
    keys_left = left + PANEL_PADDING_PIXELS
    for (keys, text), row_width in zip(prompt.rows, keys_widths):
        # 키 묶음은 키 열의 오른쪽에 맞춘다.
        x = keys_left + keys_column - row_width
        for key in keys:
            x += draw_key(view, key, x, y, opacity) + KEY_GAP_PIXELS
        text_height = renderer.text_size(text, "objective_text")[1]
        renderer.text(text, keys_left + keys_column + LABEL_GAP_PIXELS, y + (KEY_HEIGHT_PIXELS - text_height) / 2,
                      "objective_text", colors["text"], opacity)
        y += KEY_HEIGHT_PIXELS + ROW_GAP_PIXELS
