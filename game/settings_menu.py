
"""본편 일반·디스플레이·사운드·전투·ADV 설정과 대화창 미리보기를 표시한다."""

from dataclasses import replace

from ferrial_drive.adv_scene import AdvBeat, AdvScene
from ferrial_drive.settings import AUDIO_CHANNELS, EFFECT_PERCENTS
from ferrial_drive.ui.adv_application import AdvApplication, AUTO_SPEED_LABELS, SKIP_SETTINGS, TEXT_SPEED_LABELS
from ferrial_drive.ui.components import Button, Rect
from ferrial_drive.ui.settings import GraphicsSettingsMenu, frame_pacing_choices, frame_pacing_selection
from ferrial_drive.ui.hud_view import UiV2View
from .ui_theme import adv_colors, theme_choices


PREVIEW_TEXT = "이것은 테스트 문장입니다."
PREVIEW_BEATS = (AdvBeat("narration", PREVIEW_TEXT),)
PREVIEW_SCENE = AdvScene("preview", 1, {"ko": PREVIEW_BEATS, "en": PREVIEW_BEATS})
TABS = (("general", "일반", "General"), ("display", "디스플레이", "Display"), ("sound", "사운드", "Sound"),
        ("combat", "전투", "Combat"), ("effects", "연출", "Effects"), ("adv", "ADV", "ADV"))
TAB_ROWS = {
    "general": (("language", "language_"), ("ui_theme", "ui_theme_")),
    "display": (("screen_resolution", "resolution_"), ("fps_limit", "fps_"), ("vsync", "vsync_")),
    "sound": tuple((f"{channel}_volume", f"{channel}_volume") for channel in AUDIO_CHANNELS),
    "combat": (("texture_quality", "texture_"), ("upscale_aa", "upscale_aa_"),
               ("key_hints", "key_hints_toggle"), ("damage", "damage_")),
}
# 연출 탭: 필드 이름과 표시 이름. `_percent`는 선택 버튼, 나머지는 스위치다.
EFFECT_ROWS = (("screen_shake_percent", "화면 흔들림", "Screen shake"),
               ("screen_flash_percent", "화면 섬광", "Screen flash"),
               ("particle_percent", "파티클·파편", "Particles and debris"),
               ("motion_blur", "모션 블러·잔상", "Motion blur and echoes"),
               ("camera_zoom", "카메라 줌 연출", "Camera zoom effects"),
               ("screen_shade", "암전·비네트·검은 띠", "Fade, vignette, letterbox"),
               ("overdrive_screen", "Overdrive 화면 효과", "Overdrive screen effect"),
               ("impact_effects", "충격파·베임선", "Shockwaves and slashes"),
               ("sword_trail", "검 궤적", "Sword trail"),
               ("hit_stop", "타격 정지·슬로", "Hit stop and slow motion"),
               ("adv_screen_effects", "ADV 방송 화면 효과", "ADV broadcast effect"))
EFFECT_ROW_Y, EFFECT_ROW_STEP = 200, 68
COMBO_PREFIXES = ("language_", "resolution_", "fps_", "damage_", "ui_theme_")
COMBO_OPTION_HEIGHT = 52
SWITCH_WIDTH, SWITCH_HEIGHT = 92, 44

# 왼쪽 세로 메뉴
MENU_X, MENU_WIDTH, MENU_ROW_Y, MENU_ROW_STEP, MENU_ROW_HEIGHT = 96, 240, 220, 68, 56
MENU_DIVIDER_X = 380
# 오른쪽 항목 줄: 이름은 왼쪽, 컨트롤은 오른쪽 열에 맞춘다.
CONTENT_X, CONTENT_RIGHT, CONTROL_WIDTH = 440, 1500, 520
CONTROL_X = CONTENT_RIGHT - CONTROL_WIDTH
ROW_Y, ROW_STEP = 220, 88
# 사운드 줄: 컨트롤 열에 슬라이더, 수치, 음소거 토글과 글자를 차례로 놓는다.
VOLUME_TRACK_WIDTH, VOLUME_VALUE_RIGHT = 270, CONTROL_X + 364
MUTE_WIDTH, MUTE_BOX_SIZE, MUTE_LABEL_GAP = 124, 32, 12
CHANNEL_LABELS = {"master": ("마스터", "Master"), "music": ("배경", "Music"), "effects": ("효과음", "Effects"),
                  "voice": ("보이스 (SE)", "Voice (SE)"), "ambient": ("환경 효과", "Ambience")}
