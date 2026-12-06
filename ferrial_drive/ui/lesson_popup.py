"""조작 데모 팝업과 연습 카드. 수업·재생 시간·해낸 동작·키 배정표를 받으며 게임 상태를 읽지 않는다.

데모 영상은 프레임을 격자로 모은 이미지 한 장(`<이름>.jpg`)과 정보(`<이름>.json`)다. 영상 파일이 없으면
설명과 키만 보인다. 정보의 `keys`는 프레임마다 눌린 동작이며 해당 키캡을 켠다.
"""

from dataclasses import dataclass
from pathlib import Path

from ferrial_drive.combat.key_bindings import MOVE_TOKENS
from ferrial_drive.json_io import read_json

from .components import Rect
from .lesson_motion import CARD_DELAYS, FULL, MODAL_DELAYS, ROW_STAGGER_SECONDS
from .slant_plate import ink, slab

# 마우스 왼쪽 버튼 그림의 가로·세로 비율 기준 크기
MOUSE_SIZE = (32, 44)
# 큰 팝업(캔버스 px): 영상 크기, 위쪽 위치, 제목 판 높이, 영상 아래 면 높이
VIDEO_SIZE, VIDEO_TOP, TITLE_HEIGHT, FOOT_HEIGHT = (960, 540), 232, 58, 168
SHADE_OPACITY, PANEL_OPACITY = 0.62, 0.94
KEY_HEIGHT, CARD_KEY_HEIGHT = 46, 30
CLUSTER_KEY_RATIO, CLUSTER_GAP = 0.76, 6
ROW_SPACING = 52
# 연습 카드: 영상 크기, 화면 오른쪽·위 여백, 머리 높이, 줄 간격. 영상은 원본 가운데를 확대해 보인다.
CARD_VIDEO_SIZE, CARD_MARGIN, CARD_HEAD, CARD_ROW_GAP = (400, 225), 24, 48, 14
CARD_CROP_RATIO = 0.8
CARD_LABEL_X, CHECK_SIZE = 112, (26, 16)


