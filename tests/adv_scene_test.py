"""독립 ADV · SCENE 00
한국어·영어 프롤로그 재생과 저장, 스킵, 자동 진행, Backlog를 확인한다.
"""

from argparse import ArgumentParser
from ctypes import byref, create_string_buffer
from dataclasses import replace
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ferrial_drive.adv_scene import AdvPlayback, AdvScene, AdvSkipOptions
from ferrial_drive.adv_storage import AdvStorage
from ferrial_drive.runtime import run_application
from ferrial_drive.ui.components import Button, Rect
from ferrial_drive.ui.pico_renderer import PicoRenderer


UNIT_TEST_ENTRYPOINT = "standalone"
UNIT_TEST_PRESETS = (
    {"id": "ko", "label": "한국어", "args": ["--language", "ko"]},
    {"id": "en", "label": "English", "args": ["--language", "en"]},
)

SCENE_PATH = ROOT / "docs" / "tutorial" / "scene_00.json"
SAVE_DIR = ROOT / "data" / "local" / "adv" / "scene_00"
FONT_PATH = ROOT / "data" / "fonts" / "SUITE-otf" / "SUITE-Regular.otf"
LANGUAGES = {"ko": "한국어", "en": "English"}
FONT_SIZES = {"small": 18, "body": 30, "heading": 44}
SKIP_SETTINGS = (
    ("unread", "안 읽은 대사도 넘김", "Skip unread lines"),
    ("live2d", "Live2D 연출 스킵", "Skip Live2D animation"),
    ("voice", "음성 스킵", "Skip voice"),
)
TEXT_COLORS = {"narration": "#F1F2F4", "dialogue": "#FFFFFF", "quote": "#CBE5FA", "cue": "#D5CCA9"}
TEXT_AREA = Rect(108, 396, 904, 134)
HISTORY_AREA = Rect(108, 145, 904, 412)
BACKLOG_LINE_PIXELS = 30
SKIP_INTERVAL_SECONDS = 0.09


