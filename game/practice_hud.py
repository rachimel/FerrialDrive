"""전투 연습용 HUD. 본편의 설정 화면·UI 테마를 연결하되 ADV 설정은 비활성화한다.

타이틀 메뉴·크레딧·ADV 진행은 연결하지 않는다. import만으로 창을 열지 않는다.
"""

from dataclasses import replace
from pathlib import Path

from ferrial_drive.ui.movement_hud import MovementHud
from .menu_language import ENGLISH_SETTINGS, MENU_LABELS
from .settings_menu import GameSettingsMenu, GameUiView
from .ui_theme import apply_hud_theme


PLAYER_HUD_PRESET = Path(__file__).resolve().parent / "player_hud.json"
DISABLED_TABS = ("adv",)
DISABLED_TAB_OPACITY = .3


class PracticeSettingsMenu(GameSettingsMenu):
    """본편 설정 화면. 비활성 탭은 자리를 남기고 흐리게 그리며 선택할 수 없다."""

    def open(self, tab="general"):
        super().open("general" if tab in DISABLED_TABS else tab)

    def perform(self, action):
        if action.removeprefix("tab_") in DISABLED_TABS:
            return None
        return super().perform(action)

    def _draw_tab(self, view, button, selected, opacity):
        if button.action.removeprefix("tab_") not in DISABLED_TABS:
            super()._draw_tab(view, button, selected, opacity)
            return
        renderer, box = view.renderer, button.rect
        height = renderer.text_size(button.label, "settings_tab")[1]
        renderer.text(button.label, box.x + 22, box.y + (box.height - height) / 2, "settings_tab",
                      view.config.colors["muted"], opacity * DISABLED_TAB_OPACITY)


class PracticeHud(MovementHud):
    view_type = GameUiView

    def __init__(self, config_path, preset_path, **options):
        super().__init__(config_path, preset_path, **options)
        layout = self.config.data["graphics_settings"]
        layout["language_selection"] = True
        layout.setdefault("upscale_aa_row_y_pixels", 385)
        layout.setdefault("effects_volume_row_y_pixels", 516)
        layout["labels"]["upscale_aa"] = "월드 안티앨리어싱"
        for key, label in (("smaa", "SMAA"), ("effects_volume", "효과음 음량")):
            layout["labels"].setdefault(key, label)
        self.korean_settings_labels = layout["labels"].copy()
        self.graphics_settings = PracticeSettingsMenu(self.graphics_settings.store)
        self.graphics_settings.enable_buttons(self.config)
        self._apply_saved_interface()

    def _apply_saved_interface(self):
        saved = self.graphics_settings.saved
        text = MENU_LABELS[saved.language]
        self.config.labels["pause_heading"] = text["pause"]
        self.config.data["graphics_settings"]["labels"] = (
            self.korean_settings_labels | ENGLISH_SETTINGS if saved.language == "en"
            else self.korean_settings_labels.copy())
        self.config.buttons["pause"] = tuple(replace(button, label=text.get(button.action, button.label))
                                             for button in self.config.buttons["pause"])
        apply_hud_theme(self, saved.ui_theme)

    def enter(self):
        super().enter()
        # 교전 로딩이 HUD의 에너지 색을 덮어쓴 뒤이므로 화면 준비 후 다시 적용한다.
        self._apply_saved_interface()

    def reset_training(self):
        super().reset_training()
        # 본편 HUD 구성에는 대사가 없으므로 대화창을 닫아 둔다.
        self.dialogue_motion.reset(opened=False)
        self.state = replace(self.state, dialogue=None)

    def pointer(self, event, pico, paused):
        action = super().pointer(event, pico, paused)
        if action == "settings_saved":
            self._apply_saved_interface()
        return action