FOOTER_Y, FOOTER_WIDTH, FOOTER_HEIGHT = 1000, 176, 56

SECTION_HEADER_OFFSET_PIXELS = 40
SECTION_HEADER_FONT_SIZE = 24
SECTION_HEADER_FONT_ROLE = "settings_section"
TITLE_FONT_ROLE, TITLE_FONT_SIZE = "settings_title", 48
TAB_FONT_ROLE, TAB_FONT_SIZE = "settings_tab", 28

ADV_SKIP_ROW_Y, ADV_SKIP_ROW_STEP, ADV_SPEED_ROW_Y = 236, 60, 490
ADV_SKIP_WIDTH, ADV_SPEED_WIDTH, ADV_AUTO_X = 420, 310, 770
ADV_RIGHT_X = 1200
ADV_FONT_BOX = Rect(ADV_RIGHT_X, 236, 560, 56)
ADV_SIZE_BOX = Rect(ADV_RIGHT_X, 363, 180, 56)
ADV_SLIDER_BOX = Rect(ADV_RIGHT_X, 490, 540, 56)
# 화면 전체 폭이라 대사가 본편과 같은 x 좌표·크기·줄바꿈으로 보인다.
PREVIEW_RECT = Rect(0, 668, 1920, 312)


def _option_buttons(choices, x, y, width):
    gap = 14
    size = (width - (len(choices) - 1) * gap) / len(choices)
    return tuple(Button(action, action, label, Rect(x + i * (size + gap), y, size, 56))
                 for i, (action, label) in enumerate(choices))


