"""ADV 대화창 설정의 콤보박스, 숫자 입력칸, 투명도 슬라이더."""

from ctypes import CFUNCTYPE, byref, c_void_p, cast, string_at
from dataclasses import replace

from ferrial_drive.adv_scene import ADV_DIALOGUE_FONT_SIZE_RANGE
from .components import Rect


FONT_BOX = Rect(1100, 256, 560, 62)
FONT_ROW_PIXELS = 46
FONT_VISIBLE_ROWS = 8
SIZE_BOX = Rect(1100, 421, 180, 62)
SLIDER_BOX = Rect(1100, 586, 480, 62)
SLIDER_PAD_PIXELS = 14


class AdvDialogueControls:
    def __init__(self, choices, apply, invalid_size):
        self.choices = choices
        self.apply = apply
        self.invalid_size = invalid_size
        self.font_rows = ()
        self.font_offset = 0
        self.font_index = 0
        self.size_text = None
        self.size_cursor = 0
        self.size_selected = False
        self.slider_value = None
        self.place(FONT_BOX, SIZE_BOX, SLIDER_BOX)

    def place(self, font_box, size_box, slider_box):
        """입력 판정과 그리기가 함께 쓰는 위치를 바꾼다."""
        self.font_box, self.size_box, self.slider_box = font_box, size_box, slider_box
        self.font_popup = Rect(font_box.x, font_box.y + font_box.height + 4,
                               font_box.width, FONT_VISIBLE_ROWS * FONT_ROW_PIXELS)

    def slider_track(self):
        box = self.slider_box
        return Rect(box.x + SLIDER_PAD_PIXELS, box.y, box.width - 2 * SLIDER_PAD_PIXELS, box.height)

    def visible_font_rows(self):
        popup = self.font_popup
        for offset, (key, name) in enumerate(self.font_rows[self.font_offset:self.font_offset + FONT_VISIBLE_ROWS]):
            row = Rect(popup.x + 1, popup.y + offset * FONT_ROW_PIXELS, popup.width - 19, FONT_ROW_PIXELS)
            yield key, name, row, self.font_offset + offset == self.font_index

    def font_scroll_thumb(self):
        if len(self.font_rows) <= FONT_VISIBLE_ROWS:
            return None
        popup = self.font_popup
        height = max(28, popup.height * FONT_VISIBLE_ROWS / len(self.font_rows))
        progress = self.font_offset / (len(self.font_rows) - FONT_VISIBLE_ROWS)
        return Rect(popup.x + popup.width - 13, popup.y + (popup.height - height) * progress, 8, height)

    @property
    def editing_size(self):
        return self.size_text is not None

    def cancel(self, pico):
        self.font_rows = ()
        self.slider_value = None
        if self.editing_size:
            self.size_text = None
            pico.SDL_StopTextInput()

    def _finish_size(self, pico, style, *, commit):
        text = self.size_text
        self.size_text = None
        pico.SDL_StopTextInput()
        if not commit:
            return
        minimum, maximum = ADV_DIALOGUE_FONT_SIZE_RANGE
        size = int(text) if text else 0
        if minimum <= size <= maximum:
            self.apply(replace(style, font_size=size))
        else:
            self.invalid_size()

    def _insert_size(self, text):
        digits = "".join(char for char in text if char in "0123456789")
        if not digits:
            return
        self._clear_size_selection()
        digits = digits[:2 - len(self.size_text)]
        self.size_text = self.size_text[:self.size_cursor] + digits + self.size_text[self.size_cursor:]
        self.size_cursor += len(digits)

    def _clear_size_selection(self):
        if not self.size_selected:
            return False
        self.size_text, self.size_cursor, self.size_selected = "", 0, False
        return True

    def _size_key(self, event, pico, style):
        key = event.key
        ctrl = getattr(event, "mod", 0) & pico.KMOD_CTRL
        if key in (pico.SDLK_RETURN, pico.SDLK_KP_ENTER, pico.SDLK_TAB, pico.SDLK_ESCAPE):
            self._finish_size(pico, style, commit=key != pico.SDLK_ESCAPE)
        elif ctrl and key == pico.SDLK_a:
            self.size_selected = True
        elif ctrl and key == pico.SDLK_v:
            clipboard = CFUNCTYPE(c_void_p)(cast(pico.SDL_GetClipboardText, c_void_p).value)
            pointer = clipboard()
            if pointer:
                try:
                    self._insert_size(string_at(pointer).decode("utf-8", errors="replace"))
                finally:
                    pico.SDL_free(c_void_p(pointer))
        elif key in (pico.SDLK_BACKSPACE, pico.SDLK_DELETE):
            if self._clear_size_selection():
                return
            pos = self.size_cursor - (key == pico.SDLK_BACKSPACE)
            if 0 <= pos < len(self.size_text):
                self.size_text = self.size_text[:pos] + self.size_text[pos + 1:]
                self.size_cursor = pos
        elif key in (pico.SDLK_LEFT, pico.SDLK_RIGHT, pico.SDLK_HOME, pico.SDLK_END):
            positions = {pico.SDLK_LEFT: self.size_cursor - 1, pico.SDLK_RIGHT: self.size_cursor + 1,
                         pico.SDLK_HOME: 0, pico.SDLK_END: len(self.size_text)}
            self.size_selected = False
            self.size_cursor = max(0, min(positions[key], len(self.size_text)))

    def _scroll_fonts(self, offset):
        self.font_offset = max(0, min(offset, len(self.font_rows) - FONT_VISIBLE_ROWS))

    def _pick_font(self, style, index):
        font = self.font_rows[index][0]
        self.font_rows = ()
        self.apply(replace(style, font=font))

    def _popup_event(self, event, pico, style):
        if event.type == pico.SDL_MOUSEWHEEL:
            self._scroll_fonts(self.font_offset - 3 * event.y)
            return True
        if event.type == pico.SDL_KEYDOWN:
            if event.key == pico.SDLK_ESCAPE:
                self.font_rows = ()
            elif event.key in (pico.SDLK_RETURN, pico.SDLK_KP_ENTER):
                self._pick_font(style, self.font_index)
            else:
                delta = {pico.SDLK_UP: -1, pico.SDLK_DOWN: 1, pico.SDLK_PAGEUP: -FONT_VISIBLE_ROWS,
                         pico.SDLK_PAGEDOWN: FONT_VISIBLE_ROWS}.get(event.key, 0)
                self.font_index = max(0, min(self.font_index + delta, len(self.font_rows) - 1))
                self._scroll_fonts(min(self.font_index, max(self.font_offset, self.font_index - FONT_VISIBLE_ROWS + 1)))
            return True
        if event.type == pico.SDL_MOUSEBUTTONDOWN and event.button == pico.SDL_BUTTON_LEFT:
            popup = self.font_popup
            if popup.contains(event.x, event.y):
                if event.x >= popup.x + popup.width - 18:
                    progress = (event.y - popup.y) / popup.height
                    self._scroll_fonts(round(progress * max(0, len(self.font_rows) - FONT_VISIBLE_ROWS)))
                else:
                    index = self.font_offset + int((event.y - popup.y) // FONT_ROW_PIXELS)
                    if index < len(self.font_rows):
                        self._pick_font(style, index)
                return True
            self.font_rows = ()
            return self.font_box.contains(event.x, event.y)
        return False

    def _slider_percent(self, x):
        track = self.slider_track()
        ratio = (x - track.x) / track.width
        return round(100 * max(0, min(1, ratio)))

    def handle_event(self, event, pico, style):
        if event.type == pico.SDL_WINDOWEVENT and event.window_event == pico.SDL_WINDOWEVENT_FOCUS_LOST:
            self.cancel(pico)
            return False
        if self.font_rows and self._popup_event(event, pico, style):
            return True
        if self.slider_value is not None:
            if event.type == pico.SDL_MOUSEMOTION:
                self.slider_value = self._slider_percent(event.x)
                return True
            if event.type == pico.SDL_MOUSEBUTTONUP and event.button == pico.SDL_BUTTON_LEFT:
                value = self._slider_percent(event.x)
                self.slider_value = None
                self.apply(replace(style, transparency_percent=value))
                return True
            if event.type == pico.SDL_KEYDOWN and event.key == pico.SDLK_ESCAPE:
                self.slider_value = None
                return True
        if self.editing_size:
            if event.type == pico.SDL_TEXTINPUT:
                self._insert_size(event.text)
                return True
            if event.type == pico.SDL_KEYDOWN:
                self._size_key(event, pico, style)
                return True
        if event.type != pico.SDL_MOUSEBUTTONDOWN or event.button != pico.SDL_BUTTON_LEFT:
            return False
        if self.size_box.contains(event.x, event.y):
            if not self.editing_size:
                self.size_text = str(style.font_size)
                self.size_cursor, self.size_selected = len(self.size_text), True
                pico.SDL_StartTextInput()
                box = self.size_box
                target = pico.SDL_Rect(int(box.x), int(box.y), int(box.width), int(box.height))
                pico.SDL_SetTextInputRect(byref(target))
            return True
        if self.editing_size:
            self._finish_size(pico, style, commit=True)
        if self.font_box.contains(event.x, event.y):
            self.font_rows = self.choices()
            self.font_index = next((i for i, (font, _) in enumerate(self.font_rows) if font == style.font), 0)
            self._scroll_fonts(self.font_index)
            return True
        if self.slider_box.contains(event.x, event.y):
            self.slider_value = self._slider_percent(event.x)
            return True
        return False

    def draw(self, renderer, style, font_label, mouse, label):
        r = renderer
        r.text(label("글꼴", "Font"), 1100, 200, "small", "#A0ADBD")
        r.text(label("글꼴 크기 (18-64)", "Font size (18-64)"), 1100, 365, "small", "#A0ADBD")
        r.text(label("대화창 투명도", "Dialogue transparency"), 1100, 530, "small", "#A0ADBD")
        for rect, focused in ((self.font_box, bool(self.font_rows)), (self.size_box, self.editing_size)):
            r.rect(rect, "#192630")
            r.rect(rect, "#94C5DF" if focused else "#334552", filled=False)
        r.text(font_label, self.font_box.x + 18, self.font_box.y + 15, "small", "#ECF8FF", max_width=self.font_box.width - 65)
        arrow_x, arrow_y = self.font_box.x + self.font_box.width - 28, self.font_box.y + 26
        r.filled_triangle((arrow_x - 7, arrow_y), (arrow_x + 7, arrow_y), (arrow_x, arrow_y + 7), "#CBE5FA")
        value = self.size_text if self.editing_size else str(style.font_size)
        x, y = self.size_box.x + 18, self.size_box.y + 15
        if self.editing_size and self.size_selected:
            r.rect(Rect(x - 3, y - 1, r.text_size(value, "small")[0] + 6, 35), "#334B5C")
        r.text(value, x, y, "small", "#ECF8FF")
        if self.editing_size and not self.size_selected:
            caret_x = x + r.text_size(value[:self.size_cursor], "small")[0]
            r.line(caret_x, y, caret_x, y + 31, "#94C5DF")

        percent = style.transparency_percent if self.slider_value is None else self.slider_value
        left, right = self.slider_box.x + SLIDER_PAD_PIXELS, self.slider_box.x + self.slider_box.width - SLIDER_PAD_PIXELS
        center_y = self.slider_box.y + self.slider_box.height / 2
        thumb_x = left + (right - left) * percent / 100
        r.rect(Rect(left, center_y - 3, right - left, 6), "#334552")
        r.rect(Rect(left, center_y - 3, thumb_x - left, 6), "#739AB5")
        r.rect(Rect(thumb_x - 7, center_y - 13, 14, 26), "#CBE5FA")
        r.text(f"{percent}%", self.slider_box.x + self.slider_box.width + 20, self.slider_box.y + 15, "small", "#ECF8FF")

        if self.font_rows:
            r.rect(self.font_popup, "#192630")
            r.rect(self.font_popup, "#526C7D", filled=False)
            for key, name, row, focused in self.visible_font_rows():
                if key == style.font or focused or row.contains(*mouse):
                    r.rect(row, "#263847")
                r.text(name, row.x + 17, row.y + 6, "small", "#ECF8FF", max_width=row.width - 35)
            thumb = self.font_scroll_thumb()
            if thumb:
                r.rect(thumb, "#739AB5")
