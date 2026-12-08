"""ADV 제목 카드(시간·장소·구획 자막)의 타이핑·퇴장 상태와 표시."""

from dataclasses import dataclass

from ferrial_drive.animation import smooth_step
from ferrial_drive.ui.components import Rect


START_DELAY_SECONDS = 0.5
CHARACTERS_PER_SECOND = 17
LINE_GAP_SECONDS = 0.32
EXIT_SECONDS = 0.7
# 퇴장은 왼쪽 글자부터 시작한다. 마지막 글자는 SWEEP만큼 늦게 시작해 남은 시간 동안 사라진다.
EXIT_SWEEP_SECONDS = 0.35
EXIT_RISE_PIXELS = 14
HOT_SECONDS = 0.08
CURSOR_BLINK_PER_SECOND = 3.2

LEFT_PIXELS = 132
CURSOR_GAP_PIXELS = 4
HEAD_ROLE, BODY_ROLE = "title_card_head", "title_card_body"
FONT_SIZES = {HEAD_ROLE: 58, BODY_ROLE: 38}
FONT_FILES = {HEAD_ROLE: "SUITE-ExtraBold.otf", BODY_ROLE: "SUITE-Medium.otf"}
HEAD_BASELINE_PIXELS = 832
BODY_BASELINE_PIXELS = 894
BODY_LINE_PIXELS = 52
HEAD_SPACING_PIXELS, BODY_SPACING_PIXELS = 3, 2
HEAD_COLOR, BODY_COLOR = "#F4F6F8", "#DFE4EA"
HOT_COLOR, CURSOR_COLOR, SHADOW_COLOR = "#FFFFFF", "#D5CCA9", "#000000"
SHADOW_OFFSET_PIXELS, SHADOW_OPACITY = 2, 0.75
GLOW_OFFSETS = ((-2, 0), (2, 0), (0, -2), (0, 2))
GLOW_OPACITY = 0.25


@dataclass(frozen=True)
class TitleCardGlyph:
    character: str
    line: int
    column: int
    opacity: float = 1.0
    offset_y: float = 0.0
    hot: bool = False


class TitleCard:
    """줄바꿈으로 나눈 문구를 순서대로 찍고, 요청을 받으면 왼쪽부터 떠오르며 옅어진다."""

    def __init__(self, text):
        self.lines = tuple(text.split("\n"))
        self.starts = []
        seconds = START_DELAY_SECONDS
        for line in self.lines:
            self.starts.append(seconds)
            seconds += len(line) / CHARACTERS_PER_SECOND + LINE_GAP_SECONDS
        # 마지막 줄 뒤에는 줄 간격을 기다리지 않는다.
        self.typed_seconds = seconds - LINE_GAP_SECONDS
        self.elapsed_seconds = 0.0
        self.exit_seconds = None

    @property
    def typed(self):
        return self.elapsed_seconds >= self.typed_seconds

    @property
    def exiting(self):
        return self.exit_seconds is not None

    @property
    def gone(self):
        return self.exiting and self.exit_seconds >= EXIT_SECONDS

    @property
    def typed_count(self):
        """지금까지 찍힌 글자 수. 공백은 소리·강조 대상이 아니라 제외한다."""
        return sum(not character.isspace()
                   for line, text in enumerate(self.lines) for character in text[:self._shown(line)[0]])

    def finish_typing(self):
        # 마지막 글자의 강조 빛까지 지난 상태로 맞춘다.
        self.elapsed_seconds = max(self.elapsed_seconds, self.typed_seconds + HOT_SECONDS)

    def start_exit(self):
        if self.exit_seconds is None:
            self.finish_typing()
            self.exit_seconds = 0.0

    def advance(self, delta_seconds):
        self.elapsed_seconds += delta_seconds
        if self.exit_seconds is not None:
            self.exit_seconds += delta_seconds

    def _shown(self, line):
        progress = (self.elapsed_seconds - self.starts[line]) * CHARACTERS_PER_SECOND
        if self.typed:
            return len(self.lines[line]), progress
        return max(0, min(len(self.lines[line]), int(progress))), progress

    def glyphs(self):
        # 줄마다 글자 수가 달라도 같은 순번의 글자는 함께 사라진다.
        last_column = max(1, max(map(len, self.lines)) - 1)
        for line, text in enumerate(self.lines):
            shown, progress = self._shown(line)
            for column in range(shown):
                fade = 0.0
                age = (progress - column - 1) / CHARACTERS_PER_SECOND
                if self.exiting:
                    elapsed = self.exit_seconds - EXIT_SWEEP_SECONDS * column / last_column
                    fade = smooth_step(max(0.0, min(1.0, elapsed / (EXIT_SECONDS - EXIT_SWEEP_SECONDS))))
                yield TitleCardGlyph(text[column], line, column, 1.0 - fade, -EXIT_RISE_PIXELS * fade,
                                    not self.exiting and age < HOT_SECONDS)

    def cursor(self):
        """커서가 놓일 (줄, 앞선 글자 수). 표시하지 않는 순간에는 None."""
        if self.exiting:
            return None
        if self.typed and int((self.elapsed_seconds - self.typed_seconds) * CURSOR_BLINK_PER_SECOND) % 2:
            return None
        for line in range(len(self.lines) - 1, -1, -1):
            if self.elapsed_seconds >= self.starts[line]:
                return line, self._shown(line)[0]
        return None


def draw_title_card(renderer, title, offset=(0, 0)):
    def style(line):
        if line == 0:
            return HEAD_ROLE, HEAD_BASELINE_PIXELS, HEAD_SPACING_PIXELS, HEAD_COLOR
        return (BODY_ROLE, BODY_BASELINE_PIXELS + (line - 1) * BODY_LINE_PIXELS,
                BODY_SPACING_PIXELS, BODY_COLOR)

    def column_x(line, column):
        role, _, spacing, _ = style(line)
        return LEFT_PIXELS + sum(renderer.text_size(ch, role)[0] + spacing
                                 for ch in title.lines[line][:column])

    for glyph in title.glyphs():
        if not glyph.opacity or glyph.character.isspace():
            continue
        role, baseline, _, color = style(glyph.line)
        x = offset[0] + column_x(glyph.line, glyph.column)
        y = offset[1] + baseline - renderer.text_ascent(role) + glyph.offset_y
        renderer.text(glyph.character, x + SHADOW_OFFSET_PIXELS, y + SHADOW_OFFSET_PIXELS, role,
                      SHADOW_COLOR, glyph.opacity * SHADOW_OPACITY)
        if glyph.hot:
            for dx, dy in GLOW_OFFSETS:
                renderer.text(glyph.character, x + dx, y + dy, role, HOT_COLOR, GLOW_OPACITY)
        renderer.text(glyph.character, x, y, role, HOT_COLOR if glyph.hot else color, glyph.opacity)

    cursor = title.cursor()
    if cursor is not None:
        line, column = cursor
        role, baseline, _, _ = style(line)
        size = FONT_SIZES[role]
        renderer.rect(Rect(offset[0] + column_x(line, column) + CURSOR_GAP_PIXELS,
                           offset[1] + baseline - size * 0.82, size * 0.5, size * 0.92), CURSOR_COLOR)