class GameSettingsMenu(GraphicsSettingsMenu):
    slider_ids = tuple(f"{channel}_volume" for channel in AUDIO_CHANNELS)

    def __init__(self, store):
        super().__init__(store)
        self.tab = "general"
        self.combo = None
        self.preview = None
        self.mouse = (-1, -1)

    def enable_buttons(self, config):
        super().enable_buttons(config)
        config.font_paths[SECTION_HEADER_FONT_ROLE] = config.font_paths["heading"]
        config.font_sizes[SECTION_HEADER_FONT_ROLE] = SECTION_HEADER_FONT_SIZE
        config.font_paths[TITLE_FONT_ROLE] = config.font_paths["heading"]
        config.font_sizes[TITLE_FONT_ROLE] = TITLE_FONT_SIZE
        config.font_paths[TAB_FONT_ROLE] = config.font_paths["heading"]
        config.font_sizes[TAB_FONT_ROLE] = TAB_FONT_SIZE

    def label(self, ko, en):
        return en if self.saved.language == "en" else ko

    @property
    def ready(self):
        return self.opened and not (self.motion.entering or self.motion.closing)

    @property
    def accept_text(self):
        return bool(self.preview and self.tab == "adv" and self.preview.accept_text)

    def open(self, tab="general"):
        super().open()
        self.tab = tab
        self.combo = None

    def panel_rect(self, config):
        return Rect(0, 0, config.window["width"], config.window["height"])

    def _combo(self, prefix, choices, rect, selected):
        """콤보 머리 버튼과 펼친 상태의 목록 버튼을 만든다."""
        key = f"combo_{prefix.removesuffix('_')}"
        current = next(label for action, label in choices if action in selected)
        options = [Button(action, action, label,
                          Rect(rect.x, rect.y + rect.height + 2 + i * COMBO_OPTION_HEIGHT,
                               rect.width, COMBO_OPTION_HEIGHT))
                   for i, (action, label) in enumerate(choices)] if self.combo == key else []
        return Button(key, key, current, rect), options

    def _adv_buttons(self, selected):
        rows = [Button(f"skip_{key}", f"skip_{key}", self.label(ko, en),
                       Rect(CONTENT_X, ADV_SKIP_ROW_Y + ADV_SKIP_ROW_STEP * i, ADV_SKIP_WIDTH, SWITCH_HEIGHT))
                for i, (key, ko, en) in enumerate(SKIP_SETTINGS)]
        popup = []
        for prefix, speeds, x in (("text_", TEXT_SPEED_LABELS, CONTENT_X), ("auto_", AUTO_SPEED_LABELS, ADV_AUTO_X)):
            head, options = self._combo(prefix, tuple((prefix + key, self.label(ko, en)) for key, ko, en in speeds),
                                        Rect(x, ADV_SPEED_ROW_Y, ADV_SPEED_WIDTH, 56), selected)
            rows.append(head)
            popup += options
        return rows, popup

    def _effect_value(self, name):
        if name == "adv_screen_effects":
            return self.draft.adv.screen_effects
        return getattr(self.draft.effects, name)

    def _effect_buttons(self):
        rows = []
        for index, (name, ko, en) in enumerate(EFFECT_ROWS):
            y = EFFECT_ROW_Y + EFFECT_ROW_STEP * index
            if name.endswith("_percent"):
                choices = tuple((f"fx_{name}={value}", f"{value}%" if value else self.label("끔", "Off"))
                                for value in EFFECT_PERCENTS)
                rows.extend(_option_buttons(choices, CONTROL_X, y, CONTROL_WIDTH))
                continue
            state = self.label("켬", "On") if self._effect_value(name) else self.label("끔", "Off")
            rows.append(Button(f"fx_{name}", f"fx_{name}", state,
                               Rect(CONTROL_X, y + (56 - SWITCH_HEIGHT) / 2, CONTROL_WIDTH, SWITCH_HEIGHT)))
        return rows

    def _perform_effect(self, action):
        name, _, value = action.removeprefix("fx_").partition("=")
        if name == "adv_screen_effects":
            self.draft = replace(self.draft, adv=replace(self.draft.adv, screen_effects=not self.draft.adv.screen_effects))
            if self.preview:
                self.preview.apply_preferences(self.draft.adv)
            return
        changed = int(value) if value else not getattr(self.draft.effects, name)
        self.draft = replace(self.draft, effects=replace(self.draft.effects, **{name: changed}))

    def buttons(self, config):
        layout_buttons = super().buttons(config)
        tabs = tuple(Button(f"tab_{key}", f"tab_{key}", self.label(ko, en),
                            Rect(MENU_X, MENU_ROW_Y + MENU_ROW_STEP * i, MENU_WIDTH, MENU_ROW_HEIGHT))
                     for i, (key, ko, en) in enumerate(TABS))
        footer_x = MENU_X, config.window["width"] - MENU_X - FOOTER_WIDTH
        footer = tuple(replace(button, rect=Rect(x, FOOTER_Y, FOOTER_WIDTH, FOOTER_HEIGHT))
                       for button, x in zip(layout_buttons[-2:], footer_x, strict=True))
        selected = self._selected(config)
        if self.tab == "adv":
            rows, popup = self._adv_buttons(selected)
        elif self.tab == "effects":
            rows, popup = self._effect_buttons(), []
        else:
            rows, popup = [], []
            labels = config.data["graphics_settings"]["labels"]
            listed = frame_pacing_choices(labels) | {
                "ui_theme_": theme_choices(self.saved.language),
                "damage_": (("damage_split", labels.get("damage_split", "최대 96개")),
                            ("damage_sum", labels.get("damage_sum", "전체 합계 1개"))),
            }
            for index, (_, prefix) in enumerate(TAB_ROWS[self.tab]):
                y = ROW_Y + ROW_STEP * index
                if prefix in self.slider_ids:
                    channel = prefix.removesuffix("_volume")
                    # 슬라이더의 버튼 영역이 곧 입력 판정에 쓰는 트랙이다.
                    rows.append(Button(prefix, prefix, self.label(*CHANNEL_LABELS[channel]),
                                       Rect(CONTROL_X, y, VOLUME_TRACK_WIDTH, 56)))
                    rows.append(Button(f"mute_{channel}", f"mute_{channel}", self.label("음소거", "Mute"),
                                       Rect(CONTENT_RIGHT - MUTE_WIDTH, y, MUTE_WIDTH, 56)))
                    continue
                choices = (listed[prefix] if prefix in listed
                           else tuple((button.action, button.label.strip("[]")) for button in layout_buttons[:-2]
                                      if button.action.startswith(prefix)))
                if not choices:
                    continue
                switch = Rect(CONTROL_X, y + (56 - SWITCH_HEIGHT) / 2, CONTROL_WIDTH, SWITCH_HEIGHT)
                if prefix == "vsync_":
                    state = dict(choices)["vsync_on" if self.draft.vsync else "vsync_off"]
                    rows.append(Button("vsync_switch", "vsync_off" if self.draft.vsync else "vsync_on", state, switch))
                elif prefix == "key_hints_toggle":
                    state = (labels.get("on", "켬") if self.draft.show_key_hints else labels.get("off", "끔"))
                    rows.append(Button(prefix, prefix, state, switch))
                elif prefix in COMBO_PREFIXES:
                    head, options = self._combo(prefix, choices, Rect(CONTROL_X, y, CONTROL_WIDTH, 56), selected)
                    rows.append(head)
                    popup += options
                else:
                    rows.extend(_option_buttons(choices, CONTROL_X, y, CONTROL_WIDTH))
        # 펼친 목록은 입력 판정과 그리기에서 모두 맨 위에 오도록 마지막에 둔다.
        return tabs + tuple(rows) + footer + tuple(popup)

    def _selected(self, config):
        draft = self.draft
        width, height = draft.screen_resolution or (config.window["width"], config.window["height"])
        return {f"tab_{self.tab}", f"language_{draft.language}", f"resolution_{width}x{height}",
                f"ui_theme_{draft.ui_theme}",
                f"texture_{draft.texture_quality}", f"upscale_aa_{draft.upscale_aa}",
                f"text_{draft.adv.text_speed}", f"auto_{draft.adv.auto_speed}",
                "damage_sum" if draft.damage_number_single else "damage_split", *frame_pacing_selection(draft),
                *(f"fx_{name}={getattr(draft.effects, name)}" for name, _, _ in EFFECT_ROWS
                  if name.endswith("_percent")),
                *(f"mute_{channel}" for channel in draft.muted_channels)}

    def _switch_states(self):
        options = self.draft.adv.options
        return {"vsync_switch": self.draft.vsync, "key_hints_toggle": self.draft.show_key_hints,
                **{f"fx_{name}": self._effect_value(name) for name, _, _ in EFFECT_ROWS
                   if not name.endswith("_percent")},
                **{f"skip_{key}": getattr(options, key) for key, _, _ in SKIP_SETTINGS}}

    def _in_popup(self, button):
        return bool(self.combo and button.action.startswith(self.combo.removeprefix("combo_") + "_"))

    def pointer(self, kind, x, y, config):
        if self.combo and kind == "down" and not any(
                button.rect.contains(x, y) for button in self.buttons(config)
                if button.button_id == self.combo or self._in_popup(button)):
            # 목록 바깥 클릭은 목록만 닫고 아래 버튼을 누르지 않는다.
            self.combo = None
            self.inputs.reset()
            return None
        return super().pointer(kind, x, y, config)

    def _open_preview(self):
        if self.preview is not None:
            return
        preview = AdvApplication("ko", scene=PREVIEW_SCENE, preferences=self.draft.adv, mute=True, preview=True,
                                 colors=adv_colors(self.draft.ui_theme))
        try:
            preview.enter()
        except BaseException:
            preview.exit()
            raise
        preview.overlay = "settings"
        preview.dialogue_controls.place(ADV_FONT_BOX, ADV_SIZE_BOX, ADV_SLIDER_BOX)
        preview.dialogue_controls.apply = self._apply_style
        preview.dialogue_controls.invalid_size = lambda: self._set_error(
            "글꼴 크기를 18~64로 입력한다.", "Enter a font size from 18 to 64.")
        self.preview = preview

    def close_preview(self):
        if self.preview is not None:
            self.preview.exit()
            self.preview = None

    def _begin_close(self):
        self.combo = None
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
        if action.startswith("combo_"):
            self.combo = None if self.combo == action else action
            return None
        self.combo = None
        if action.startswith("fx_"):
            self._perform_effect(action)
            return None
        if action.startswith("tab_"):
            self.tab = action.removeprefix("tab_")
            self.inputs.reset()
            self.error = None
            if self.tab != "adv":
                self.close_preview()
            return None
        if action.startswith("ui_theme_"):
            self.draft = replace(self.draft, ui_theme=action.removeprefix("ui_theme_"))
            return None
        if action.startswith("mute_"):
            # 목록 순서를 고정해 껐다 켠 값이 저장값과 같게 비교되도록 한다.
            muted = set(self.draft.muted_channels) ^ {action.removeprefix("mute_")}
            self.draft = replace(self.draft, muted_channels=tuple(c for c in AUDIO_CHANNELS if c in muted))
            return None
        if action in ("damage_split", "damage_sum"):
            self.draft = replace(self.draft, damage_number_single=action == "damage_sum")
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
        if self.combo:
            if event.type == pico.SDL_KEYDOWN and event.key == pico.SDLK_ESCAPE:
                self.combo = None
                return True
            if event.type == pico.SDL_WINDOWEVENT and event.window_event == pico.SDL_WINDOWEVENT_FOCUS_LOST:
                self.combo = None
            elif event.type == pico.SDL_MOUSEBUTTONDOWN:
                # 목록이 열린 동안의 클릭은 대화창 입력칸에 넘기지 않고 pointer에서 처리한다.
                return False
        if not self.ready or self.tab != "adv" or self.preview is None:
            return False
        style = self.preview.dialogue_style
        return self.preview.dialogue_controls.handle_event(event, pico, style)

    def draw(self, view, opacity=1):
        screen = self.panel_rect(view.config)
        r, c = view.renderer, view.config.colors
        opacity *= self.motion.opacity
        # 뒤 화면의 타이틀 로고·메뉴 글자가 겹치지 않도록 불투명하게 채운다.
        r.rect(screen, c["background"], opacity)
        labels = view.config.data["graphics_settings"]["labels"]
        r.text(labels["title"], MENU_X, 80, TITLE_FONT_ROLE, c["text"], opacity)
        # ADV 탭은 아래 미리보기가 전체 폭이라 세로 구분선을 그 위에서 끝낸다.
        bottom = PREVIEW_RECT.y - 64 if self.tab == "adv" else FOOTER_Y - 40
        r.rect(Rect(MENU_DIVIDER_X, MENU_ROW_Y, 1, bottom - MENU_ROW_Y), c["line"], opacity)

        selected = self._selected(view.config)
        if self.tab == "adv":
            for label, x, row_y in ((self.label("스킵 설정", "Skip settings"), CONTENT_X, ADV_SKIP_ROW_Y),
                                    (self.label("대사 스크롤링", "Text speed"), CONTENT_X, ADV_SPEED_ROW_Y),
                                    (self.label("AUTO 속도", "AUTO speed"), ADV_AUTO_X, ADV_SPEED_ROW_Y)):
                self._draw_heading(view, label, x, row_y, opacity)
        elif self.tab == "effects":
            self._draw_effect_labels(view, opacity)
        else:
            self._draw_row_labels(view, labels, opacity)

        popup = []
        switches = self._switch_states()
        for button in self.buttons(view.config):
            if self._in_popup(button):
                popup.append(button)
            elif button.action.startswith("tab_"):
                self._draw_tab(view, button, button.action in selected, opacity)
            elif button.action in self.slider_ids:
                self._draw_volume(view, button, opacity)
            elif button.action.startswith("mute_"):
                self._draw_mute(view, button, button.action in selected, opacity)
            elif button.button_id in switches:
                self._draw_switch(view, button, switches[button.button_id], opacity)
            elif button.action.startswith("combo_"):
                self._draw_combo(view, button, opacity)
            else:
                self._draw_button(view, button, button.action in selected, opacity)

        if self.ready and self.tab == "adv" and self.preview:
            preview = self.preview
            self._draw_heading(view, self.label("대화창 미리보기", "Dialogue preview"), MENU_X, PREVIEW_RECT.y, opacity)
            # 두 렌더러의 대기 중인 묶음이 서로의 그리기 순서를 바꾸지 않게 앞뒤에서 비운다.
            r.flush_batch()
            preview.draw_preview(PREVIEW_RECT, transparency_percent=preview.dialogue_controls.slider_value)
            preview.renderer.flush_batch()
            r.rect(Rect(PREVIEW_RECT.x, PREVIEW_RECT.y, PREVIEW_RECT.width, 1), c["line"], opacity)
            self._draw_dialogue_fields(view, opacity)
        if popup:
            self._draw_popup(view, popup, selected, opacity)
        status = self.error or (labels["restart"] if self.requires_restart else "")
        if status:
            r.text(status, screen.width / 2, FOOTER_Y + 18, "small", c["text"], opacity, align="center", max_width=1050)

    def _draw_row_labels(self, view, labels, opacity):
        r, c = view.renderer, view.config.colors
        own = {"language": ("언어", "Language"), "damage": ("피해 숫자 표시", "Damage number display"),
               "ui_theme": ("UI 테마", "UI theme"),
               "key_hints": ("사용키 표시", "Show key hints")}
        own |= {f"{channel}_volume": names for channel, names in CHANNEL_LABELS.items()}
        for index, (key, _) in enumerate(TAB_ROWS[self.tab]):
            label = self.label(*own[key]) if key in own else labels[key]
            y = ROW_Y + ROW_STEP * index
            height = r.text_size(label, SECTION_HEADER_FONT_ROLE)[1]
            r.text(label, CONTENT_X, y + (56 - height) / 2, SECTION_HEADER_FONT_ROLE, c["text"], opacity)
            r.rect(Rect(CONTENT_X, y + 72, CONTENT_RIGHT - CONTENT_X, 1), c["line"], opacity)

    def _draw_effect_labels(self, view, opacity):
        r, c = view.renderer, view.config.colors
        for index, (_, ko, en) in enumerate(EFFECT_ROWS):
            label = self.label(ko, en)
            y = EFFECT_ROW_Y + EFFECT_ROW_STEP * index
            height = r.text_size(label, SECTION_HEADER_FONT_ROLE)[1]
            r.text(label, CONTENT_X, y + (56 - height) / 2, SECTION_HEADER_FONT_ROLE, c["text"], opacity)
            r.rect(Rect(CONTENT_X, y + 62, CONTENT_RIGHT - CONTENT_X, 1), c["line"], opacity)

    def _draw_tab(self, view, button, selected, opacity):
        r, c, accent = view.renderer, view.config.colors, view.ui_accent
        box = button.rect
        hovered = self.inputs.hovered_id == button.button_id
        height = r.text_size(button.label, TAB_FONT_ROLE)[1]
        if selected or hovered:
            r.rect(Rect(box.x, box.y + (box.height - 28) / 2, 3, 28), accent, opacity * (1 if selected else .5))
        color = accent if selected else c["text"] if hovered else c["muted"]
        r.text(button.label, box.x + 22, box.y + (box.height - height) / 2, TAB_FONT_ROLE, color,
               opacity if selected or hovered else opacity * .75)

    def _draw_button(self, view, button, selected, opacity):
        r, c, accent = view.renderer, view.config.colors, view.ui_accent
        box = button.rect
        active = self.inputs.hovered_id == button.button_id
        save = button.action == "settings_save"
        if save or selected or active:
            r.rect(box, accent, opacity * (1.0 if save else .16))
        r.rect(Rect(box.x, box.y + box.height - 2, box.width, 2), accent if selected else c["line"], opacity)
        role = self._option_role(r)
        y = box.y + (box.height - r.text_size(button.label, role)[1]) / 2
        r.text(button.label, box.x + box.width / 2, y, role, c["background"] if save else c["text"],
               opacity, align="center")

    @staticmethod
    def _option_role(renderer):
        return "settings_option" if "settings_option" in renderer.fonts else "heading"

    @staticmethod
    def _draw_heading(view, label, x, control_y, opacity):
        view.renderer.text(label, x, control_y - SECTION_HEADER_OFFSET_PIXELS, SECTION_HEADER_FONT_ROLE,
                           view.config.colors["text"], opacity)

    @staticmethod
    def _draw_field(view, box, focused, opacity):
        r, c = view.renderer, view.config.colors
        r.rect(box, c["panel_surface"], opacity)
        r.rect(box, view.ui_accent if focused else c["line"], opacity, filled=False)

    def _draw_select_box(self, view, box, label, expanded, hovered, opacity):
        r, c, accent = view.renderer, view.config.colors, view.ui_accent
        self._draw_field(view, box, expanded or hovered, opacity)
        role = self._option_role(r)
        y = box.y + (box.height - r.text_size(label, role)[1]) / 2
        r.text(label, box.x + 20, y, role, c["text"], opacity, max_width=box.width - 72)
        x, middle = box.x + box.width - 30, box.y + box.height / 2
        tip = -5 if expanded else 5
        r.filled_triangle((x - 8, middle - tip), (x + 8, middle - tip), (x, middle + tip), accent, opacity)

    def _draw_combo(self, view, button, opacity):
        self._draw_select_box(view, button.rect, button.label, self.combo == button.button_id,
                              self.inputs.hovered_id == button.button_id, opacity)

    def _draw_dialogue_fields(self, view, opacity):
        r, c, accent = view.renderer, view.config.colors, view.ui_accent
        controls, style = self.preview.dialogue_controls, self.preview.dialogue_style
        font_box, size_box, slider = controls.font_box, controls.size_box, controls.slider_box
        for ko, en, box in (("글꼴", "Font", font_box), ("글꼴 크기 (18-64)", "Font size (18-64)", size_box),
                            ("대화창 투명도", "Dialogue transparency", slider)):
            self._draw_heading(view, self.label(ko, en), box.x, box.y, opacity)

        self._draw_select_box(view, font_box, self.preview.dialogue_fonts.catalog[style.font].label,
                              bool(controls.font_rows), font_box.contains(*self.mouse), opacity)
        self._draw_field(view, size_box, controls.editing_size or size_box.contains(*self.mouse), opacity)
        role = self._option_role(r)
        value = controls.size_text if controls.editing_size else str(style.font_size)
        height = r.text_size("0", role)[1]
        x, y = size_box.x + 20, size_box.y + (size_box.height - height) / 2
        if controls.editing_size and controls.size_selected:
            r.rect(Rect(x - 3, y, r.text_size(value, role)[0] + 6, height), accent, opacity * .3)
        r.text(value, x, y, role, c["text"], opacity)
        if controls.editing_size and not controls.size_selected:
            caret_x = x + r.text_size(value[:controls.size_cursor], role)[0]
            r.line(caret_x, y, caret_x, y + height, accent, opacity)

        percent = style.transparency_percent if controls.slider_value is None else controls.slider_value
        track = controls.slider_track()
        self._draw_slider(view, track, percent, opacity)
        r.text(f"{percent}%", slider.x + slider.width + 80, slider.y + (slider.height - height) / 2, role,
               c["text"], opacity, align="right")

        if controls.font_rows:
            self._draw_font_popup(view, controls, style, opacity)

    def _draw_font_popup(self, view, controls, style, opacity):
        r, c, accent = view.renderer, view.config.colors, view.ui_accent
        frame, role = controls.font_popup, self._option_role(view.renderer)
        r.rect(frame, c["panel_surface"], opacity)
        for key, name, row, focused in controls.visible_font_rows():
            if key == style.font or focused or row.contains(*self.mouse):
                r.rect(row, accent, opacity * .22)
            if key == style.font:
                r.rect(Rect(row.x, row.y, 4, row.height), accent, opacity)
            y = row.y + (row.height - r.text_size(name, role)[1]) / 2
            r.text(name, row.x + 20, y, role, c["text"], opacity, max_width=row.width - 40)
        thumb = controls.font_scroll_thumb()
        if thumb:
            r.rect(thumb, accent, opacity)
        r.rect(frame, accent, opacity, filled=False)

    @staticmethod
    def _draw_slider(view, track, percent, opacity):
        r, c, accent = view.renderer, view.config.colors, view.ui_accent
        y = track.y + track.height / 2
        x = track.x + track.width * percent / 100
        r.rect(Rect(track.x, y - 2, track.width, 4), c["line"], opacity)
        if percent:
            r.rect(Rect(track.x, y - 2, x - track.x, 4), accent, opacity)
        r.rect(Rect(x - 5, y - 11, 10, 22), accent, opacity)

    def _draw_popup(self, view, buttons, selected, opacity):
        r, c, accent = view.renderer, view.config.colors, view.ui_accent
        first, last = buttons[0].rect, buttons[-1].rect
        frame = Rect(first.x, first.y, first.width, last.y + last.height - first.y)
        r.rect(frame, c["panel_surface"], opacity)
        role = self._option_role(r)
        for button in buttons:
            box = button.rect
            if button.action in selected or self.inputs.hovered_id == button.button_id:
                r.rect(box, accent, opacity * .22)
            if button.action in selected:
                r.rect(Rect(box.x, box.y, 4, box.height), accent, opacity)
            y = box.y + (box.height - r.text_size(button.label, role)[1]) / 2
            r.text(button.label.strip("[]"), box.x + 20, y, role, c["text"], opacity)
        r.rect(frame, accent, opacity, filled=False)

    def _draw_mute(self, view, button, muted, opacity):
        r, c, accent = view.renderer, view.config.colors, view.ui_accent
        area = button.rect
        # 글자까지 누를 수 있도록 버튼 영역은 넓게 두고 왼쪽에 네모 토글을 그린다.
        box = Rect(area.x, area.y + (area.height - MUTE_BOX_SIZE) / 2, MUTE_BOX_SIZE, MUTE_BOX_SIZE)
        hovered = self.inputs.hovered_id == button.button_id
        r.rect(box, c["panel_surface"], opacity)
        r.rect(box, accent if muted or hovered else c["line"], opacity, filled=False)
        if muted:
            r.rect(Rect(box.x + 7, box.y + 7, box.width - 14, box.height - 14), accent, opacity)
        role = self._option_role(r)
        y = area.y + (area.height - r.text_size(button.label, role)[1]) / 2
        r.text(button.label, box.x + box.width + MUTE_LABEL_GAP, y, role, c["text"], opacity)

    def _draw_switch(self, view, button, enabled, opacity):
        r, c, accent = view.renderer, view.config.colors, view.ui_accent
        # 오른쪽 글자까지 누를 수 있도록 버튼 영역은 넓게 두고 왼쪽에 스위치를 그린다.
        box = Rect(button.rect.x, button.rect.y, SWITCH_WIDTH, button.rect.height)
        r.rect(box, accent if enabled else c["panel_surface"], opacity)
        r.rect(box, accent if enabled or self.inputs.hovered_id == button.button_id else c["line"],
               opacity, filled=False)
        size = box.height - 12
        x = box.x + box.width - size - 6 if enabled else box.x + 6
        r.rect(Rect(x, box.y + 6, size, size), c["background"] if enabled else accent, opacity)
        role = self._option_role(r)
        y = box.y + (box.height - r.text_size(button.label, role)[1]) / 2
        r.text(button.label, box.x + box.width + 20, y, role, c["text"], opacity)

    def _draw_volume(self, view, button, opacity):
        r, c = view.renderer, view.config.colors
        box = button.rect
        channel = button.action.removesuffix("_volume")
        value = getattr(self.draft, f"{channel}_volume_percent")
        # 이 채널이나 마스터를 음소거한 줄은 흐리게 보여 준다. 값은 계속 바꿀 수 있다.
        silent = self.draft.output_scale(channel) == 0
        self._draw_slider(view, box, value, opacity * (.4 if silent else 1))
        role = self._option_role(r)
        height = r.text_size("0", role)[1]
        r.text(f"{value}%", VOLUME_VALUE_RIGHT, box.y + (box.height - height) / 2, role,
               c["muted" if silent else "text"], opacity, align="right")


class GameUiView(UiV2View):
    def graphics_settings(self, menu, opacity=1):
        if self._panel_probe is None:
            self.renderer.flush_batch()
            menu.draw(self, opacity)
