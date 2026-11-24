"""본편 타이틀, ADV 스크립트와 훈련 교전을 실행한다."""

from dataclasses import replace
from hashlib import sha256
from math import sin, tau
from pathlib import Path
from time import perf_counter, sleep

from ferrial_drive.adv_campaign import AdvCampaign
from ferrial_drive.adv_storage import AdvStorage
from ferrial_drive.combat.encounter_application import EncounterApplication
from ferrial_drive.continuation import ContinueSession
from ferrial_drive.ui.components import Button, Rect
from ferrial_drive.animation import smooth_step
from ferrial_drive.runtime import poll_events
from ferrial_drive.ui.adv_application import AdvApplication, SAVE_DIR
from ferrial_drive.ui.loading import LoadingCancelled
from ferrial_drive.ui_v2.movement_hud import MovementHud
from ferrial_drive.ui_v2.title_menu import submenu_buttons
from .settings_menu import GameSettingsMenu, GameUiView
from .title_background import TitleBackground
from .title_music import TitleMusic


GAME_DIRECTORY = Path(__file__).resolve().parent
TRAINING_MOVEMENT_CONFIG = GAME_DIRECTORY.parent / "samples/sword_movement/movement_config.json"
EXIT_FADE_SECONDS = 0.5
NEW_GAME_FADE_SECONDS = 2.0
NEW_GAME_SILENCE_SECONDS = 2.0
NEW_GAME_SHAKE_SETTLE_SECONDS = 0.35
NEW_GAME_SHAKE_PIXELS = (32, 16)
NEW_GAME_SHAKE_HZ = (11, 17)
CAMPAIGN_PATH = GAME_DIRECTORY.parent / "docs/tutorial/campaign.json"
CAMPAIGN_SAVE_DIR = GAME_DIRECTORY.parent / "data/local/adv/campaign"
ENCOUNTER_RESULT_SECONDS = 0.65


class GameHud(MovementHud):
    view_type = GameUiView

    def __init__(self, config_path, preset_path, **options):
        super().__init__(config_path, preset_path, initial_scene="menu",
                         continuation=ContinueSession(mode="game"), **options)
        title = self.config.data["title_menu"]
        title["version_label"] = "VER. PRE_DEMO"
        title["hover_seconds"] = .10
        title["duration_seconds"] = .14
        self.credits_open = False
        self.menu_audio = None
        self.entry_sound_pending = False
        buttons = self.title_menu_motion.base_buttons
        exit_button = next(button for button in buttons if button.action == "quit")
        credit = Button("credits", "credits", "CREDIT", exit_button.rect)
        self.title_menu_motion.base_buttons = tuple(
            replace(button, rect=button.rect.translated(0, button.rect.height * 1.3))
            if button is exit_button else button for button in buttons) + (credit,)
        self.config.buttons["menu"] = self.title_menu_motion.buttons
        for row in title["submenu_buttons"]:
            if row["action"] == "new_game":
                row["enabled"] = True
        self.title_menu_motion.submenu = submenu_buttons(title)
        layout = self.config.data["graphics_settings"]
        layout["language_selection"] = True
        layout.setdefault("upscale_aa_row_y_pixels", 385)
        layout.setdefault("effects_volume_row_y_pixels", 516)
        for key, label in (("upscale_aa", "기체 확대 안티앨리어싱"), ("smaa", "SMAA"), ("effects_volume", "효과음 음량")):
            layout["labels"].setdefault(key, label)
        self.korean_settings_labels = layout["labels"].copy()
        self.graphics_settings = GameSettingsMenu(self.graphics_settings.store)
        self.graphics_settings.enable_buttons(self.config)
        self.apply_language(self.graphics_settings.saved.language)

    def apply_language(self, language):
        from .menu_language import ENGLISH_SETTINGS, MENU_LABELS
        text = MENU_LABELS[language]
        self.config.labels["pause_heading"] = text["pause"]
        layout = self.config.data["graphics_settings"]
        layout["labels"] = (self.korean_settings_labels | ENGLISH_SETTINGS
                            if language == "en" else self.korean_settings_labels.copy())
        self.config.buttons["pause"] = tuple(replace(b, label=text[b.action]) for b in self.config.buttons["pause"])
        motion = self.title_menu_motion
        motion.base_buttons = tuple(replace(b, label=text[b.action]) for b in motion.base_buttons)
        for row in motion.settings["submenu_buttons"]:
            row["label"] = text[row["action"]]
        motion.submenu = submenu_buttons(motion.settings)
        self.config.buttons["menu"] = motion.buttons

    def reset_training(self):
        super().reset_training()
        self.dialogue_motion.reset(opened=False)
        self.state = replace(self.state, dialogue=None)

    def pointer(self, event, pico, paused):
        if self.credits_open:
            if ((event.type == pico.SDL_KEYDOWN and event.key == pico.SDLK_ESCAPE)
                    or (event.type == pico.SDL_MOUSEBUTTONUP and event.button == pico.SDL_BUTTON_LEFT)):
                self.credits_open = False
                self.inputs.reset()
            return None
        title_input = self.scene == "menu" and not self.graphics_settings.opened
        previous_hover = self.inputs.hovered_id
        action = super().pointer(event, pico, paused)
        if action == "settings_saved":
            self.apply_language(self.graphics_settings.saved.language)
        if title_input and action:
            self.entry_sound_pending = action in ("new_game", "continue", "load")
        if title_input and self.menu_audio:
            if event.type == pico.SDL_MOUSEMOTION and self.inputs.hovered_id and self.inputs.hovered_id != previous_hover:
                self.menu_audio.play("btn_hover")
            if event.type == pico.SDL_MOUSEBUTTONUP and action:
                self.menu_audio.play("btn_click")
        if action == "credits":
            self.credits_open = True
            self.inputs.reset()
            return None
        return action