@dataclass(frozen=True)
class LessonClip:
    path: Path
    columns: int
    frame_width: int
    frame_height: int
    frames_per_second: float
    keys: tuple

    def frame(self, seconds):
        return int(seconds * self.frames_per_second) % len(self.keys)

    def source(self, index, crop=1.0):
        width, height = self.frame_width, self.frame_height
        inner_w, inner_h = round(width * crop), round(height * crop)
        return Rect(index % self.columns * width + (width - inner_w) // 2,
                    index // self.columns * height + (height - inner_h) // 2, inner_w, inner_h)


def load_clip(directory, name):
    image, info = Path(directory) / f"{name}.jpg", Path(directory) / f"{name}.json"
    if not (image.is_file() and info.is_file()):
        return None
    data = read_json(info)
    if data.get("version") != 1 or not data.get("keys"):
        raise ValueError(f"데모 영상 정보가 유효하지 않다: {info}")
    return LessonClip(image, data["columns"], *data["frame_size"], data["frames_per_second"],
                      tuple(frozenset(row) for row in data["keys"]))


def card_size(lesson, bindings):
    rows = sum(_binding_size(bindings.labels(row.action), CARD_KEY_HEIGHT)[1] + CARD_ROW_GAP for row in lesson.rows)
    return CARD_VIDEO_SIZE[0] + 16, CARD_HEAD + CARD_VIDEO_SIZE[1] + CARD_ROW_GAP + rows


def card_keep_out(view, lesson, bindings):
    """연습 카드가 차지하는 영역의 (왼쪽 x, 아래 y). 화면 밖 방향 표시가 피한다."""
    width, height = card_size(lesson, bindings)
    return view.config.window["width"] - CARD_MARGIN - width, CARD_MARGIN + height


def _binding_size(labels, height):
    if len(labels) == 4:
        small = round(height * CLUSTER_KEY_RATIO)
        return 3 * small + 2 * CLUSTER_GAP, 2 * small + CLUSTER_GAP
    return None, height


def _keycap(view, label, x, y, height, pressed, opacity):
    """키 하나를 그리고 폭을 반환한다. 누른 키는 강조색 면이다."""
    renderer, colors, accent = view.renderer, view.config.colors, view.ui_accent
    face = accent if pressed else colors["panel_surface"]
    if label == "LMB":
        width = round(height * MOUSE_SIZE[0] / MOUSE_SIZE[1])
        renderer.rect(Rect(x, y, width, height), colors["panel_surface"], opacity)
        if pressed:
            renderer.rect(Rect(x, y, width / 2, height * 0.45), accent, opacity)
        renderer.rect(Rect(x, y, width, height), accent, opacity, filled=False)
        renderer.line(x + width / 2, y, x + width / 2, y + height * 0.45, accent, opacity)
        renderer.line(x, y + height * 0.45, x + width, y + height * 0.45, accent, opacity)
        return width
    role = "objective_text" if height >= KEY_HEIGHT else "objective_label"
    text_width, text_height = renderer.text_size(label, role)
    width = max(height, text_width + round(height * 0.7))
    offset = 2 if pressed else 0
    renderer.rect(Rect(x, y + offset, width, height), face, opacity)
    renderer.rect(Rect(x, y + height + offset + 1, width, 3), accent, opacity * (0.45 if pressed else 0.75))
    renderer.text(label, x + width / 2, y + offset + (height - text_height) / 2, role,
                  ink(view) if pressed else colors["text"], opacity, align="center")
    return width


def _binding(view, bindings, action, pressed, x, y, height, opacity):
    """동작에 배정한 키를 그리고 (폭, 높이, 눌림)을 반환한다. 이동 네 키는 방향키 배열로 놓는다."""
    labels = bindings.labels(action)
    if len(labels) == 4:
        small = round(height * CLUSTER_KEY_RATIO)
        down = [token in pressed for token in MOVE_TOKENS]
        for (column, row), label, on in zip(((1, 0), (0, 1), (1, 1), (2, 1)), labels, down):
            _keycap(view, label, x + column * (small + CLUSTER_GAP), y + row * (small + CLUSTER_GAP), small, on,
                    opacity)
        return (*_binding_size(labels, height), any(down))
    on = action in pressed
    return _keycap(view, labels[0], x, y, height, on, opacity), height, on


def draw_lesson_modal(view, lesson, clip, seconds, bindings, confirm_label, opacity, reveal=FULL):
    renderer, colors, accent = view.renderer, view.config.colors, view.ui_accent
    window = view.config.window
    width, height = VIDEO_SIZE
    x, y = (window["width"] - width) / 2, VIDEO_TOP

    def part(name, side, extra_seconds=0.0):
        """요소의 (투명도, x 이동, y 이동). 등장·퇴장 진행을 요소 지연에 맞춰 읽는다."""
        alpha, dx, dy = reveal.part(MODAL_DELAYS[name] + extra_seconds, side)
        return opacity * alpha, dx, dy

    shade, _, _ = part("shade", None)
    renderer.rect(Rect(0, 0, window["width"], window["height"]), colors["background"], shade * SHADE_OPACITY)
    number = f"{lesson.number:02}"
    head, top = 92, y - 82
    title_width = renderer.text_size(lesson.title, "heading")[0] + 76
    number_height = renderer.text_size(number, "heading")[1]
    alpha, dx, dy = part("number", "left")
    slab(view, x - 6 + dx, top + dy, head, TITLE_HEIGHT, accent, alpha)
    renderer.text(number, x - 6 + dx + (head + TITLE_HEIGHT * 0.3) / 2, top + dy + (TITLE_HEIGHT - number_height) / 2,
                  "heading", ink(view), alpha, align="center")
    alpha, dx, dy = part("title", "left")
    slab(view, x + head - 1 + dx, top + dy, title_width, TITLE_HEIGHT, ink(view), alpha * PANEL_OPACITY)
    slab(view, x + head + title_width + 4 + dx, top + dy, 3, TITLE_HEIGHT, accent, alpha * 0.8)
    renderer.text(lesson.title, x + head + 36 + dx, top + dy + (TITLE_HEIGHT - number_height) / 2, "heading",
                  colors["text"], alpha)
    alpha, dx, dy = part("panel", "down")
    renderer.rect(Rect(x - 2 + dx, y - 14 + dy, width + 4, height + 14 + FOOT_HEIGHT), colors["background"],
                  alpha * PANEL_OPACITY)
    renderer.rect(Rect(x - 2 + dx, y - 14 + dy, width + 4, 1), accent, alpha * 0.6)
    alpha, dx, dy = part("video", "down")
    pressed = frozenset()
    video = Rect(x + dx, y + dy, width, height)
    if clip is None:
        renderer.rect(video, colors["panel"], alpha)
    else:
        index = clip.frame(seconds)
        pressed = clip.keys[index]
        renderer.image(clip.path, video, alpha, source_rect=clip.source(index), preserve_aspect=False)
        slab(view, x + dx, y + height + 6 + dy, width, 4, accent, alpha * 0.22)
        slab(view, x + dx, y + height + 6 + dy, max(6, width * (index + 1) / len(clip.keys)), 4, accent, alpha)
    alpha, dx, dy = part("description", "down")
    renderer.text(lesson.description, x + 22 + dx, y + height + 26 + dy, "objective_text", colors["text"], alpha)
    row_x, row_y = x + 22, y + height + 70
    cluster = 2 * round(KEY_HEIGHT * CLUSTER_KEY_RATIO) + CLUSTER_GAP
    for number_of_row, row in enumerate(lesson.rows):
        alpha, dx, dy = part("rows", "down", number_of_row * ROW_STAGGER_SECONDS)
        four = len(bindings.labels(row.action)) == 4
        # 모든 묶음의 아랫줄을 맞춘다.
        key_top = row_y if four else row_y + cluster - KEY_HEIGHT
        key_width, _, on = _binding(view, bindings, row.action, pressed, row_x + dx, key_top + dy, KEY_HEIGHT, alpha)
        middle = row_y + cluster - (round(KEY_HEIGHT * CLUSTER_KEY_RATIO) if four else KEY_HEIGHT) / 2
        label_width, label_height = renderer.text_size(row.text, "objective_text")
        renderer.text(row.text, row_x + dx + key_width + 12, middle + dy - label_height / 2, "objective_text",
                      colors["text"] if on else colors["muted"], alpha)
        row_x += key_width + 12 + label_width + ROW_SPACING
    alpha, dx, dy = part("button", "down")
    button_width = renderer.text_size(confirm_label, "objective_text")[0] + 72
    button_top = y + height + FOOT_HEIGHT + 14 + dy
    slab(view, x + width - button_width - 12 + dx, button_top, button_width, 40, accent, alpha)
    text_height = renderer.text_size(confirm_label, "objective_text")[1]
    renderer.text(confirm_label, x + width - button_width / 2 - 6 + dx, button_top + (40 - text_height) / 2,
                  "objective_text", ink(view), alpha, align="center")


def draw_practice_card(view, lesson, clip, seconds, practiced, bindings, reopen_label, opacity, reveal=FULL):
    renderer, colors, accent = view.renderer, view.config.colors, view.ui_accent
    width, height = card_size(lesson, bindings)
    x = view.config.window["width"] - CARD_MARGIN - width
    y = CARD_MARGIN
    video_width, video_height = CARD_VIDEO_SIZE

    def part(name, extra_seconds=0.0):
        alpha, dx, dy = reveal.part(CARD_DELAYS[name] + extra_seconds, "right")
        return opacity * alpha, dx, dy

    alpha, dx, dy = part("panel")
    renderer.rect(Rect(x + dx, y + dy, width, height), colors["background"], alpha * 0.9)
    renderer.rect(Rect(x + dx, y + dy, width, 1), accent, alpha * 0.7)
    title_height = renderer.text_size(lesson.title, "objective_text")[1]
    renderer.text(lesson.title, x + 12 + dx, y + dy + (CARD_HEAD - title_height) / 2, "objective_text", colors["text"],
                  alpha)
    hint_height = renderer.text_size(reopen_label, "objective_label")[1]
    renderer.text(reopen_label, x + width - 12 + dx, y + dy + (CARD_HEAD - hint_height) / 2, "objective_label",
                  colors["muted"], alpha, align="right")
    alpha, dx, dy = part("video")
    pressed = frozenset()
    video = Rect(x + 8 + dx, y + CARD_HEAD + dy, video_width, video_height)
    if clip is None:
        renderer.rect(video, colors["panel"], alpha)
    else:
        index = clip.frame(seconds)
        pressed = clip.keys[index]
        renderer.image(clip.path, video, alpha, source_rect=clip.source(index, CARD_CROP_RATIO),
                       preserve_aspect=False)
    row_y = y + CARD_HEAD + video_height + CARD_ROW_GAP
    for number_of_row, row in enumerate(lesson.rows):
        alpha, dx, dy = part("rows", number_of_row * ROW_STAGGER_SECONDS)
        _, row_height, _ = _binding(view, bindings, row.action, pressed, x + 12 + dx, row_y + dy, CARD_KEY_HEIGHT,
                                    alpha)
        middle = row_y + row_height / 2 + dy
        text_height = renderer.text_size(row.text, "objective_label")[1]
        renderer.text(row.text, x + CARD_LABEL_X + dx, middle - text_height / 2, "objective_label", colors["text"],
                      alpha)
        check_width, check_height = CHECK_SIZE
        slab(view, x + width - 44 + dx, middle - check_height / 2, check_width, check_height, accent,
             alpha * (1 if row.practice in practiced else 0.24))
        row_y += row_height + CARD_ROW_GAP