class AdvSceneTest:
    window_size = (1120, 660)

    def __init__(self, language=None, *, save_dir=SAVE_DIR):
        self.scene = AdvScene.load(SCENE_PATH)
        self.storage = AdvStorage(save_dir, self.scene)
        self.initial_language = language
        self.running = True
        self.playback = None
        self.options = AdvSkipOptions()
        self.renderer = None
        self.gradient = None
        self.overlay = ""
        self.slots = {}
        self.history_lines = []
        self.history_offset = 0
        self.mouse = (-1, -1)
        self.ctrl_keys = set()
        self.mode = ""
        self.elapsed_seconds = 0.0
        self.notice = ""
        self.notice_seconds = 0.0

    def enter(self):
        self.renderer = PicoRenderer(dict.fromkeys(FONT_SIZES, FONT_PATH), FONT_SIZES)
        self._create_gradient()
        if self.initial_language is not None:
            self._use_playback(AdvPlayback(self.scene, self.initial_language))
        try:
            self.options = self.storage.load_options()
        except (ValueError, OSError):
            self._show_notice("ADV 설정 읽기 실패", "Could not load ADV settings")

    def exit(self):
        if self.gradient:
            self.renderer.pico.SDL_DestroyTexture(self.gradient)
            self.gradient = None
        if self.renderer is not None:
            self.renderer.close()
            self.renderer = None

    def _create_gradient(self):
        pico = self.renderer.pico
        height = 400
        self.gradient = pico.SDL_CreateTexture(
            pico.renderer, pico.SDL_PIXELFORMAT_RGBA32, pico.SDL_TEXTUREACCESS_STATIC, 1, height
        )
        if not self.gradient:
            raise RuntimeError("ADV 그라데이션 텍스처 생성 실패")
        pixels = create_string_buffer(bytes(
            value
            for row in range(height)
            for value in (3, 5, 8, round(255 * (row / (height - 1)) ** 1.35))
        ))
        if (pico.SDL_UpdateTexture(self.gradient, None, pixels, 4) != 0
                or pico.SDL_SetTextureBlendMode(self.gradient, pico.SDL_BLENDMODE_BLEND) != 0):
            raise RuntimeError("ADV 그라데이션 텍스처 설정 실패")

    def _label(self, ko, en):
        return en if self.playback is not None and self.playback.language == "en" else ko

    def _show_notice(self, ko, en):
        self.notice = self._label(ko, en)
        self.notice_seconds = 3.0

    def _use_playback(self, playback):
        self.playback = playback
        self._set_overlay("")
        try:
            count = self.storage.read_count(playback.language)
            playback.read_count = max(playback.read_count, min(count, len(playback.beats)))
        except (ValueError, OSError):
            self._show_notice("읽은 위치 불러오기 실패", "Could not load reading progress")

    def _set_overlay(self, overlay):
        self.overlay = overlay
        self.ctrl_keys.clear()
        self.mode = ""
        self.elapsed_seconds = 0.0
        self.notice_seconds = 0.0

    def _advance(self):
        if self.playback.current is None:
            self.playback = None
            self._set_overlay("")
            return
        previous_count = self.playback.read_count
        self.playback.advance()
        if self.playback.read_count > previous_count:
            try:
                self.storage.save_read_count(self.playback.language, self.playback.read_count)
            except (ValueError, OSError):
                self._show_notice("읽은 위치 기록 실패", "Could not save reading progress")
        self.elapsed_seconds = 0.0
        if self.playback.current is None:
            self.mode = ""
            self.ctrl_keys.clear()

    def update(self, delta_seconds):
        self.notice_seconds = max(0, self.notice_seconds - delta_seconds)
        if self.overlay or self.playback is None or self.playback.current is None:
            return
        skip = bool(self.ctrl_keys) or self.mode == "skip"
        if skip:
            if not self.playback.can_skip(self.options):
                if self.mode == "skip":
                    self.mode = ""
                self.elapsed_seconds = 0.0
                return
            interval = SKIP_INTERVAL_SECONDS
        elif self.mode == "auto":
            chars_per_second = 15 if self.playback.language == "ko" else 28
            interval = max(1.4, 0.65 + len(self.playback.current.text) / chars_per_second)
        else:
            return
        self.elapsed_seconds += delta_seconds
        if self.elapsed_seconds >= interval:
            self._advance()

    def _save(self, slot):
        try:
            self.storage.save(slot, self.playback)
        except OSError:
            self._show_notice("저장 실패", "Could not save")
        else:
            self._set_overlay("")
            self._show_notice("저장 완료", "Saved")

    def _load(self, slot):
        try:
            saved = self.storage.load(slot)
        except (ValueError, OSError):
            self._show_notice("불러오기 실패", "Could not load save")
            return
        if saved is None:
            self._show_notice("빈 저장 슬롯", "Empty save slot")
            return
        self._use_playback(saved)
        self._show_notice("불러오기 완료", "Save loaded")

    def _open_slots(self, overlay):
        self.slots = {}
        for slot in self.storage.slots:
            try:
                self.slots[slot] = self.storage.load(slot)
            except (ValueError, OSError):
                self.slots[slot] = self._label("읽기 실패", "Could not read")
        self._set_overlay(overlay)

    def _wrap(self, text, max_width, font):
        words = text.split()
        line = words[0]
        for word in words[1:]:
            joined = f"{line} {word}"
            if self.renderer.text_size(joined, font)[0] <= max_width:
                line = joined
            else:
                yield line
                line = word
        yield line

    def _open_backlog(self):
        self.history_lines = []
        y = 0
        for beat in self.playback.backlog:
            if beat.speaker:
                self.history_lines.append((y, beat.speaker, "#94C5DF"))
                y += BACKLOG_LINE_PIXELS
            for line in self._wrap(beat.text, HISTORY_AREA.width - 10, "small"):
                self.history_lines.append((y, line, TEXT_COLORS[beat.kind]))
                y += BACKLOG_LINE_PIXELS
            y += 10
        self.history_limit = max(0, y - HISTORY_AREA.height)
        self.history_offset = self.history_limit
        self._set_overlay("backlog")

    def _scroll_backlog(self, change):
        self.history_offset = max(0, min(self.history_limit, self.history_offset + change))

    def _activate(self, action):
        if action in LANGUAGES:
            self._use_playback(AdvPlayback(self.scene, action))
        elif action == "language":
            self.playback = None
            self._set_overlay("")
        elif action in ("auto", "skip"):
            self.mode = "" if self.mode == action else action
            self.elapsed_seconds = 0.0
            if self.mode == "skip" and not self.playback.can_skip(self.options):
                self._show_notice("읽지 않은 대사에서 스킵이 멈췄다.", "Skip stopped at an unread line.")
                self.mode = ""
        elif action in ("save", "load"):
            self._open_slots(action)
        elif action == "quick_save":
            self._save(self.storage.quick_slot)
        elif action == "quick_load":
            self._load(self.storage.quick_slot)
        elif action == "backlog":
            self._open_backlog()
        elif action == "settings":
            self._set_overlay(action)
        elif action == "close":
            self._set_overlay("")
        elif action in self.storage.slots:
            if self.overlay == "save":
                self._save(action)
            elif self.overlay == "load":
                self._load(action)
        else:
            options = replace(self.options, **{action: not getattr(self.options, action)})
            try:
                self.storage.save_options(options)
            except OSError:
                self._show_notice("ADV 설정 저장 실패", "Could not save ADV settings")
            else:
                self.options = options

    def handle_event(self, event):
        pico = self.renderer.pico
        ctrl = (pico.SDLK_LCTRL, pico.SDLK_RCTRL)
        if event.type == pico.SDL_WINDOWEVENT and event.window_event == pico.SDL_WINDOWEVENT_FOCUS_LOST:
            self.ctrl_keys.clear()
            self.elapsed_seconds = 0.0
        elif event.type == pico.SDL_KEYUP and event.key in ctrl:
            self.ctrl_keys.discard(event.key)
            self.elapsed_seconds = 0.0
        elif event.type == pico.SDL_KEYDOWN:
            if event.key == pico.SDLK_ESCAPE:
                if self.overlay:
                    self._set_overlay("")
                elif self.playback is not None:
                    self._activate("language")
                else:
                    self.running = False
            elif self.overlay == "backlog" and event.key in (pico.SDLK_UP, pico.SDLK_DOWN,
                                                             pico.SDLK_PAGEUP, pico.SDLK_PAGEDOWN):
                change = {pico.SDLK_UP: -40, pico.SDLK_DOWN: 40,
                          pico.SDLK_PAGEUP: -360, pico.SDLK_PAGEDOWN: 360}[event.key]
                self._scroll_backlog(change)
            elif not self.overlay and self.playback is None and event.key in (pico.SDLK_1, pico.SDLK_2):
                self._activate("ko" if event.key == pico.SDLK_1 else "en")
            elif not self.overlay and self.playback is not None:
                if event.key in ctrl:
                    self.ctrl_keys.add(event.key)
                    self.elapsed_seconds = 0.0
                elif event.key in (pico.SDLK_RETURN, pico.SDLK_SPACE):
                    self._advance()
        elif event.type == pico.SDL_MOUSEWHEEL and self.overlay == "backlog":
            self._scroll_backlog(-event.y * 65)
        elif event.type == pico.SDL_MOUSEMOTION:
            self.mouse = (event.x, event.y)
        elif event.type == pico.SDL_MOUSEBUTTONDOWN and event.button == pico.SDL_BUTTON_LEFT:
            for button in self._buttons():
                if button.rect.contains(event.x, event.y):
                    if button.enabled:
                        self._activate(button.action)
                    return
            if not self.overlay and self.playback is not None and TEXT_AREA.contains(event.x, event.y):
                self._advance()

    def _buttons(self):
        if self.overlay:
            label = self._label("닫기 · Esc", "Close · Esc")
            buttons = [Button("close", "close", label, Rect(884, 62, 128, 38))]
            if self.overlay in ("save", "load"):
                for index, slot in enumerate(self.storage.slots):
                    saved = self.slots[slot]
                    if isinstance(saved, AdvPlayback):
                        progress = (f"{saved.position + 1:02d} / {len(saved.beats):02d}" if saved.current
                                    else self._label("완료", "Complete"))
                        label = f"{LANGUAGES[saved.language]}   ·   {progress}"
                    else:
                        label = saved or self._label("빈 슬롯", "Empty slot")
                    enabled = self.overlay == "save" or isinstance(saved, AdvPlayback)
                    buttons.append(Button(slot, slot, f"{slot}      {label}", Rect(108, 164 + index * 78, 610, 60),
                                          enabled=enabled))
            elif self.overlay == "settings":
                for index, (field, ko, en) in enumerate(SKIP_SETTINGS):
                    buttons.append(Button(field, field, self._label(ko, en), Rect(108, 164 + index * 62, 460, 50)))
            return buttons
        if self.playback is None:
            return [
                Button(code, code, f"{index + 1}   {label}", Rect(108 + index * 245, 356, 218, 58))
                for index, (code, label) in enumerate(LANGUAGES.items())
            ]
        controls = (("save", "Save"), ("load", "Load"), ("quick_save", "Q.Save"), ("quick_load", "Q.Load"),
                    ("auto", "AUTO"), ("skip", "SKIP"), ("backlog", "Backlog"),
                    ("settings", self._label("설정", "Settings")))
        buttons = [
            Button(action, action, label, Rect(108 + index * 114, 566, 104, 38),
                   enabled=self.playback.current is not None or action not in ("auto", "skip"))
            for index, (action, label) in enumerate(controls)
        ]
        buttons.append(Button("language", "language", "언어 / Language", Rect(848, 42, 164, 36)))
        return buttons

    def _draw_controls(self):
        for button in self._buttons():
            selected = button.action == self.mode
            hovered = button.enabled and button.rect.contains(*self.mouse)
            color = "#C8CFD8" if button.enabled else "#667282"
            if selected or hovered:
                color = "#ECF8FF"
                self.renderer.rect(button.rect, "#263847")
            rect = button.rect
            label_y = rect.y + (rect.height - 20) / 2
            if self.overlay == "settings" and button.action != "close":
                box = Rect(rect.x + 12, label_y, 20, 20)
                self.renderer.rect(box, color, filled=False)
                if getattr(self.options, button.action):
                    self.renderer.text("✓", box.x + 10, label_y, "small", color, align="center")
                self.renderer.text(button.label, rect.x + 46, label_y, "small", color)
            else:
                self.renderer.text(button.label, rect.x + rect.width / 2, label_y, "small", color, align="center")

    def _draw_overlay(self):
        titles = {"save": "Save", "load": "Load", "settings": self._label("ADV 설정", "ADV settings"),
                  "backlog": "Backlog"}
        self.renderer.clear("#121C26")
        self.renderer.text(titles[self.overlay], 108, 56, "heading", "#F1F2F4")
        if self.overlay == "backlog":
            with self.renderer.clip(HISTORY_AREA):
                for y, text, color in self.history_lines:
                    offset = y - self.history_offset
                    if -BACKLOG_LINE_PIXELS < offset < HISTORY_AREA.height:
                        self.renderer.text(text, HISTORY_AREA.x, HISTORY_AREA.y + offset, "small", color)
            help_text = self._label("마우스 휠 · ↑ ↓ · Page Up / Down", "Mouse wheel · ↑ ↓ · Page Up / Down")
            self.renderer.text(help_text, 108, 578, "small", "#A0ADBD")
        elif self.overlay == "settings":
            help_text = self._label("Ctrl과 SKIP에 공통으로 적용한다.", "Applies to both Ctrl and SKIP.")
            availability = self._label("이 장면에는 Live2D 연출과 음성이 없다.",
                                       "This scene has no Live2D animation or voice.")
            self.renderer.text(help_text, 108, 122, "small", "#A0ADBD")
            self.renderer.text(availability, 108, 367, "small", "#A0ADBD")

    def _draw_scene(self):
        renderer = self.renderer
        beat = self.playback.current if self.playback else None
        opening = self.playback is not None and self.playback.position == 0
        renderer.clear("#11161D" if opening else "#344A5D")
        pico = renderer.pico
        target = pico.SDL_Rect(0, 260, self.window_size[0], self.window_size[1] - 260)
        pico.SDL_RenderCopy(pico.renderer, self.gradient, None, byref(target))
        renderer.text("FERRIAL DRIVE   /   SCENE 00", 108, 51, "small", "#D6E2EA")
        if self.playback is None:
            renderer.text("언어 선택 / Language", 108, 264, "heading", "#F2F4F6")
            return
        if beat is None:
            renderer.text(self._label("장면 완료", "Scene complete"),
                          TEXT_AREA.x, TEXT_AREA.y, "body", "#F2F4F6")
        else:
            label = beat.speaker
            if label:
                renderer.text(label, TEXT_AREA.x, TEXT_AREA.y - 36, "small", "#96CEE6")
            for index, line in enumerate(self._wrap(beat.text, TEXT_AREA.width, "body")):
                renderer.text(line, TEXT_AREA.x, TEXT_AREA.y + 39 * index, "body", TEXT_COLORS[beat.kind])
        progress = f"{min(self.playback.position + 1, len(self.playback.beats)):02d} / {len(self.playback.beats):02d}"
        status = f"{LANGUAGES[self.playback.language]}   ·   {progress}"
        renderer.text(status, 108, 620, "small", "#A0ADBD")
        if beat:
            help_text = self._label("Enter / Space · 다음     Ctrl · 스킵", "Enter / Space · Next     Ctrl · Skip")
        else:
            help_text = self._label("Enter / Space · 언어 선택", "Enter / Space · Language")
        renderer.text(help_text, 1012, 620, "small", "#A0ADBD", align="right")

    def draw(self):
        if self.overlay:
            self._draw_overlay()
        else:
            self._draw_scene()
        self._draw_controls()
        if self.notice_seconds:
            self.renderer.text(self.notice, 1012, 110, "small", "#F3D4A7", align="right")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--language", choices=LANGUAGES, help="언어 선택 화면을 건너뛴다.")
    parser.add_argument("--frames", type=int, help="지정한 프레임을 그린 후 종료한다.")
    args = parser.parse_args()
    if args.frames is not None and args.frames < 1:
        parser.error("--frames는 양수 정수여야 한다.")
    run_application(lambda: AdvSceneTest(args.language), title="Ferrial Drive · ADV", frame_limit=args.frames)


if __name__ == "__main__":
    main()