class GameApplication(EncounterApplication):
    hud_type = GameHud
    debug_controls = False
    reload_on_exit = False

    def create_loading_screen(self, pico, settings):
        if self.skip_splash:
            return None
        from .splash import GameSplash
        return GameSplash(pico, self.window_size, draw_title=self._draw_splash_title)

    def __init__(self, *, adv_script=CAMPAIGN_PATH, adv_save_dir=None, **options):
        super().__init__(TRAINING_MOVEMENT_CONFIG,
                         encounter_path=GAME_DIRECTORY / "training_encounter.json", **options)
        self.config["hud"]["preset"] = str(GAME_DIRECTORY / "player_hud.json")
        self.grid = False
        self.title_background = TitleBackground()
        self.title_music = TitleMusic()
        self.exit_fade_started = False
        self.skip_splash = False
        self.splash_title_open = False
        self.new_game_started_at = None
        self.new_game_black_at = None
        script_path = Path(adv_script).resolve()
        self.campaign = AdvCampaign(script_path)
        if options.get("settings_file") is None:
            try:
                scene = self.campaign.routes[self.campaign.start].scene
                self.settings_store.adv_defaults = AdvStorage(SAVE_DIR, scene).load_preferences()
            except (OSError, ValueError):
                pass
            self.game_settings = self.settings_store.load()
        if adv_save_dir is not None:
            self.adv_save_dir = Path(adv_save_dir)
        elif script_path == CAMPAIGN_PATH.resolve():
            self.adv_save_dir = CAMPAIGN_SAVE_DIR
        else:
            script_key = sha256(str(script_path).encode("utf-8")).hexdigest()[:16]
            self.adv_save_dir = CAMPAIGN_SAVE_DIR / "scripts" / script_key
        self.adv = None
        self.encounter_route = None
        self.result_seconds = 0.0

    @property
    def accept_text(self):
        return bool(self.hud and self.hud.graphics_settings.accept_text)

    def on_reload(self):
        self.skip_splash = True

    def _enter_resources(self):
        self._enter_ui_resources()
        if not self.mute:
            from ferrial_drive.audio.effects import SoundEffects
            self.hud.menu_audio = SoundEffects(GAME_DIRECTORY / "title_sound_bank.json",
                GAME_DIRECTORY.parent / "data/source/audio/sources/UI_SE",
                volume=self.effects_volume(self.game_settings), channels=8, warn_missing_files=False)
        self.draw_scene()

    def _draw_splash_title(self, opening):
        self.splash_title_open = opening >= 1.0
        self.draw_scene(title_opening=opening)

    def _fade_to_black(self, draw_frame, renderer):
        self.exit_fade_started = True
        screen = Rect(0, 0, *self.window_size)
        start = perf_counter()
        while True:
            for _ in poll_events(self.pico):
                pass
            opacity = smooth_step((perf_counter() - start) / EXIT_FADE_SECONDS)
            if opacity < 1:
                draw_frame()
                renderer.rect(screen, "#000000", opacity)
            else:
                renderer.clear("#000000")
            self.pico.SDL_RenderPresent(self.pico.renderer)
            if opacity >= 1:
                return
            sleep(1 / 60)

    def loading_progress(self, progress, label):
        try:
            super().loading_progress(progress, label)
        except LoadingCancelled:
            self._fade_to_black(self.loading.draw_last, self.loading.renderer)
            raise

    def exit(self):
        try:
            if not self.reload_on_exit:
                if self.combat_collection:
                    self.combat_collection.make_screen = None
                if not self.running and not self.exit_fade_started and self.renderer:
                    self._fade_to_black(self.draw, self.renderer)
        finally:
            try:
                self._close_adv()
                self.title_music.close()
                if self.hud:
                    self.hud.graphics_settings.close_preview()
                if self.hud and self.hud.menu_audio:
                    self.hud.menu_audio.close()
                if self.title_background.shade:
                    self.title_background.close(self.pico)
            finally:
                super().exit()

    def _prepare_encounter(self):
        if self.encounter_view is not None:
            return
        self.title_music.close()
        self.loading = super().create_loading_screen(self.pico, self.config["loading"])
        try:
            self.loading_progress(0, "교전 준비")
            super()._enter_resources()
            self.encounter_view.show_test_status = False
        except LoadingCancelled:
            self.running = False
        finally:
            self.loading.close()
            self.loading = None

    def _play_adv(self, scene_id):
        scene = self.campaign.routes[scene_id].scene
        if self.adv is not None:
            self.adv.set_scene(scene, self.adv.playback.language)
            return
        adv = AdvApplication(self.game_settings.language, scene=scene, scenes=self.campaign.scenes,
                             save_dir=self.adv_save_dir, mute=self.mute, preferences=self.game_settings.adv,
                             open_settings=lambda: self.hud.graphics_settings.open("adv"))
        try:
            adv.enter()
        except BaseException:
            adv.exit()
            raise
        self.adv = adv

    def _close_adv(self):
        if self.adv is not None:
            self.adv.exit()
            self.adv = None

    def _return_to_title(self):
        self._close_adv()
        self.encounter_route = None
        self.paused = False
        if self.combat_collection and self.combat_collection.pending_collection:
            self.combat_collection.make_screen = None
            self.reload_on_exit = True
            self.running = False
        else:
            self.hud.scene = "menu"
            self.hud.inputs.reset()
            self.hud.title_menu_motion.reset()
            self.title_background.elapsed = 0.0
            self.splash_title_open = False

    def _update_adv(self, delta_seconds):
        if self.hud.graphics_settings.opened:
            self.hud.graphics_settings.update(delta_seconds)
            return
        self.adv.update(delta_seconds)
        if self.adv.leave_requested:
            self._return_to_title()
        elif self.adv.finished:
            route = self.campaign.routes[self.adv.playback.scene.scene_id]
            if route.encounter:
                self._close_adv()
                self._start_encounter(route)
            elif route.next_scene:
                self._play_adv(route.next_scene)
            else:
                self._return_to_title()

    def _start_encounter(self, route):
        self._prepare_encounter()
        if not self.running:
            return
        self.reset()
        self.paused = False
        self.hud.scene = "combat"
        self.hud.entry_sound_pending = True
        self.encounter_route = route
        self.result_seconds = 0.0

    def update(self, delta_seconds):
        if self.new_game_started_at is not None:
            now = perf_counter()
            if self.new_game_black_at is not None:
                if now - self.new_game_black_at >= NEW_GAME_SILENCE_SECONDS:
                    self.new_game_started_at = self.new_game_black_at = None
                return
            if now - self.new_game_started_at >= NEW_GAME_FADE_SECONDS:
                self.title_music.close()
                if self.hud.menu_audio:
                    self.hud.menu_audio.stop()
                self._play_adv(self.campaign.start)
                self.adv.menu_progress = 1.0
                self.new_game_black_at = perf_counter()
                return
        if self.adv is not None:
            self._update_adv(delta_seconds)
            return
        if self.hud.menu_audio:
            self.hud.menu_audio.set_volume(self.effects_volume(self.game_settings))
            self.hud.menu_audio.update(delta_seconds)
        if self.hud.scene == "combat" and self.encounter_view is not None and self.hud.entry_sound_pending:
            if self.hud.menu_audio:
                self.hud.menu_audio.play("start")
            self.hud.entry_sound_pending = False
        if self.hud.scene == "menu":
            if self.title_background.elapsed == 0 and self.hud.menu_audio:
                self.title_music.start(self.hud.menu_audio.mixer)
            hovered = None if self.hud.graphics_settings.opened or self.hud.credits_open else self.hud.inputs.hovered_id
            button = next((b for b in self.hud.config.buttons["menu"] if b.button_id == hovered), None) if hovered else None
            self.title_background.update(min(delta_seconds, .1), button)
        if self.encounter_view is None:
            self.hud.update(self.controller, min(delta_seconds, 0.1), paused=False, interpolation=False)
            return
        super().update(delta_seconds)
        if (self.encounter_route and self.hud.scene == "combat" and self.encounter_finished()
                and not (self.paused or self.hud.blocking or getattr(self, "casting_ultimate", False))):
            self.result_seconds += delta_seconds
            if self.result_seconds >= ENCOUNTER_RESULT_SECONDS:
                route = self.encounter_route
                self.encounter_route = None
                target = route.next_scene if self.encounter.result == "victory" else route.on_defeat
                if target:
                    if self.combat_collection:
                        self.combat_collection.set_combat(False)
                    self._play_adv(target)
                else:
                    self._return_to_title()

    def draw(self):
        if self.new_game_started_at is not None:
            if self.new_game_black_at is not None:
                elapsed_seconds = perf_counter() - self.new_game_black_at
                remaining_seconds = NEW_GAME_SILENCE_SECONDS - elapsed_seconds
                strength = smooth_step(remaining_seconds / NEW_GAME_SHAKE_SETTLE_SECONDS)
                offset = tuple(strength * pixels * sin(tau * frequency_hz * elapsed_seconds)
                               for pixels, frequency_hz in zip(NEW_GAME_SHAKE_PIXELS, NEW_GAME_SHAKE_HZ))
                self.adv.draw_intro_menu(offset)
            else:
                opacity = smooth_step((perf_counter() - self.new_game_started_at) / NEW_GAME_FADE_SECONDS)
                self.draw_scene()
                self.renderer.rect(Rect(0, 0, *self.window_size), "#000000", opacity)
            return
        if self.adv is not None:
            self.adv.draw()
            menu = self.hud.graphics_settings
            if menu.opened:
                self.hud.view.graphics_settings(menu)
            return
        if self.encounter_view is None:
            self.draw_scene()
            return
        super().draw()

    def perform_hud_action(self, action):
        if action != "new_game":
            return super().perform_hud_action(action)
        if self.new_game_started_at is None:
            self.encounter_route = None
            self.hud.entry_sound_pending = False
            self.new_game_started_at = perf_counter()

    def handle_event(self, event):
        menu = self.hud.graphics_settings
        if event.type == self.pico.SDL_KEYDOWN and event.key == self.pico.SDLK_F10:
            self.running = False
            return
        if self.new_game_started_at is not None:
            return
        if menu.opened:
            if menu.handle_widgets(event, self.pico):
                return
            if event.type == self.pico.SDL_KEYDOWN and event.key == self.pico.SDLK_ESCAPE:
                menu.cancel()
            elif self.hud.pointer(event, self.pico, self.paused) == "settings_saved" and self.adv:
                self.adv.apply_preferences(menu.saved.adv)
                if menu.saved.language != self.adv.playback.language:
                    self.adv.set_language(menu.saved.language)
            return
        if self.adv is not None:
            self.adv.handle_event(event)
            return
        was_in_combat = self.hud.scene == "combat"
        super().handle_event(event)
        if self.hud.scene == "combat" and self.encounter_view is None and self.running:
            self._prepare_encounter()
        if was_in_combat and self.hud.scene == "menu":
            self._return_to_title()

    def draw_scene(self, *, preview_due=False, title_opening=None):
        if self.hud.scene == "menu" and not self.hud.transition.active:
            w, h = self.window_size
            self.title_background.draw(self.hud.view, w, h)
            if self.hud.credits_open:
                self.renderer.rect(Rect(0, 0, w, h), "#121419", .87)
                self.renderer.text("CREDIT", w / 2, h * .35, "title_menu", "#FFFFFF", align="center")
                self.renderer.text("Atlas — Prismatic Tone", w / 2, h * .49, "title_menu", "#FFFFFF", align="center")
                self.renderer.text("UI Sound Effects — OtoLogic", w / 2, h * .56, "title_version", "#FFFFFF", align="center")
                back = "Click or press Esc to return" if self.game_settings.language == "en" else "클릭 또는 Esc로 돌아가기"
                self.renderer.text(back, w / 2, h * .64,
                                   "title_version", "#C4CCD0", align="center")
            else:
                self.hud.draw(self.mouse, None)
            if title_opening is not None or not self.splash_title_open:
                self.title_background.draw_overlay(self.hud.view, w, h, opening=title_opening)
            return 0, 0, None
        return super().draw_scene(preview_due=preview_due)
