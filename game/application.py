"""본편 타이틀, ADV 스크립트와 훈련 교전을 실행한다."""

from contextlib import ExitStack
from dataclasses import dataclass, replace
from hashlib import sha256
from math import sin, tau
from pathlib import Path
from time import perf_counter, sleep

from ferrial_drive.adv_campaign import AdvCampaign
from ferrial_drive.adv_scene import AdvBeat, AdvPlayback, AdvScene
from ferrial_drive.adv_storage import AdvStorage
from ferrial_drive.combat.balance_csv import load_default_balance
from ferrial_drive.combat.encounter_application import EncounterApplication
from ferrial_drive.combat.enemy_drop import EnemyDrops
from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.continuation import ContinueSession
from ferrial_drive.level.camera_tour import CameraTour
from ferrial_drive.level.training_run import (GRADED_EVENTS, TrainingRun, load_checkpoint_placements,
                                              load_training_checkpoints, load_training_objectives,
                                              load_training_placements)
from ferrial_drive.training_reactions import TrainingReactions, load_reactions
from ferrial_drive.ui.components import Button, Rect
from ferrial_drive.animation import exponential_out, smooth_step
from ferrial_drive.runtime import poll_events
from ferrial_drive.ui.adv_application import AdvApplication, SAVE_DIR
from ferrial_drive.ui.course_marker import REACH_FLASH_SECONDS, draw_course_markers, draw_reach_flash
from ferrial_drive.ui.energy import EnergyCharge
from ferrial_drive.ui.hud_view import HUD_PARTS
from ferrial_drive.combat.key_bindings import MOVE_TOKENS
from ferrial_drive.level.training_lessons import LessonBoard, load_lessons
from ferrial_drive.ui.lesson_motion import LessonMotion, LessonShot
from ferrial_drive.ui.lesson_popup import card_keep_out, draw_lesson_modal, draw_practice_card, load_clip
from ferrial_drive.ui.objective_panel import draw_objective_panel, draw_panel_notice, view_panel_rect
from ferrial_drive.ui.loading import LoadingCancelled
from ferrial_drive.ui.movement_hud import MovementHud
from ferrial_drive.ui.title_menu import advance_menu_hover, submenu_buttons
from .boot_loading import BootLoading, capture_screen
from .settings_menu import GameSettingsMenu, GameUiView
from .title_background import RETURN_INTRO_RATE, TitleBackground
from .title_intro import INPUT_READY_SECONDS
from .credits import CreditRoll
from .title_music import COMBAT_MUSIC, TitleMusic
from .ui_theme import adv_colors, apply_hud_theme


GAME_DIRECTORY = Path(__file__).resolve().parent
TUTORIAL_MAP = GAME_DIRECTORY / "tutorial_map.json"
# 조작 데모 영상(`automate/tutorial_demo.py`가 만든다). 없으면 팝업은 설명과 키만 보인다.
TUTORIAL_DEMO_DIRECTORY = GAME_DIRECTORY.parent / "data/runtime/tutorial_demos"
LESSON_TEXT = {"ko": ("확인", "H  크게 보기", "카드의 동작을 모두 해내면 완료됩니다"),
               "en": ("OK", "H  Enlarge", "Perform every action on the card to finish")}
# 교전 위 ADV 창의 읽음 기록이 실제 씬과 섞이지 않게 쓰는 씬 이름
TRAINING_ADV_SCENE_ID = "scene_04_training"
# 맵에서 플레이하는 씬의 대본에서 웨이브 진행 항목을 켜는 조건 이름. 일반 ADV 재생에서는 건너뛴다.
MAP_SCRIPT_FLAGS = ("scripted_waves",)
# 훈련 반항 등급(1 약간, 2 심함)에 따라 맵 씬 대본에서 켜는 조건 이름. 평가장 추가 적은 맵 스폰의 min_rebellion이다.
REBELLION_FLAGS = {1: "rebellion_mild", 2: "rebellion_severe"}
# 모의전 패배로 반항 등급을 내린 뒤 재도전할 때 켜는 조건 이름.
REBELLION_EASED_FLAG = "rebellion_eased"
# 교전을 멈추지 않는 자동 진행 대사에서 대화창 배경 그라데이션 진하기 배율
TRAINING_AUTO_SHADE = 0.45
# 체크포인트 저장 알림의 표시 시간과 끝에서 사라지는 시간(초)
CHECKPOINT_NOTICE_SECONDS = 2.5
# Break 훈련을 마친 적을 일으켜 세우기까지 Break 모습을 보여 주는 시간(초)
BREAK_RECOVER_DELAY_SECONDS = 0.8
# Ctrl을 누르고 있을 때 지시 대사를 한 줄씩 넘기는 간격(초)
BRIEF_SKIP_INTERVAL_SECONDS = 0.1
# 맵 훈련에서 단계별로 드러내는 HUD 부분. 필살기와 로드아웃 전환 표시는 훈련 내내 숨긴다.
TRAINING_UNLOCK_PARTS = {
    "core": {"resources"},
    "ranged": {"weapons", "ranged_card", "targets", "counters", "damage"},
    "melee": {"melee_card", "swap_slot", "minimap", "radar"},
    "move": set(), "guard": set(), "counter": set(), "assault": set(), "overdrive": set(),
}
TRAINING_LOCKED_PARTS = {"ultimate", "loadout_tabs"}
# 맵 훈련에서 각 조작을 여는 단계. 로드아웃 전환·필살기는 훈련 내내 막는다.
TRAINING_ACTION_UNLOCKS = {"move": "move", "attack": "ranged", "lock": "ranged", "swap": "melee",
                           "guard": "guard", "overdrive": "overdrive", "assault": "assault"}
CHECKPOINT_NOTICE_FADE_SECONDS = 0.5
TRAINING_MOVEMENT_CONFIG = GAME_DIRECTORY.parent / "samples/sword_movement/movement_config.json"
EXIT_FADE_SECONDS = 0.5
NEW_GAME_FADE_SECONDS = 2.0
NEW_GAME_STILL_SECONDS = 1.0
NEW_GAME_TREMBLE_SECONDS = 1.0
NEW_GAME_TREMBLE_SETTLE_SECONDS = 0.22
NEW_GAME_TREMBLE_PIXELS = 16
NEW_GAME_TREMBLE_HZ = 17
CAMPAIGN_PATH = GAME_DIRECTORY.parent / "game/scenes/campaign.json"
CAMPAIGN_SAVE_DIR = GAME_DIRECTORY.parent / "data/local/adv/campaign"
ENCOUNTER_RESULT_SECONDS = 0.65
# 크레딧 아래 안내 문구 띠의 높이와 휠 한 칸의 이동량(px)
CREDIT_FOOTER_PIXELS = 96
CREDIT_WHEEL_PIXELS = 72


