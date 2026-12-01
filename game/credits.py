"""타이틀 크레딧의 문안과 롤 위치. 그리기는 실행부의 렌더러가 한다.

문안은 `credits.json`에 두고, 이 모듈은 언어별 줄 배치와 스크롤 위치만 계산한다.
"""

from math import isfinite
from pathlib import Path

from ferrial_drive.json_io import read_json

CREDITS_PATH = Path(__file__).with_name("credits.json")

# 줄 종류별 (글꼴 역할, 줄 높이 px, 색)
LINE_STYLES = {
    "title": ("title_menu", 72, "#FFFFFF"),
    "section": ("heading", 48, "#8FD3FF"),
    "name": ("settings_option", 34, "#FFFFFF"),
    "note": ("title_version", 30, "#A9B3BA"),
}
TITLE_TEXT = {"ko": "크레딧", "en": "CREDIT"}
SECTION_GAP_PIXELS = 44
# 화면 위·아래 가장자리에서 글자가 서서히 사라지는 폭
EDGE_FADE_PIXELS = 140
# 마지막 줄이 화면을 벗어난 뒤 다시 처음 줄이 올라오기까지의 빈 구간
LOOP_GAP_PIXELS = 160


def localized(value, language):
    """문자열은 그대로, 언어별 사전은 해당 언어(없으면 영어)를 고른다."""
    if value is None or isinstance(value, str):
        return value
    return value.get(language) or value.get("en")


def credit_lines(data, language):
    """(종류, 문안, 위쪽 y) 목록과 전체 높이."""
    rows = [("title", localized(TITLE_TEXT, language))]
    for section in data["sections"]:
        rows.append(("gap", None))
        rows.append(("section", localized(section["title"], language)))
        for entry in section["entries"]:
            # SUITE에는 em dash 글리프가 없어 세로 막대로 구분한다.
            name = entry["name"] if not entry.get("by") else f"{entry['name']}  |  {entry['by']}"
            rows.append(("name", name))
            note = localized(entry.get("note"), language)
            if note:
                rows.append(("note", note))
    lines, y = [], 0
    for kind, text in rows:
        if kind == "gap":
            y += SECTION_GAP_PIXELS
            continue
        lines.append((kind, text, y))
        y += LINE_STYLES[kind][1]
    return lines, y


class CreditRoll:
    def __init__(self, path=CREDITS_PATH):
        self.data = read_json(path)
        if self.data.get("version") != 1 or not self.data.get("sections"):
            raise ValueError("크레딧 문안 판본이 다르거나 항목이 없다.")
        self.speed = self.data["scroll_pixels_per_second"]
        if not (isfinite(self.speed) and self.speed > 0):
            raise ValueError("크레딧 스크롤 속도는 양수여야 한다.")
        for section in self.data["sections"]:
            if not section.get("entries") or not all(entry.get("name") for entry in section["entries"]):
                raise ValueError("크레딧 구역에는 이름 있는 항목이 하나 이상 필요하다.")
        self.offset_pixels = 0.0
        self._layouts = {}

    def reset(self):
        self.offset_pixels = 0.0

    def update(self, seconds):
        self.offset_pixels += self.speed * seconds

    def scroll(self, pixels):
        """휠로 앞뒤로 옮긴다. 처음보다 앞으로는 가지 않는다."""
        self.offset_pixels = max(0.0, self.offset_pixels + pixels)

    def layout(self, language):
        if language not in self._layouts:
            self._layouts[language] = credit_lines(self.data, language)
        return self._layouts[language]

    def visible_lines(self, language, height):
        """화면에 걸치는 줄의 (종류, 문안, 화면 y, 불투명도). 화면 아래에서 올라와 끝나면 반복한다."""
        lines, total = self.layout(language)
        cycle = total + height + LOOP_GAP_PIXELS
        shift = height - self.offset_pixels % cycle
        result = []
        for kind, text, y in lines:
            top = y + shift
            line_height = LINE_STYLES[kind][1]
            if top + line_height < 0 or top > height:
                continue
            middle = top + line_height / 2
            opacity = max(0.0, min(1.0, middle / EDGE_FADE_PIXELS, (height - middle) / EDGE_FADE_PIXELS))
            if opacity > 0:
                result.append((kind, text, top, opacity))
        return result

    def draw(self, renderer, width, height, language):
        for kind, text, top, opacity in self.visible_lines(language, height):
            role, _, color = LINE_STYLES[kind]
            renderer.text(text, width / 2, top, role, color, opacity, align="center")
