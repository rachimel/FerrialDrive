
"""본편 공통·전투·ADV 설정과 대화창 미리보기를 표시한다."""

from dataclasses import replace

from ferrial_drive.adv_scene import AdvBeat, AdvScene
from ferrial_drive.ui.adv_application import AdvApplication, AUTO_SPEED_LABELS, SKIP_SETTINGS, TEXT_SPEED_LABELS
from ferrial_drive.ui.components import Button, Rect
from ferrial_drive.ui.settings import GraphicsSettingsMenu, frame_pacing_choices, frame_pacing_selection
from ferrial_drive.ui.hud_view import UiV2View


PREVIEW_TEXT = "이것은 테스트 문장입니다."
PREVIEW_BEATS = (AdvBeat("narration", PREVIEW_TEXT),)
PREVIEW_SCENE = AdvScene("preview", 1, {"ko": PREVIEW_BEATS, "en": PREVIEW_BEATS})
PREVIEW_RECT = Rect(1100, 704, 620, 213)
TABS = (("common", "공통", "Common"), ("combat", "전투", "Combat"), ("adv", "ADV", "ADV"))
COMMON_ROWS = (("language", "language_", 254), ("screen_resolution", "resolution_", 385),
               ("effects_volume", "effects_volume", 516), ("fps_limit", "fps_", 647),
               ("vsync", "vsync_", 778))
COMBAT_ROWS = (("texture_quality", "texture_", 254), ("upscale_aa", "upscale_aa_", 385),
               ("", "key_hints_toggle", 480), ("", "ultimate_damage_toggle", 568))
LEFT = 200
WIDTH = 820
SECTION_HEADER_OFFSET_PIXELS = 36
SECTION_HEADER_FONT_ROLE = "settings_section"
ADV_SKIP_ROW_Y, ADV_TEXT_ROW_Y, ADV_AUTO_ROW_Y = 254, 572, 722


def _option_buttons(choices, y, width=WIDTH):
    gap = 14
    size = (width - (len(choices) - 1) * gap) / len(choices)
    return tuple(Button(action, action, label, Rect(LEFT + i * (size + gap), y, size, 56))
                 for i, (action, label) in enumerate(choices))