@dataclass
class GameRenderSession:
    combat_driver: str
    driver: str = ""
    adv_scene_id: str | None = None
    encounter_scene_id: str | None = None
    intro_pending: bool = False

    def __post_init__(self):
        self.driver = self.combat_driver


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
        self.credit_roll = CreditRoll()
        self.menu_audio = None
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
        layout["labels"]["upscale_aa"] = "월드 안티앨리어싱"
        for key, label in (("smaa", "SMAA"), ("effects_volume", "효과음 음량")):
            layout["labels"].setdefault(key, label)
        self.korean_settings_labels = layout["labels"].copy()
        self.graphics_settings = GameSettingsMenu(self.graphics_settings.store)
        self.graphics_settings.enable_buttons(self.config)
        self.apply_language(self.graphics_settings.saved.language)
        self.apply_ui_theme(self.graphics_settings.saved.ui_theme)

    def apply_ui_theme(self, theme_id):
        self.ui_theme = theme_id
        apply_hud_theme(self, theme_id)

    def enter(self, *args, **kwargs):
        super().enter(*args, **kwargs)
        # 교전 로딩이 HUD의 에너지 색을 덮어쓴 뒤이므로 화면 준비 후 다시 적용한다.
        self.apply_ui_theme(self.ui_theme)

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
            if event.type == pico.SDL_MOUSEWHEEL:
                self.credit_roll.scroll(-event.y * CREDIT_WHEEL_PIXELS)
                return None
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
            self.apply_ui_theme(self.graphics_settings.saved.ui_theme)
        if title_input and self.menu_audio:
            if event.type == pico.SDL_MOUSEMOTION and self.inputs.hovered_id and self.inputs.hovered_id != previous_hover:
                self.menu_audio.play("btn_hover")
            # 새 게임은 클릭음 대신 시작음을 낸다. 교전 진입 효과음은 미정이라 따로 내지 않는다.
            if action == "new_game":
                self.menu_audio.play("start")
            elif event.type == pico.SDL_MOUSEBUTTONUP and action:
                self.menu_audio.play("btn_click")
        if action == "credits":
            self.credits_open = True
            self.credit_roll.reset()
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
        return GameSplash(pico, self.window_size, draw_title=self._draw_splash_title,
                          blur_renderer=lambda: self.renderer)

    def __init__(self, *, adv_script=CAMPAIGN_PATH, adv_save_dir=None, render_session=None, **options):
        self.render_session = render_session
        if render_session is not None:
            self.render_driver = render_session.driver
        if "balance_overrides" not in options:
            options["balance_overrides"] = load_default_balance()
        # SCENE 05 평가 교전은 튜토리얼 맵의 종합 평가장에서 연다.
        super().__init__(TRAINING_MOVEMENT_CONFIG,
                         encounter_path=GAME_DIRECTORY / "training_encounter.json",
                         map_path=TUTORIAL_MAP, map_encounter="evaluation",
                         enable_break_assault=True, **options)
        self.config["hud"]["preset"] = str(GAME_DIRECTORY / "player_hud.json")
        self.grid = False
        self.title_background = TitleBackground()
        self.title_music = TitleMusic()
        self.combat_music = TitleMusic(COMBAT_MUSIC)
        self.title_music_pending = True
        self.exit_fade_started = False
        self.skip_splash = False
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
        # 맵 훈련(SCENE 04): 진행, 교전 위 ADV 대화창, 마지막으로 띄운 항목
        self.training = self.training_adv = self.training_route = None
        self._training_adv_beat = None
        # 방어 판정: 드론 공격이 시작될 때의 플레이어 HP. Break Assault 판정: 진행 중인 대상
        self._defense_health = self._assault_target = None
        # 막기·피하기 판정: 지금 공격 구간에서 가드가 피해를 줄였는지
        self._guard_reduced = False
        # 체크포인트 저장 알림 문구와 남은 표시 시간(초)
        self._training_notice, self._training_notice_seconds = "", 0.0
        # 카메라 비춤 경로, 훈련 전 로드아웃(훈련 동안 1세트로 줄인다), 마커 맥동·등장 시계(초, 대사 중에도 흐름)
        self._camera_tour = self._full_loadouts = None
        self._training_seconds = self._marker_seconds = 0.0
        # 코스 지점에 닿은 퇴장 연출: (지점 미터, 반지름 미터, 닿은 마커 시계, 번호), 목표별로 본 지점 번호
        self._course_flashes, self._course_seen, self._course_appear = [], {}, {}
        # 대사 동안 붙잡아 둔(passive로 바꾼) 적 ID, Break에서 일으킬 (시각, 적 ID)
        self._dialogue_hold = set()
        self._break_recoveries = []
        # 누르고 있는 Ctrl 키와 지시 대사 빨리 넘기기 누적 시간(초). 대화창 건너뛰기는 클릭 대화에만 넘긴다.
        self._ctrl_held = set()
        self._brief_skip_seconds = 0.0
        # 교관 반응: 끝낸 훈련 단계의 반항 점수와 등급, 불합격 때 다시 시작할 항목 위치,
        # 이번 프레임의 조작·공격 입력 여부, 이미 센 발사 수
        self._training_rebellion = self._rebellion_grade = 0
        # 직전 모의전 패배로 반항 등급을 한 단계 내렸는지. 재도전 대본의 완화 대사 조건이다.
        self._rebellion_eased = False
        self._training_restart_position = 0
        # 기체가 쓰러져 패배 대사를 띄웠는지. 대사가 끝나면 마지막 체크포인트부터 다시 시작한다.
        self._training_defeated = False
        self._training_input = self._training_attacked = False
        self._training_shots_seen = 0
        # 보호 중인 훈련 드론이 무시한 명중 수 중 이미 교관 반응에 알린 수
        self._shield_blocks_seen = 0
        # 하늘에서 떨어지는 중인 적과, 착지하면 되돌릴 멈춤(passive) 상태
        self.enemy_drops = EnemyDrops()
        self._drop_passive = {}
        self.lesson_board = None  # 맵 훈련의 조작 데모 수업
        self._lesson_clips = {}  # 영상 이름 → LessonClip 또는 None. 지금 목표의 것만 올려 둔다.
        self._lesson_motion = LessonMotion()  # 큰 팝업·연습 카드의 등장·퇴장
        self._lesson_clock = 0.0

    @property
    def accept_text(self):
        return bool(self.hud and self.hud.graphics_settings.accept_text)

    def on_reload(self):
        self.skip_splash = True
        self.title_background.restart_intro(RETURN_INTRO_RATE)

    def enter(self):
        super().enter()
        session = self.render_session
        if session is None or not self.running:
            return
        if session.adv_scene_id is not None:
            scene_id, intro = session.adv_scene_id, session.intro_pending
            session.adv_scene_id = None
            session.intro_pending = False
            self._play_adv(scene_id)
            if intro:
                self.adv.menu_progress = 1.0
                self.new_game_started_at = perf_counter() - NEW_GAME_FADE_SECONDS
                self.new_game_black_at = perf_counter()
        elif session.encounter_scene_id is not None:
            scene_id = session.encounter_scene_id
            session.encounter_scene_id = None
            self._start_encounter(self.campaign.routes[scene_id])

    def _switch_renderer(self, driver, *, adv_scene_id=None, encounter_scene_id=None, intro=False):
        session = self.render_session
        if session is None:
            raise RuntimeError("본편 렌더러 전환에는 세션이 필요하다.")
        session.driver = driver
        session.adv_scene_id = adv_scene_id
        session.encounter_scene_id = encounter_scene_id
        session.intro_pending = intro
        self.reload_on_exit = True
        self.running = False

    def _enter_adv(self, scene_id, *, intro=False):
        # ADV는 교전과 같은 렌더러(기본 native_gl)를 쓴다. 다른 렌더러로 시작한 세션만 되돌린다.
        session = self.render_session
        if session is not None and self.render_driver != session.combat_driver:
            self._switch_renderer(session.combat_driver, adv_scene_id=scene_id, intro=intro)
            return
        self._play_adv(scene_id)
        if intro:
            self.new_game_started_at = perf_counter() - NEW_GAME_FADE_SECONDS
            self.new_game_black_at = perf_counter()

    def _enter_resources(self):
        self._enter_ui_resources()
        if not self.mute:
            from ferrial_drive.audio.effects import SoundEffects
            self.hud.menu_audio = SoundEffects(GAME_DIRECTORY / "title_sound_bank.json",
                GAME_DIRECTORY.parent / "data/source/audio/sources/UI_SE",
                volume=self.effects_volume(self.game_settings), channels=8, warn_missing_files=False)
        self.draw_scene()

    def _draw_splash_title(self, intro_seconds):
        if intro_seconds is None:
            self.title_background.finish_intro()
        else:
            self.title_background.advance_to(intro_seconds)
        self.draw_scene()

    def _fade_to_black(self, draw_frame, renderer):
        self.exit_fade_started = True
        screen = Rect(0, 0, *self.window_size)
        start = perf_counter()
        while True:
            frame_start = perf_counter()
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
            remaining = 1 / self.frame_rate_limit - (perf_counter() - frame_start)
            if remaining > 0:
                sleep(remaining)

    def loading_progress(self, progress, label):
        try:
            super().loading_progress(progress, label)
        except LoadingCancelled:
            if isinstance(self.loading, BootLoading):
                # 렌더 스레드가 검은 화면으로 닫는 것까지 마친 뒤 알린다.
                self.exit_fade_started = True
            else:
                self._fade_to_black(self.loading.draw_last, self.loading.renderer)
            raise

    def exit(self):
        try:
            # 렌더 스레드가 남아 있으면 메인에서 화면을 그리기 전에 먼저 끝낸다.
            self._close_loading()
            if not self.reload_on_exit:
                if self.combat_collection:
                    self.combat_collection.make_screen = None
                if not self.running and not self.exit_fade_started and self.renderer:
                    self._fade_to_black(self.draw, self.renderer)
        finally:
            with ExitStack() as cleanup:
                cleanup.callback(super().exit)
                if self.title_background.shade:
                    cleanup.callback(self.title_background.close, self.pico)
                if self.hud and self.hud.menu_audio:
                    cleanup.callback(self.hud.menu_audio.close)
                if self.hud:
                    cleanup.callback(self.hud.graphics_settings.close_preview)
                cleanup.callback(self.title_music.close)
                cleanup.callback(self.combat_music.close)
                cleanup.callback(self._close_adv)
                cleanup.callback(self._close_training)

    def _prepare_encounter(self):
        """교전 자원을 읽는다. 열린 로딩화면은 첫 화면을 설정한 호출자가 `_reveal_encounter`로 닫는다."""
        if self.encounter_view is not None:
            return
        previous = self._capture_previous_screen()
        self.title_music.close()
        if self.title_background.shade:
            # 교전 중에는 타이틀 배경의 GPU 메모리를 반환한다. 타이틀로 돌아오면 다시 만든다.
            self.title_background.close(self.pico)
        self.loading = self._create_encounter_loading(previous)
        try:
            self.loading_progress(0, "교전 준비")
            super()._enter_resources()
            self.encounter_view.show_test_status = False
        except LoadingCancelled:
            self.running = False
            self._close_loading()
        except BaseException:
            self._close_loading()
            raise

    def _capture_previous_screen(self):
        """로딩 입장 연출의 배경이 될 직전 화면. 타이틀·ADV가 아니면 검은 화면에서 시작한다."""
        if getattr(self.pico, "fdrive_native_gl", None) is None or (self.adv is None and self.hud.scene != "menu"):
            return None
        return capture_screen(self.pico, self._draw_for_capture)

    def _draw_for_capture(self):
        """화면을 읽기 위한 그리기. 루프의 프레임이 아니므로 하위 클래스의 `draw` 확장은 거치지 않는다."""
        GameApplication.draw(self)

    def _create_encounter_loading(self, previous):
        """직접 OpenGL에서는 전용 렌더 스레드 로딩화면을 쓰고, 그 밖에는 공통 로딩화면을 쓴다."""
        if getattr(self.pico, "fdrive_native_gl", None) is not None:
            try:
                return BootLoading(self.pico, previous=previous)
            except (OSError, RuntimeError) as error:
                print(f"렌더 스레드 로딩화면을 쓸 수 없다: {error}")
        return super().create_loading_screen(self.pico, self.config["loading"])

    def _reveal_encounter(self):
        """첫 교전 화면으로 퇴장한 뒤 로딩화면을 닫는다. 열린 로딩화면이 없으면 아무것도 하지 않는다."""
        if not isinstance(self.loading, BootLoading):
            self._close_loading()
            return
        try:
            self.loading.finish(self._draw_for_capture)
        except LoadingCancelled:
            self.running = False
            self.exit_fade_started = True
        finally:
            self._close_loading()

    def _close_loading(self):
        if self.loading is not None:
            self.loading.close()
            self.loading = None

    def _play_adv(self, scene_id):
        route = self.campaign.routes[scene_id]
        if route.stage == "map_training":
            # ADV 흐름에서 이 씬에 도착하면 맵 훈련으로 플레이한다.
            self._start_training(route)
            return
        # 맵 진행 중에 ADV로 나가면 맵 진행을 먼저 정리한다.
        if self.training is not None:
            self._close_training()
        scene = route.scene
        if self.adv is not None:
            self.adv.set_scene(scene, self.adv.playback.language)
            return
        adv = AdvApplication(self.game_settings.language, scene=scene, scenes=self.campaign.scenes,
                             save_dir=self.adv_save_dir, mute=self.mute, preferences=self.game_settings.adv,
                             open_settings=lambda: self.hud.graphics_settings.open("adv"),
                             colors=adv_colors(self.hud.ui_theme),
                             voice_gain=self.game_settings.channel_gain("voice"))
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
        self.hud.pause.reset()
        self.hud.inputs.reset()
        session = self.render_session
        if session is not None and self.render_driver != session.combat_driver:
            self._switch_renderer(session.combat_driver)
            return
        self._close_adv()
        self._close_training()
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
            self.title_background.restart_intro(RETURN_INTRO_RATE)
            self.title_music_pending = True

    def _update_adv(self, delta_seconds):
        if self.hud.graphics_settings.opened:
            self.hud.graphics_settings.update(delta_seconds)
            return
        pause = self.hud.pause
        pause.update(delta_seconds)
        self.hud.scanline_motion.update(delta_seconds)
        if pause.blocking:
            advance_menu_hover(self.hud.pause_hover_phases, self.hud.config.buttons["pause"],
                               self.hud.inputs.hovered_id, delta_seconds,
                               self.hud.config.data["title_menu"].get("hover_seconds", .18))
            return
        self.hud.pause_hover_phases.clear()
        self.adv.update(delta_seconds)
        route = self.campaign.routes.get(self.adv.playback.scene.scene_id) if self.adv.playback else None
        if route is not None and route.stage == "map_training" and not self.adv.leave_requested:
            # 불러오기로 맵 훈련 씬에 들어오면 맵 훈련을 연다. 체크포인트 저장이면 그 단계부터, 아니면 처음부터다.
            self._start_training(route, start=self._training_checkpoint_start(route, self.adv.playback))
            return
        if self.adv.leave_requested:
            self._return_to_title()
        elif self.adv.finished:
            route = self.campaign.routes[self.adv.playback.scene.scene_id]
            if route.encounter:
                session = self.render_session
                if session is not None and self.render_driver != session.combat_driver:
                    self._switch_renderer(session.combat_driver, encounter_scene_id=route.scene.scene_id)
                    return
                # ADV는 로딩 입장 연출이 마지막 화면을 읽은 뒤 `_start_encounter`가 닫는다.
                self._start_encounter(route)
            elif route.next_scene:
                self._play_adv(route.next_scene)
            else:
                self._return_to_title()

    def _start_training(self, route, *, start=0, keep_position=False):
        """씬을 튜토리얼 맵에서 플레이한다. 대사는 교전 위 ADV 창에 띄운다.

        대화(`adv`)는 교전을 멈추고 클릭을 기다리고, 조작 중 지시(`auto`)는 옅은 배경으로 띄워 자동으로 넘긴다.
        `keep_position`이면 앞 맵 씬에 이어 기체 위치와 열린 문을 그대로 둔다(적 배치·HP는 새로 시작).
        """
        self._prepare_encounter()
        if not self.running:
            return
        self._close_adv()
        kept = None
        if keep_position:
            kept = (tuple(self.controller.position_m),
                    [gate.gate_id for gate in self.stage.layout.gates if self.stage.gate_motion.is_opening(gate.gate_id)])
        language = self.game_settings.language
        # 배치를 바꾸는 체크포인트(종합 평가)부터 다시 시작하면 처음부터 그 배치를 쓴다.
        checkpoint = route.scene.script(language)[start].checkpoint if start else ""
        placement = (load_checkpoint_placements(TUTORIAL_MAP).get(checkpoint)
                     or load_training_placements(TUTORIAL_MAP).get(route.scene.scene_id, "training"))
        self.use_map_encounter(placement)
        if route.reactions is not None and start == 0:
            # 반응을 쓰는 훈련을 처음부터 하면 반항 기록을 새로 센다.
            self._training_rebellion = self._rebellion_grade = 0
            self._rebellion_eased = False
        # 반항 등급보다 높은 등급에서만 나오는 적은 배치하지 않는다.
        self.encounter.settings["spawns"] = [row for row in self.encounter.settings["spawns"]
                                             if row.get("min_rebellion", 0) <= self._rebellion_grade]
        self.reset()
        if kept is not None:
            position, opened = kept
            self.controller.position_m = position
            self.camera.reset(self.projection.project(position))
            for gate_id in opened:
                self.stage.open_gate(gate_id, instant=True)
        self.result_seconds = 0.0
        self.paused = False
        self.hud.scene = "combat"
        # 첫 대사가 교전을 멈춘 채 시작하므로 HUD의 타이틀→교전 전환을 기다리지 않고 끝낸다.
        self.hud.transition.request("combat")
        self.hud.transition.finish()
        gates = [gate.gate_id for gate in self.stage.layout.gates]
        reactions = None
        if route.reactions is not None:
            reactions = TrainingReactions(load_reactions(route.reactions, language), language,
                                          rebellion=self._training_rebellion)
        flags = MAP_SCRIPT_FLAGS + tuple(flag for grade, flag in REBELLION_FLAGS.items()
                                         if grade == self._rebellion_grade)
        if self._rebellion_eased:
            flags += (REBELLION_EASED_FLAG,)
        self.training = TrainingRun(route.scene.script(language), load_training_objectives(TUTORIAL_MAP, gates),
                                    language, start=start, flags=flags, reactions=reactions)
        self.training_route = route
        self._training_restart_position = start
        self._training_defeated = False
        self._training_input = self._training_attacked = False
        self._training_shots_seen = sum(gun.shots_fired for gun in self.guns)
        self._shield_blocks_seen = self.encounter.shield_blocks
        self._limit_training_loadout()
        # 가드는 꺼 둔 채 시작한다. 가드 단계가 열리면 X로 켠다(켜 두면 공격을 받을 때 자동으로 막는다).
        if self.guard_settings and "guard" not in self.training.director.unlocked:
            self.guard_enabled = False
            self.sync_guard_status()
        self._restore_training_checkpoint()
        self._release_lesson_clips()
        self.lesson_board = LessonBoard(load_lessons(TUTORIAL_MAP, language))
        self._apply_training_hud()
        self.hud.combat_overlay = self._draw_training_panel
        adv = AdvApplication(language, scene=self._training_scene(AdvBeat("narration", "…"), language),
                             scenes=self.campaign.scenes, save_dir=self.adv_save_dir, mute=self.mute,
                             preferences=self.game_settings.adv, colors=adv_colors(self.hud.ui_theme),
                             voice_gain=self.game_settings.channel_gain("voice"), carry_portrait=True, comm_portrait=True)
        try:
            adv.enter()
        except BaseException:
            adv.exit()
            raise
        self.training_adv = adv
        # 플레이어가 고른 ADV 자동 넘김은 클릭 대화에만 쓴다. 자동 대사는 진행기가 시간으로 넘긴다.
        self._training_adv_mode = adv.mode
        if self.combat_collection:
            self.combat_collection.set_combat(True)
        self._show_training_step()
        self._reveal_encounter()

    def _restore_training_checkpoint(self):
        """체크포인트부터 시작하면 앞 단계의 결과(열린 문, 쓰러진 표적)와 그 단계의 시작 위치를 맞춘다."""
        run = self.training
        for gate_id in run.restore_gates:
            self.stage.open_gate(gate_id, instant=True)
        # 앞 단계에서 끝낸 목표의 웨이브는 투입하지 않는다. 웨이브가 아닌 적은 쓰러진 상태로 둔다.
        for objective_id in run.director.completed:
            wave = run.objectives[objective_id].drop_wave
            if wave:
                self.encounter.waves.pop(wave, None)
        for enemy_id in run.restore_defeated:
            enemy = self.encounter.enemies.get(enemy_id)
            if enemy is not None and enemy.health > 0:
                self.encounter.damage_enemy(enemy_id, enemy.health)
        position = load_training_checkpoints(TUTORIAL_MAP).get(run.start_checkpoint)
        if position is not None:
            self.controller.position_m = position
            self.camera.reset(self.projection.project(position))

    def _limit_training_loadout(self):
        """훈련 동안 로드아웃 01만 쓰고 백웨폰을 뺀다. 원거리 무기를 든 채 시작한다."""
        hud = self.hud
        if self._full_loadouts is None:
            self._full_loadouts = hud.state.hud.loadouts
        first = self._full_loadouts[0]
        hud.set_hud(loadouts=(replace(first, ranged=replace(first.ranged, auxiliary_kind=None)),),
                    active_loadout_index=0, active_weapon_kind="ranged")
        self.weapon_animation.equip("ranged")

    def _restore_full_loadout(self):
        if self._full_loadouts is not None and self.hud:
            self.hud.set_hud(loadouts=self._full_loadouts, active_loadout_index=0)
        self._full_loadouts = None

    def _apply_training_hud(self):
        """진행기가 연 단계에 맞춰 HUD 부분을 숨긴다."""
        unlocked = self.training.director.unlocked
        # 교전 중에는 OS 커서를 숨기므로 크로스헤어는 해금과 무관하게 보인다.
        shown = {"cursor"}.union(*(TRAINING_UNLOCK_PARTS[name] for name in unlocked))
        hidden = frozenset(set(HUD_PARTS) - shown | TRAINING_LOCKED_PARTS)
        if self.hud.view.hidden_parts != hidden:
            self.hud.view.hidden_parts = hidden

    def _watch_course_progress(self):
        """코스 지점을 새로 밟으면 그 자리에 섬광을 남긴다."""
        run = self.training
        for objective_id, index in run.course_index.items():
            objective = run.objectives[objective_id]
            for passed in range(self._course_seen.get(objective_id, 0), min(index, len(objective.course))):
                self._course_flashes.append((objective.course[passed], objective.course_radius_m,
                                             self._marker_seconds, f"{passed + 1:02}"))
            self._course_seen[objective_id] = index
        # 코스의 현재 지점이 바뀌거나 코스가 처음 나타난 시각을 기록해 등장 연출의 기준으로 쓴다.
        for points, next_index, _ in run.course_markers():
            if self._course_appear.get(points[0], (None, 0))[0] != next_index:
                self._course_appear[points[0]] = (next_index, self._marker_seconds)
        self._course_flashes = [flash for flash in self._course_flashes
                                if self._marker_seconds - flash[2] < REACH_FLASH_SECONDS]

    def training_allows(self, action):
        """맵 훈련 중이면 진행기가 연 단계에서만 조작을 허용한다. 훈련 밖에서는 모두 허용한다."""
        if self.training is None:
            return True
        unlock = TRAINING_ACTION_UNLOCKS.get(action)
        return unlock is not None and unlock in self.training.director.unlocked

    def _lesson_clip(self, lesson):
        if lesson.clip not in self._lesson_clips:
            self._lesson_clips[lesson.clip] = load_clip(TUTORIAL_DEMO_DIRECTORY, lesson.clip)
        return self._lesson_clips[lesson.clip]

    def _release_lesson_clips(self, keep=()):
        for name in set(self._lesson_clips) - set(keep):
            clip = self._lesson_clips.pop(name)
            if clip is not None and self.hud:
                self.hud.view.renderer.release_image(clip.path)

    def _open_lessons(self):
        """조작할 수 있는 목표의 수업을 연다. 영상은 팝업이 처음 뜰 때 올리고 지난 목표의 것은 내린다."""
        run, board = self.training, self.lesson_board
        if board is None or not run.latest or board.modal:
            return
        if run.director.step.mode == "auto" and not run.director.interjecting:
            # 조작 중에 흐르는 대사로 목표가 넘어가면 이미 본 수업의 연습 카드를 끊지 않고 이어 보인다.
            board.follow(run.latest)
            return
        if run.director.step.mode != "wait":
            return
        board.open_objective(run.latest)
        if board.modal:
            self.keys.clear()
            self.release_attack()
            lessons = board.lessons[run.latest]
            self._release_lesson_clips(lesson.clip for lesson in lessons)
            for lesson in lessons:
                if (clip := self._lesson_clip(lesson)) is not None:
                    self.hud.view.renderer.preload_image(clip.path)

    def _lesson_modal(self):
        """지금 화면에 띄운 큰 수업 팝업. 일시정지나 대화 중에는 없다."""
        if self.training is None or self.lesson_board is None or self.paused or self.training.director.frozen:
            return None
        return self.lesson_board.modal

    def _lesson_card(self):
        run = self.training
        if run is None or self.lesson_board is None or run.director.frozen:
            return None
        return self.lesson_board.card(run.latest, run.practiced.get(run.latest, set()))

    def _training_blocks(self, event):
        """맵 훈련에서 아직 열지 않은 조작 입력이면 참이다. 키 떼기·ESC·F10은 막지 않는다."""
        p = self.pico
        if event.type == p.SDL_MOUSEBUTTONDOWN and event.button == p.SDL_BUTTON_LEFT:
            action = "attack"
        elif event.type == p.SDL_KEYDOWN:
            if event.key in (p.SDLK_ESCAPE, p.SDLK_F10):
                return False
            bound = self.key_bindings.action(p, event.key)
            action = "move" if bound in MOVE_TOKENS or bound in ("dash", "boost") else bound
            # 로드아웃(F)·필살기(V)·재시작(F5)과 그 밖의 키는 훈련 중에 쓰지 않는다.
            if action is None:
                return True
        else:
            return False
        # 지시·카메라 비춤으로 교전이 멈춘 동안은 조작하지 않는다.
        return self.training.director.frozen or not self.training_allows(action)

    def _save_training_checkpoint(self, position):
        """체크포인트 항목 위치를 SCENE 04의 ADV 재생 위치로 바꿔 자동 슬롯에 저장하고 알린다."""
        route, run = self.training_route, self.training
        self._training_restart_position = position
        beats = route.scene.script(run.language)
        # 저장 형식은 조건 없는 대사만 센 ADV 재생 위치다. 체크포인트는 조건 대사보다 앞에 있다.
        playback_position = sum(1 for beat in beats[:position] if not beat.when)
        storage = AdvStorage(self.adv_save_dir, route.scene, scenes=self.campaign.scenes)
        try:
            storage.save(storage.auto_slot, AdvPlayback(route.scene, run.language, position=playback_position))
        except OSError:
            self._training_notice = "체크포인트 저장 실패" if run.language == "ko" else "Could not save checkpoint"
        else:
            self._training_notice = "체크포인트 저장됨" if run.language == "ko" else "Checkpoint saved"
        self._training_notice_seconds = CHECKPOINT_NOTICE_SECONDS

    def _begin_training_placement(self, placement):
        """배치를 바꾸는 체크포인트(종합 평가)에 도착하면 적만 그 배치로 바꾸고 HP를 채운다.

        기체 위치·카메라·무기는 그대로 둔다. 이 시점의 반항 등급으로 대본 조건과 추가 적을 정한다.
        체크포인트부터 다시 시작할 때는 `_start_training`이 처음부터 이 배치를 쓰므로 부르지 않는다.
        """
        run = self.training
        if run.reactions is not None:
            self._training_rebellion, self._rebellion_grade = run.reactions.rebellion, run.reactions.grade
        grade = self._rebellion_grade
        if grade in REBELLION_FLAGS:
            run.director.set_flag(REBELLION_FLAGS[grade])
        self._dialogue_hold.clear()
        self.swap_map_encounter(placement, keep=lambda row: row.get("min_rebellion", 0) <= grade)
        self.enemy_drops.clear()
        self._drop_passive.clear()
        self.encounter_view.lift_pixels = {}
        self._defense_health = self._assault_target = None
        self._break_recoveries = []
        self._shield_blocks_seen = self.encounter.shield_blocks
        # 평가는 HP를 채우고 에너지 없이 시작한다(체크포인트 재시작의 reset()과 같은 상태).
        self.hud.refill_health()
        self.hud.set_energy_charge(EnergyCharge(0))

    def _defeat_beats(self, route, language):
        """패배 씬의 대사를 맵 위 대화창에 띄울 항목으로 바꾼다. 교전 시간을 멈추고 클릭으로 넘긴다."""
        beats = self.campaign.routes[route.on_defeat].scene.script(language)
        return tuple(replace(beat, display="adv", pause=True) for beat in beats if not beat.when)

    @staticmethod
    def _training_checkpoint_start(route, playback):
        """불러온 ADV 재생 위치가 체크포인트 항목이면 그 맵 훈련 항목 위치, 아니면 0."""
        beat = playback.current
        if beat is None or not beat.checkpoint:
            return 0
        beats = route.scene.script(playback.language)
        return next(index for index, candidate in enumerate(beats) if candidate is beat)

    @staticmethod
    def _training_scene(beat, language):
        # 조건(`when`)은 진행기가 이미 판정했다. 그대로 넘기면 ADV가 조건 미충족으로 건너뛰어 '장면 완료'가 보인다.
        return AdvScene(TRAINING_ADV_SCENE_ID, 1, {language: (replace(beat, when=""),)})

    def _show_training_step(self):
        run = self.training
        step = run.director.step
        if step.mode != "focus":
            self._camera_tour = None
        if step.mode in ("adv", "auto", "brief", "focus") and step.beat is not self._training_adv_beat:
            self._training_adv_beat = step.beat
            self.training_adv.set_scene(self._training_scene(step.beat, run.language), run.language)
            # 한 줄짜리 장면이라 ADV가 스스로 넘기면 '장면 완료'가 보인다.
            self.training_adv.mode = self._training_adv_mode if step.mode == "adv" else ""
            if step.mode in ("adv", "brief", "focus"):
                # 교전이 멈추는 동안 눌린 이동·공격 입력이 남지 않게 한다.
                self.keys.clear()
                self.release_attack()

    def _update_training(self, delta_seconds):
        run = self.training
        # 마커 연출 시계는 대사·수업 팝업·교전 정지 중에도 흐른다. 일시정지에서만 멈춘다.
        if not self.paused:
            self._marker_seconds += min(delta_seconds, .1)
        # 대화·지시 동안은 조작만 막고 교전 시간은 흐른다. 깨어 있는 적은 공격하지 않게 붙잡아 둔다.
        # 제목 카드·카메라 비춤과 `pause` 대사만 교전 시간까지 멈춘다. 적 낙하 연출은 어느 때나 이어 간다.
        if self._lesson_modal():
            # 수업 팝업이 떠 있는 동안은 교전을 멈추고 데모만 재생한다.
            self.keys.clear()
            self.release_attack()
            self._stop_movement_loops()
            self.lesson_board.update(min(delta_seconds, .1))
            self.hud.pause.update(delta_seconds)
            self.hud.scanline_motion.update(delta_seconds)
            self.training_adv.idle_comm(delta_seconds)
            return
        frozen = run.director.frozen and not self.paused
        stops_time = frozen and run.director.stops_time
        if frozen:
            self.keys.clear()
        self._hold_enemies(frozen and not stops_time)
        if not stops_time:
            super().update(delta_seconds)
        else:
            # 교전 갱신을 거르므로 대시 반복음을 여기서 끈다.
            self._stop_movement_loops()
            # 교전 시간이 멈춘 대사에서 일시정지를 풀어도 메뉴는 닫혀야 한다. HUD의 일시정지 전환만 이어 간다.
            self.hud.pause.request(self.paused)
            self.hud.pause.update(delta_seconds)
            self.hud.scanline_motion.update(delta_seconds)
            self.hud.pause_hover_phases.clear()
        if not self.paused:
            mode = run.director.step.mode
            # 대화창의 Ctrl 건너뛰기는 클릭 대화에서만 켠다. 다른 줄에서 켜 두면 한 줄 장면을 스스로 지나가
            # '장면 완료'를 그린다. 지시 대사는 Ctrl을 누르는 동안 일정 간격으로 넘긴다.
            self.training_adv.ctrl_keys = set(self._ctrl_held) if mode == "adv" else set()
            if mode == "brief" and self._ctrl_held:
                self._brief_skip_seconds += delta_seconds
                if self._brief_skip_seconds >= BRIEF_SKIP_INTERVAL_SECONDS:
                    self._brief_skip_seconds = 0.0
                    run.advance()
                    self._show_training_step()
                    mode = run.director.step.mode
                    self.training_adv.ctrl_keys = set(self._ctrl_held) if mode == "adv" else set()
            else:
                self._brief_skip_seconds = 0.0
            if mode == "focus":
                self._update_camera_tour(delta_seconds)
            if mode in ("adv", "auto", "brief", "focus"):
                self.training_adv.update(delta_seconds)
            elif mode == "wait":
                self.training_adv.idle_comm(delta_seconds)
            if run.director.blocking and self.training_adv.finished:
                self._training_adv_beat = None
                run.advance()
            self.update_enemy_drops(min(delta_seconds, .1))
            if not stops_time:
                self._watch_training_events()
            shots = sum(gun.shots_fired for gun in self.guns)
            fired, self._training_shots_seen = max(0, shots - self._training_shots_seen), shots
            melee = self._training_attacked and self.weapon_animation.kind == "melee"
            blocks = self.encounter.shield_blocks
            blocked, self._shield_blocks_seen = max(0, blocks - self._shield_blocks_seen), blocks
            run.observe(min(delta_seconds, .1), self.controller, acting=bool(self.keys) or self._training_input,
                        shots=fired, hits=sum(len(gun.hits) for gun in self.guns), guarding=self.guard_enabled,
                        attacking=self._training_attacked, melee=melee, blocked_hits=blocked)
            self._training_input = self._training_attacked = False
            if fired:
                run.practice("attack")
            if melee:
                run.practice("melee")
            run.update(min(delta_seconds, .1), self.controller, self._training_enemy_alive)
            self._open_lessons()
            if self.lesson_board and not self.lesson_board.modal:
                self.lesson_board.update(min(delta_seconds, .1))
        if not self.paused:
            self._training_seconds += min(delta_seconds, .1)
        if not (self.training_allows("move") or self.paused):
            self.keys.clear()
        self._apply_training_hud()
        self._watch_course_progress()
        for gate_id, opened in run.pop_gate_commands():
            if opened:
                self.stage.open_gate(gate_id)
            else:
                self.stage.close_gate(gate_id)
        for amount in run.pop_energy_commands():
            energy = self.hud.energy_amount
            if energy.amount < amount:
                self.hud.set_energy_amount(replace(energy, amount=amount))
        for enemy_id in run.pop_recover_commands():
            self._break_recoveries.append((self._training_seconds + BREAK_RECOVER_DELAY_SECONDS, enemy_id))
        due = [enemy_id for at, enemy_id in self._break_recoveries if at <= self._training_seconds]
        self._break_recoveries = [row for row in self._break_recoveries if row[0] > self._training_seconds]
        for enemy_id in due:
            if enemy_id in self.encounter.enemies:
                self.encounter.release_break(enemy_id)
        for wave in run.pop_wave_commands():
            self.drop_wave(wave)
        for enemy_id, shielded in run.pop_shield_commands():
            self.encounter.set_shielded(enemy_id, shielded)
        for enemy_id in run.pop_engage_commands():
            if enemy_id in self._drop_passive:
                self._drop_passive[enemy_id] = False
            elif enemy_id in self.encounter.enemies:
                self.encounter.set_passive(enemy_id, False)
        for name, position in run.pop_checkpoints():
            placement = load_checkpoint_placements(TUTORIAL_MAP).get(name)
            if placement:
                self._begin_training_placement(placement)
            self._save_training_checkpoint(position)
        if self._training_notice_seconds > 0 and not self.paused:
            self._training_notice_seconds = max(0.0, self._training_notice_seconds - min(delta_seconds, .1))
        route = self.training_route
        restart = run.game_over
        if (self.encounter.result == "defeat" and route.on_defeat and not self._training_defeated
                and not self.paused):
            # 기체가 쓰러지면 잠시 뒤 맵 위에 패배 대사를 띄우고, 다 보면 마지막 체크포인트부터 다시 한다.
            self.result_seconds += delta_seconds
            if self.result_seconds < ENCOUNTER_RESULT_SECONDS:
                return
            self._training_defeated = True
            restart = not run.director.interject(self._defeat_beats(route, run.language), game_over=True)
        if restart and not self.paused:
            if self._training_defeated:
                # 지면 반항 등급을 한 단계 내려 재도전이 끝없이 막히지 않게 한다.
                self._rebellion_eased = self._rebellion_grade > 0
                self._rebellion_grade = max(0, self._rebellion_grade - 1)
            elif run.reactions is not None:
                # 교관 불합격: 끝낸 단계의 반항 점수는 두고 마지막 체크포인트부터 다시 한다.
                self._training_rebellion = run.reactions.rebellion
            start = self._training_restart_position
            self._close_training()
            self._start_training(route, start=start)
            return
        if run.director.finished:
            if run.reactions is not None:
                self._training_rebellion, self._rebellion_grade = run.reactions.rebellion, run.reactions.grade
            self._close_training()
            following = self.campaign.routes.get(route.next_scene) if route.next_scene else None
            if following is not None and following.stage == "map_training":
                # 다음 씬도 맵에서 플레이하면 ADV로 나가지 않고 같은 자리에서 이어 간다.
                self._start_training(following, keep_position=True)
            elif route.next_scene:
                self._enter_adv(route.next_scene)
            else:
                self._return_to_title()
            return
        self._show_training_step()

    def _update_camera_tour(self, delta_seconds):
        """카메라가 목표 지점을 차례로 비추고 기체로 돌아온다. 교전 갱신이 정한 카메라 위치를 덮어쓴다."""
        run, seconds = self.training, min(delta_seconds, .1)
        if self._camera_tour is None:
            points = [self.projection.project(point) for point in run.focus_points()]
            self._camera_tour = CameraTour(self.camera.position, points)
        self.camera.drive(self._camera_tour.update(seconds), self.camera.zoom, seconds)

    def _hold_enemies(self, hold):
        """대사 동안 깨어 있는 적을 멈춰 세워 공격하지 않게 하고, 끝나면 되돌린다."""
        held = self._dialogue_hold
        if hold:
            for enemy_id, enemy in self.encounter.enemies.items():
                if enemy.alive and not enemy.profile.passive and enemy_id not in self._drop_passive:
                    self.encounter.set_passive(enemy_id, True)
                    held.add(enemy_id)
        elif held:
            for enemy_id in held:
                enemy = self.encounter.enemies.get(enemy_id)
                if enemy is not None and enemy.alive:
                    self.encounter.set_passive(enemy_id, False)
            held.clear()

    def _training_enemy_alive(self, enemy_id):
        """살아 있거나 아직 투입하지 않은 웨이브의 적이면 참이다."""
        enemy = self.encounter.enemies.get(enemy_id)
        if enemy is None:
            return self._training_enemy_pending(enemy_id)
        return enemy.alive

    def _training_enemy_pending(self, enemy_id):
        return any(row["id"] == enemy_id for rows in self.encounter.waves.values() for row in rows)

    def _training_enemy_present(self, enemy_id):
        """이번 판에 투입했거나 투입할 적이면 참이다."""
        return enemy_id in self.encounter.enemies or self._training_enemy_pending(enemy_id)

    def drop_wave(self, name):
        """맵 배치의 웨이브를 투입한다. 적은 하늘에서 떨어지는 동안 멈춰 있고 착지하면 원래 상태로 움직인다."""
        if name not in self.encounter.waves:
            return
        enemy_ids = self.encounter.spawn_wave(name)
        for enemy_id in enemy_ids:
            self._drop_passive[enemy_id] = self.encounter.enemies[enemy_id].profile.passive
            self.encounter.set_passive(enemy_id, True)
        self.enemy_drops.start(enemy_ids)
        self.encounter_view.lift_pixels = self.enemy_drops.lifts()

    def update_enemy_drops(self, seconds):
        """낙하를 진행하고 착지한 적에 먼지·화면 흔들림·착지음을 낸다."""
        if not self.enemy_drops.active:
            return
        landed = self.enemy_drops.update(seconds)
        for index, enemy_id in enumerate(landed):
            enemy = self.encounter.enemies.get(enemy_id)
            passive = self._drop_passive.pop(enemy_id, None)
            if enemy is None:
                continue
            if passive is not None:
                self.encounter.set_passive(enemy_id, passive)
            ground = Vec2(*self.projection.project((enemy.position_m.x, enemy.position_m.y)))
            self.action_effects.emit("landing_dust", ground)
            if index == 0:
                self.camera_impact.trigger(("enemy_drop", self.frame, enemy_id), (0, 1),
                                           amplitude_pixels=self.counter_feedback.settings.landing_shake_pixels)
            self.play_sound("enemy_landing", fallback=("step", .7))
        self.encounter_view.lift_pixels = self.enemy_drops.lifts()

    def reset(self):
        super().reset()
        # 부모 생성 중의 첫 reset()은 낙하 상태를 만들기 전이다.
        if hasattr(self, "enemy_drops"):
            self.enemy_drops.clear()
            self._drop_passive.clear()
        if getattr(self, "encounter_view", None) is not None:
            self.encounter_view.lift_pixels = {}

    def _watch_training_events(self):
        """방어와 Break Assault의 결과를 훈련 진행에 알린다. 카운터·Break는 발생 지점에서 알린다."""
        run = self.training
        cast = self.break_assault
        if cast:
            self._assault_target = cast.target_id
        elif self._assault_target is not None:
            run.practice("assault")
            run.notify("break_assault", self._assault_target)
            self._assault_target = None
        graded = next((run.objectives[objective_id] for objective_id in run.director.active
                       if run.objectives[objective_id].event in GRADED_EVENTS), None)
        if graded is None:
            self._defense_health = None
            return
        drone = self.encounter.enemies.get(graded.enemy)
        if drone is None:
            return
        health = self.controller.health.current
        if drone.phase == "windup" and self._defense_health is None:
            self._defense_health, self._guard_reduced = health, False
        elif self._defense_health is not None and drone.phase not in ("windup", "active"):
            # 예고부터 타격이 끝날 때까지를 한 번의 공격으로 본다. 가드는 피해를 절반쯤 줄일 뿐 막지 않으므로
            # 막기는 '가드가 피해를 줄였다', 피하기는 '가드를 쓰지 않고 피해가 없다'로 판정한다.
            hit, guarded = health < self._defense_health, self._guard_reduced
            self._defense_health = None
            if graded.event == "guard_block":
                if guarded:
                    run.notify("guard_block", graded.enemy)
                elif hit:
                    reason = "depleted" if self.guard_enabled else "off"
                    run.notify("guard_block", graded.enemy, success=False, reason=reason)
                # 닿지 않은 공격은 판정하지 않고 다음 공격을 기다린다.
            elif guarded or hit:
                run.notify("dodge", graded.enemy, success=False, reason="guarded" if guarded else "hit")
            else:
                run.notify("dodge", graded.enemy)

    def guard_player_damage(self, amount, direction=None):
        """가드가 피해를 줄였으면 막기·피하기 판정에 남긴다."""
        damage = super().guard_player_damage(amount, direction)
        if damage < amount:
            self._guard_reduced = True
        return damage

    def resolve_swap_counter(self, hit):
        # 맵 훈련에서는 반격 단계를 연 뒤에만 카운터가 성립한다. 그 전의 전환은 드론을 무너뜨리지 않는다.
        if self.training is not None and "counter" not in self.training.director.unlocked:
            return False
        return super().resolve_swap_counter(hit)

    def apply_counter_events(self):
        if self.training is not None:
            for enemy_id, _ in self.encounter.counter_events:
                self.training.practice("counter")
                self.training.notify("counter", enemy_id)
        super().apply_counter_events()

    def toggle_guard(self):
        super().toggle_guard()
        if self.training is not None:
            self.training.practice("guard")

    def emit_break(self, target_id):
        if self.training is not None:
            self.training.notify("break", target_id)
        super().emit_break(target_id)

    def _draw_training_panel(self, view, opacity):
        projection, camera = self.projection, self.camera
        panel = self.training.panel(self.controller.position_m) if self.training else None
        for point, radius_m, reached, number in self._course_flashes:
            radius = radius_m * projection.pixels_per_meter * camera.zoom
            draw_reach_flash(view, camera.world_to_screen(projection.project(point)),
                             (radius, radius * projection.y_scale), self._marker_seconds - reached, opacity,
                             number=number, phase_seconds=reached)
        # 화면 가장자리에 거리를 표시한 프레임에는 패널의 거리를 생략한다.
        edge_distance = False
        for points, next_index, radius_m in self.training.course_markers() if self.training else ():
            radius = radius_m * projection.pixels_per_meter * camera.zoom
            screen = [camera.world_to_screen(projection.project(point)) for point in points]
            area = view_panel_rect(view)
            card = self._lesson_card()
            appeared = self._course_appear.get(points[0])
            edge_distance |= draw_course_markers(
                view, screen, next_index, (radius, radius * projection.y_scale), opacity,
                time_seconds=self._marker_seconds,
                appear_seconds=None if appeared is None else self._marker_seconds - appeared[1],
                distance_m=panel[1] if panel else None, keep_out=(area.x + area.width, area.y + area.height),
                keep_out_right=card_keep_out(view, card, self.key_bindings) if card else None)
        if panel is not None:
            remaining = self.training.defeat_progress(self._training_enemy_alive, self._training_enemy_present)
            if remaining is not None:
                remaining += ("기" if self.training.language == "ko" else "left",)
            draw_objective_panel(view, panel[0], None if edge_distance else panel[1], opacity,
                                 course=self.training.course_progress(), remaining=remaining)
        if self._training_notice_seconds > 0:
            fade = min(1.0, self._training_notice_seconds / CHECKPOINT_NOTICE_FADE_SECONDS)
            draw_panel_notice(view, self._training_notice, opacity * fade)
        elif self.training is not None and self.training.practice_blocked:
            draw_panel_notice(view, LESSON_TEXT[self.training.language][2], opacity)
        board, motion = self.lesson_board, self._lesson_motion
        # 등장·퇴장 시계는 연출 시계(일시정지에서만 멈춘다)의 프레임 간 차이다.
        elapsed, self._lesson_clock = max(0.0, self._marker_seconds - self._lesson_clock), self._marker_seconds
        if board is None or self.training is None or self.training.director.frozen:
            motion.reset()
            return
        confirm, enlarge, _ = LESSON_TEXT[self.training.language]
        modal, card = self._lesson_modal(), self._lesson_card()
        if self.paused:
            motion.modal.reset()  # 일시정지 중에는 큰 팝업을 퇴장 연출 없이 숨긴다.
        practiced = frozenset(self.training.practiced.get(self.training.latest, ()))
        motion.update(
            elapsed,
            LessonShot(modal, self._lesson_clip(modal), board.elapsed_seconds) if modal else None,
            LessonShot(card, self._lesson_clip(card), board.elapsed_seconds, practiced) if card else None)
        if motion.modal.visible:
            shot = motion.modal.shot
            draw_lesson_modal(view, shot.lesson, shot.clip, shot.seconds, self.key_bindings, confirm, opacity,
                              motion.modal.reveal)
        elif motion.card.visible:
            shot = motion.card.shot
            done = shot.practiced
            if motion.card.leaving_seconds is not None:
                # 다 해내서 나가는 카드는 마지막 칸까지 채운 채로 나간다.
                done = frozenset(row.practice for row in shot.lesson.rows)
            draw_practice_card(view, shot.lesson, shot.clip, shot.seconds, done, self.key_bindings, enlarge, opacity,
                               motion.card.reveal)

    def _stop_movement_loops(self):
        """교전 갱신을 거르는 동안 대시 분사·마찰 반복음이 남지 않게 한다."""
        if self.sound_cues:
            self.sound_cues.stop_loops()

    def _close_training(self):
        # 훈련을 마치고 ADV·타이틀로 나가면 교전 갱신이 멈추므로 반복음을 먼저 끈다.
        self._stop_movement_loops()
        if self.training_adv is not None:
            self.training_adv.exit()
        self.training = self.training_adv = self.training_route = None
        self._training_adv_beat = None
        self._defense_health = self._assault_target = None
        self._training_notice_seconds = 0.0
        self._camera_tour = None
        self._course_flashes, self._course_seen, self._course_appear = [], {}, {}
        self._dialogue_hold.clear()
        self._break_recoveries = []
        self._ctrl_held.clear()
        self._release_lesson_clips()
        self._lesson_motion.reset()
        self.lesson_board = None
        self._restore_full_loadout()
        if self.hud:
            self.hud.combat_overlay = None
            self.hud.view.hidden_parts = frozenset()

    def _start_encounter(self, route):
        self._prepare_encounter()
        if not self.running:
            return
        self._close_adv()
        self._close_training()
        self.use_map_encounter("evaluation")
        self.reset()
        self.paused = False
        self.hud.scene = "combat"
        # 로딩 퇴장이 드러내는 첫 화면에 타이틀 메뉴가 남지 않게 HUD 전환을 먼저 끝낸다.
        self.hud.transition.request("combat")
        self.hud.transition.finish()
        self.encounter_route = route
        self.result_seconds = 0.0
        if self.combat_collection:
            self.combat_collection.set_combat(True)
        self._reveal_encounter()

    def update(self, delta_seconds):
        self._update_combat_music()
        if self.new_game_started_at is not None:
            now = perf_counter()
            if self.new_game_black_at is not None:
                if now - self.new_game_black_at >= NEW_GAME_STILL_SECONDS + NEW_GAME_TREMBLE_SECONDS:
                    self.new_game_started_at = self.new_game_black_at = None
                return
            if now - self.new_game_started_at >= NEW_GAME_FADE_SECONDS:
                self.title_music.close()
                if self.hud.menu_audio:
                    self.hud.menu_audio.stop()
                session = self.render_session
                if session is not None and self.render_driver != session.combat_driver:
                    self._enter_adv(self.campaign.start, intro=True)
                else:
                    self._play_adv(self.campaign.start)
                    self.adv.menu_progress = 1.0
                    self.new_game_black_at = perf_counter()
                return
        if self.adv is not None:
            self._update_adv(delta_seconds)
            return
        self.title_music.set_scale(self.game_settings.channel_gain("music"))
        if self.hud.menu_audio:
            self.hud.menu_audio.set_volume(self.effects_volume(self.game_settings))
            self.hud.menu_audio.update(delta_seconds)
        if self.hud.scene == "menu":
            if self.hud.credits_open:
                self.hud.credit_roll.update(min(delta_seconds, .1))
            if self.title_music_pending and self.hud.menu_audio:
                self.title_music_pending = False
                self.title_music.start(self.hud.menu_audio.mixer)
            hovered = None if self.hud.graphics_settings.opened or self.hud.credits_open else self.hud.inputs.hovered_id
            button = next((b for b in self.hud.config.buttons["menu"] if b.button_id == hovered), None) if hovered else None
            self.title_background.update(min(delta_seconds, .1), button)
        if self.encounter_view is None:
            self.hud.update(self.controller, min(delta_seconds, 0.1), paused=False, interpolation=False)
            return
        if self.training is not None:
            self._update_training(delta_seconds)
            return
        super().update(delta_seconds)
        if (self.encounter_route and self.hud.scene == "combat" and self.encounter_finished()
                and not (self.paused or self.hud.blocking or getattr(self, "casting_ultimate", False)
                         or self.break_assault)):
            self.result_seconds += delta_seconds
            if self.result_seconds >= ENCOUNTER_RESULT_SECONDS:
                route = self.encounter_route
                self.encounter_route = None
                target = route.next_scene if self.encounter.result == "victory" else route.on_defeat
                if target:
                    if self.combat_collection:
                        self.combat_collection.set_combat(False)
                    self._enter_adv(target)
                else:
                    self._return_to_title()

    def _update_combat_music(self):
        """교전 화면에 있는 동안만 교전 BGM을 반복 재생한다. ADV·타이틀로 나가면 끈다."""
        mixer = self.hud.menu_audio.mixer if self.hud and self.hud.menu_audio else None
        if mixer is None or self.adv is not None or self.hud.scene != "combat" or self.encounter_view is None:
            self.combat_music.close()
            return
        self.combat_music.set_scale(self.game_settings.channel_gain("music"))
        self.combat_music.start(mixer)

    def draw(self):
        if self.new_game_started_at is not None:
            if self.new_game_black_at is not None:
                shake_seconds = max(0.0, perf_counter() - self.new_game_black_at - NEW_GAME_STILL_SECONDS)
                strength = smooth_step((NEW_GAME_TREMBLE_SECONDS - shake_seconds) / NEW_GAME_TREMBLE_SETTLE_SECONDS)
                offset_y = strength * NEW_GAME_TREMBLE_PIXELS * sin(tau * NEW_GAME_TREMBLE_HZ * shake_seconds)
                self.adv.draw_intro_menu((0, offset_y))
            else:
                opacity = smooth_step((perf_counter() - self.new_game_started_at) / NEW_GAME_FADE_SECONDS)
                self.draw_scene()
                self.renderer.rect(Rect(0, 0, *self.window_size), "#000000", opacity)
            return
        if self.adv is not None:
            self.adv.draw()
            pause = self.hud.pause
            menu = self.hud.graphics_settings
            pause_opacity = pause.opacity * (1 - menu.motion.opacity)
            if pause_opacity > 0:
                self.hud.view.pause(pause_opacity, self.hud.inputs,
                                    scanline_visual=self.hud.scanline_motion.visual,
                                    hover_amounts={key: exponential_out(phase)
                                                   for key, phase in self.hud.pause_hover_phases.items()})
            if menu.opened:
                self.hud.view.graphics_settings(menu)
            return
        if self.encounter_view is None:
            self.draw_scene()
            return
        super().draw()
        if self.training is not None:
            mode = self.training.director.step.mode
            # 일시정지·설정 화면과 수업 팝업 위에는 인물을 겹치지 않는다.
            portrait = not (self.paused or self.hud.pause.opacity > 0 or self.hud.graphics_settings.opened
                            or self._lesson_modal())
            if mode in ("adv", "brief"):
                self.training_adv.draw_overlay(portrait=portrait)
            elif mode in ("auto", "focus"):
                self.training_adv.draw_overlay(shade=TRAINING_AUTO_SHADE, advance_hint=False,
                                               compact_portrait=True, portrait=portrait)
            elif mode == "wait" and portrait:
                self.training_adv.draw_comm()

    def perform_hud_action(self, action):
        if self.training is not None:
            # 훈련 동안 로드아웃 전환·필살기는 쓰지 않고, 무기 전환에서 백웨폰(미사일)을 쏘지 않는다.
            if action in ("loadout", "ultimate"):
                return None
            result = super().perform_hud_action(action)
            if self.swap_actions:
                self.swap_actions.pending_missile = False
            if action in ("swap", "activate_overdrive"):
                self.training.practice("overdrive" if action == "activate_overdrive" else action)
            return result
        if action != "new_game":
            return super().perform_hud_action(action)
        if self.new_game_started_at is None:
            self.encounter_route = None
            self.new_game_started_at = perf_counter()

    def handle_event(self, event):
        menu = self.hud.graphics_settings
        if event.type == self.pico.SDL_KEYDOWN and event.key == self.pico.SDLK_F10:
            self.running = False
            return
        if self.new_game_started_at is not None:
            return
        if self._consume_title_intro_input(event):
            return
        if menu.opened:
            if menu.handle_widgets(event, self.pico):
                return
            if event.type == self.pico.SDL_KEYDOWN and event.key == self.pico.SDLK_ESCAPE:
                menu.cancel()
            elif self.hud.pointer(event, self.pico, self.paused) == "settings_saved" and self.adv:
                self.adv.set_colors(adv_colors(menu.saved.ui_theme))
                self.adv.set_voice_gain(menu.saved.channel_gain("voice"))
                self.adv.apply_preferences(menu.saved.adv)
                if menu.saved.language != self.adv.playback.language:
                    self.adv.set_language(menu.saved.language)
            return
        if self.adv is not None:
            pause = self.hud.pause
            if (event.type == self.pico.SDL_KEYDOWN and event.key == self.pico.SDLK_ESCAPE
                    and not getattr(event, "repeat", False) and not self.adv.overlay
                    and self.adv.playback is not None):
                if not pause.transitioning:
                    self.hud.inputs.reset()
                    pause.request(not pause.opened)
                    self.paused = pause.opened
                    if pause.opened:
                        self.adv.ctrl_keys.clear()
                        self.adv._stop_beep()
                return
            if pause.blocking:
                if (pause.opened and not pause.transitioning and event.type in
                        (self.pico.SDL_MOUSEMOTION, self.pico.SDL_MOUSEBUTTONDOWN, self.pico.SDL_MOUSEBUTTONUP)):
                    if event.type == self.pico.SDL_MOUSEMOTION:
                        kind = "move"
                    elif event.button == self.pico.SDL_BUTTON_LEFT:
                        kind = "down" if event.type == self.pico.SDL_MOUSEBUTTONDOWN else "up"
                    else:
                        return
                    result = self.hud.inputs.handle(kind, event.x, event.y, self.hud.config.buttons["pause"])
                    if result.action == "resume":
                        pause.request(False)
                        self.paused = False
                        self.hud.inputs.reset()
                    elif result.action == "settings":
                        menu.open("adv")
                    elif result.action == "show_menu":
                        self._return_to_title()
                    elif result.action == "quit":
                        self.running = False
                return
            self.adv.handle_event(event)
            return
        if self.training is not None and event.type in (self.pico.SDL_KEYDOWN, self.pico.SDL_KEYUP):
            if event.key in (self.pico.SDLK_LCTRL, self.pico.SDLK_RCTRL):
                (self._ctrl_held.add if event.type == self.pico.SDL_KEYDOWN else self._ctrl_held.discard)(event.key)
        if (self.training is not None and event.type == self.pico.SDL_WINDOWEVENT
                and event.window_event == self.pico.SDL_WINDOWEVENT_FOCUS_LOST):
            self._ctrl_held.clear()
        if (self.training is not None and self.training.director.blocking and not self.paused
                and not (event.type == self.pico.SDL_KEYDOWN and event.key == self.pico.SDLK_ESCAPE)):
            # 교전 위 ADV 창이 떠 있으면 넘기기 입력만 받는다. ESC는 교전 일시정지로 보낸다.
            self.training_adv.handle_overlay_event(event)
            return
        if self.training is not None and not self.paused and self.training.director.step.mode == "brief":
            # 지시 대사는 클릭·Space·Enter로 넘긴다. 그 밖의 조작은 막고 ESC는 일시정지로 보낸다.
            p = self.pico
            if event.type == p.SDL_KEYDOWN and event.key == p.SDLK_ESCAPE:
                pass
            else:
                if ((event.type == p.SDL_MOUSEBUTTONDOWN and event.button == p.SDL_BUTTON_LEFT)
                        or (event.type == p.SDL_KEYDOWN and not getattr(event, "repeat", False)
                            and event.key in (p.SDLK_SPACE, p.SDLK_RETURN))):
                    self.training.advance()
                if event.type not in (p.SDL_KEYUP, p.SDL_MOUSEBUTTONUP, p.SDL_MOUSEMOTION):
                    return
        p = self.pico
        if self._lesson_modal() and event.type in (p.SDL_KEYDOWN, p.SDL_MOUSEBUTTONDOWN):
            # `확인`은 클릭·Space·Enter다. ESC는 일시정지로 보내고 그 밖의 누름은 막는다.
            if not (event.type == p.SDL_KEYDOWN and event.key == p.SDLK_ESCAPE):
                if ((event.type == p.SDL_MOUSEBUTTONDOWN and event.button == p.SDL_BUTTON_LEFT)
                        or (event.type == p.SDL_KEYDOWN and not getattr(event, "repeat", False)
                            and event.key in (p.SDLK_SPACE, p.SDLK_RETURN))):
                    self.lesson_board.confirm()
                return
        if (self.training is not None and self.lesson_board and not self.paused and event.type == p.SDL_KEYDOWN
                and event.key == p.SDLK_h and not getattr(event, "repeat", False)
                and not self.training.director.frozen
                and self.lesson_board.reopen(self.training.latest,
                                             self.training.practiced.get(self.training.latest, set()))):
            self.keys.clear()
            self.release_attack()
            return
        if self.training is not None and not self.paused and self._training_blocks(event):
            return
        if self.training is not None and not self.paused and event.type in (self.pico.SDL_KEYDOWN,
                                                                             self.pico.SDL_MOUSEBUTTONDOWN):
            # 교관 반응의 방치·가드만 하기 판정에 쓰는 이번 프레임 입력
            self._training_input = True
            if event.type == self.pico.SDL_MOUSEBUTTONDOWN and event.button == self.pico.SDL_BUTTON_LEFT:
                self._training_attacked = True
        was_in_combat = self.hud.scene == "combat"
        if self.training is not None and not self.paused and event.type == self.pico.SDL_KEYDOWN:
            if self.key_bindings.action(self.pico, event.key) == "lock":
                self.training.practice("lock")
        super().handle_event(event)
        if self.hud.scene == "combat" and self.encounter_view is None and self.running:
            self._prepare_encounter()
            self._reveal_encounter()
        if was_in_combat and self.hud.scene == "menu":
            self._return_to_title()

    def _consume_title_intro_input(self, event):
        """메뉴가 보이기 전의 입력은 막고, 키·클릭은 등장을 건너뛴다."""
        if (self.adv is not None or self.hud.scene != "menu"
                or self.title_background.intro.seconds >= INPUT_READY_SECONDS):
            return False
        p = self.pico
        if event.type in (p.SDL_KEYDOWN, p.SDL_MOUSEBUTTONDOWN):
            if not getattr(event, "repeat", False):
                self.title_background.finish_intro()
            return True
        return event.type in (p.SDL_MOUSEMOTION, p.SDL_MOUSEBUTTONUP)

    def wants_mouse_capture(self):
        # 타이틀·ADV는 교전 자원이 남아 있어도 커서를 풀어 둔다.
        if self.adv is not None or self.encounter_view is None or self.new_game_started_at is not None:
            return False
        return super().wants_mouse_capture()

    def draw_scene(self, *, preview_due=False):
        if self.hud.scene == "menu" and not self.hud.transition.active:
            w, h = self.window_size
            self.title_background.draw(self.hud.view, w, h)
            if self.hud.credits_open:
                self.renderer.rect(Rect(0, 0, w, h), "#121419", .87)
                # 아래 안내 문구 위의 영역에서만 롤을 올린다.
                self.hud.credit_roll.draw(self.renderer, w, h - CREDIT_FOOTER_PIXELS, self.game_settings.language)
                back = "Click or press Esc to return" if self.game_settings.language == "en" else "클릭 또는 Esc로 돌아가기"
                self.renderer.text(back, w / 2, h - CREDIT_FOOTER_PIXELS * .6,
                                   "title_version", "#C4CCD0", align="center")
            else:
                intro = self.title_background.intro
                # 일시정지 화면과 같은 view를 쓰므로 타이틀을 그리는 동안에만 연결한다.
                self.hud.view.title_intro = intro if intro.active else None
                try:
                    self.hud.draw(self.mouse, None)
                finally:
                    self.hud.view.title_intro = None
            self.title_background.intro.draw_effects(self.renderer, w, h)
            return 0, 0, None
        return super().draw_scene(preview_due=preview_due)