class GameSettingsMenu(GraphicsSettingsMenu):
    def __init__(self, store):
        super().__init__(store)
        self.tab = "common"
        self.preview = None
        self.mouse = (-1, -1)

    def enable_buttons(self, config):
        super().enable_buttons(config)
        config.font_paths[SECTION_HEADER_FONT_ROLE] = config.font_paths["heading"]
        config.font_sizes[SECTION_HEADER_FONT_ROLE] = config.font_sizes["small"]

    def label(self, ko, en):
        return en if self.saved.language == "en" else ko

    @property
    def ready(self):
        return self.opened and not (self.motion.entering or self.motion.closing)

    @property
    def accept_text(self):
        return bool(self.preview and self.tab == "adv" and self.preview.accept_text)

    def open(self, tab="common"):
        super().open()
        self.tab = tab

    def panel_rect(self, config):
        return Rect(130, 60, 1660, 960)

    def _rows(self):
        return COMMON_ROWS if self.tab == "common" else COMBAT_ROWS

    def _adv_buttons(self):
        skips = tuple(_option_buttons(((f"skip_{key}", self.label(ko, en)),), ADV_SKIP_ROW_Y + 72 * i)[0]
                      for i, (key, ko, en) in enumerate(SKIP_SETTINGS))
        speed = _option_buttons(tuple((f"text_{key}", self.label(ko, en)) for key, ko, en in TEXT_SPEED_LABELS),
                                ADV_TEXT_ROW_Y)
        auto = _option_buttons(tuple((f"auto_{key}", self.label(ko, en)) for key, ko, en in AUTO_SPEED_LABELS),
                                ADV_AUTO_ROW_Y)
        return skips + speed + auto

    def buttons(self, config):
        layout_buttons = super().buttons(config)
        tabs = _option_buttons(tuple((f"tab_{key}", self.label(ko, en)) for key, ko, en in TABS), 133, 612)
        footer = tuple(replace(button, rect=Rect(x, 938, 176, 56))
                       for button, x in zip(layout_buttons[-2:], (200, 1544), strict=True))
        if self.tab == "adv":
            return tabs + self._adv_buttons() + footer
        rows = []
        pacing = frame_pacing_choices(config.data["graphics_settings"]["labels"])
        for _, prefix, y in self._rows():
            choices = (pacing[prefix] if prefix in pacing
                       else tuple((button.action, button.label.strip("[]")) for button in layout_buttons[:-2]
                                  if button.action.startswith(prefix)))
            if choices:
                rows.extend(_option_buttons(choices, y))
        return tabs + tuple(rows) + footer

    def _open_preview(self):
        if self.preview is not None:
            return
        preview = AdvApplication("ko", scene=PREVIEW_SCENE, preferences=self.draft.adv, mute=True, preview=True)
        try:
            preview.enter()
        except BaseException:
            preview.exit()
            raise
        preview.overlay = "settings"
        preview.dialogue_controls.apply = self._apply_style
        preview.dialogue_controls.invalid_size = lambda: self._set_error(
            "글꼴 크기를 18~64로 입력한다.", "Enter a font size from 18 to 64.")
        self.preview = preview

    def close_preview(self):
        if self.preview is not None:
            self.preview.exit()
            self.preview = None

    def _begin_close(self):
        self.close_preview()
        super()._begin_close()

    def _set_error(self, ko, en):
        self.error = self.label(ko, en)

    def _apply_style(self, style):
        try:
            self.preview._apply_dialogue_style(style)
        except OSError:
            self._set_error("글꼴을 열거나 대화창 설정을 적용할 수 없다.",
                            "Could not open the font or apply the dialogue settings.")
            return
        self.error = None
        self.draft = replace(self.draft, adv=replace(self.draft.adv, style=style))

    def update(self, delta_seconds):
        super().update(delta_seconds)
        if self.ready and self.tab == "adv":
            self._open_preview()
            self.preview.update_preview(delta_seconds)

    def perform(self, action):
        if self.motion.closing:
            return None
        if action.startswith("tab_"):
            self.tab = action.removeprefix("tab_")
            self.inputs.reset()
            self.error = None
            if self.tab != "adv":
                self.close_preview()
            return None
        prefs = self.draft.adv
        prefix, _, value = action.partition("_")
        if prefix == "skip":
            prefs = replace(prefs, options=replace(prefs.options, **{value: not getattr(prefs.options, value)}))
        elif prefix == "text":
            prefs = replace(prefs, text_speed=value)
        elif prefix == "auto":
            prefs = replace(prefs, auto_speed=value)
        else:
            return super().perform(action)
        self.draft = replace(self.draft, adv=prefs)
        if self.preview:
            self.preview.apply_preferences(prefs)
            if prefix == "text":
                self.preview._reset_text()
        return None

    def handle_widgets(self, event, pico):
        if event.type in (pico.SDL_MOUSEMOTION, pico.SDL_MOUSEBUTTONDOWN, pico.SDL_MOUSEBUTTONUP):
            self.mouse = event.x, event.y
        if not self.ready or self.tab != "adv" or self.preview is None:
            return False
        style = self.preview.dialogue_style
        return self.preview.dialogue_controls.handle_event(event, pico, style)

    def draw(self, view, opacity=1):
        panel = self.panel_rect(view.config)
        r, c = view.renderer, view.config.colors
        opacity *= self.motion.opacity
        r.rect(Rect(0, 0, view.config.window["width"], view.config.window["height"]), c["background"], .82 * opacity)
        view.popup_panel(panel, opacity)
        labels = view.config.data["graphics_settings"]["labels"]
        r.text(labels["title"], LEFT, 81, "heading", c["text"], opacity)
        r.rect(Rect(LEFT, 194, 1520, 1), c["line"], opacity)

        draft = self.draft
        width, height = draft.screen_resolution or (view.config.window["width"], view.config.window["height"])
        selected = {f"tab_{self.tab}", f"language_{draft.language}", f"resolution_{width}x{height}",
                    f"texture_{draft.texture_quality}", f"upscale_aa_{draft.upscale_aa}",
                    f"text_{draft.adv.text_speed}", f"auto_{draft.adv.auto_speed}", *frame_pacing_selection(draft)}
        if self.tab == "adv":
            headings = ((self.label("스킵 설정", "Skip settings"), ADV_SKIP_ROW_Y),
                        (self.label("대사 스크롤링", "Text speed"), ADV_TEXT_ROW_Y),
                        (self.label("AUTO 속도", "AUTO speed"), ADV_AUTO_ROW_Y))
        else:
            headings = tuple((self.label("언어", "Language") if key == "language" else labels[key], y)
                             for key, _, y in self._rows() if key)
        for label, row_y in headings:
            r.text(label, LEFT, row_y - SECTION_HEADER_OFFSET_PIXELS, SECTION_HEADER_FONT_ROLE, c["muted"], opacity)

        for button in self.buttons(view.config):
            if button.action == "effects_volume":
                self._draw_volume(view, button, opacity)
            else:
                self._draw_button(view, button, button.action in selected, opacity)

        if self.ready and self.preview:
            preview = self.preview
            r.text(self.label("대화창 미리보기", "Dialogue preview"), PREVIEW_RECT.x, 667,
                   "small", c["muted"], opacity)
            preview.draw_preview(PREVIEW_RECT, transparency_percent=preview.dialogue_controls.slider_value)
            r.rect(PREVIEW_RECT, c["line"], opacity, filled=False)
            style = preview.dialogue_style
            label = preview.dialogue_fonts.catalog[style.font].label
            preview.dialogue_controls.draw(preview.renderer, style, label, self.mouse, self.label)
        status = self.error or (labels["restart"] if self.requires_restart else "")
        if status:
            r.text(status, 960, 952, "small", c["text"], opacity, align="center", max_width=1050)

    def _draw_button(self, view, button, selected, opacity):
        r, c, accent = view.renderer, view.config.colors, view.ui_accent
        box, action = button.rect, button.action
        active = self.inputs.hovered_id == button.button_id
        save = action == "settings_save"
        if save or selected or active:
            r.rect(box, accent, opacity * (1.0 if save else .16))
        r.rect(Rect(box.x, box.y + box.height - 2, box.width, 2), accent if selected else c["line"], opacity)
        role = "settings_option" if "settings_option" in r.fonts else "heading"
        y = box.y + (box.height - r.text_size(button.label, role)[1]) / 2
        if action.startswith("skip_"):
            checked = getattr(self.draft.adv.options, action.removeprefix("skip_"))
            mark = Rect(box.x + 16, box.y + 17, 22, 22)
            r.rect(mark, accent, opacity, filled=checked)
            r.text(button.label, box.x + 54, y, role, c["text"], opacity)
        else:
            r.text(button.label, box.x + box.width / 2, y, role, c["background"] if save else c["text"],
                   opacity, align="center")

    def _draw_volume(self, view, button, opacity):
        r, c, accent = view.renderer, view.config.colors, view.ui_accent
        box = button.rect
        value = self.draft.effects_volume_percent
        y = box.y + box.height / 2
        x = box.x + box.width * value / 100
        r.rect(Rect(box.x, y - 2, box.width, 4), c["line"], opacity)
        if value:
            r.rect(Rect(box.x, y - 2, x - box.x, 4), accent, opacity)
        r.rect(Rect(x - 5, y - 11, 10, 22), accent, opacity)
        r.text(f"{value}%", box.x + box.width, box.y - SECTION_HEADER_OFFSET_PIXELS, "small", c["text"],
               opacity, align="right")


class GameUiView(UiV2View):
    def graphics_settings(self, menu, opacity=1):
        if self._panel_probe is None:
            self.renderer.flush_batch()
            menu.draw(self, opacity)
