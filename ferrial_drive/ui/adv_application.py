"""Pico2D ADV 재생과 대화창을 표시한다."""

import json
from contextlib import nullcontext
from ctypes import byref, create_string_buffer
from dataclasses import replace
from math import sin, tau
from pathlib import Path

from ferrial_drive.adv_scene import (
    ADV_AUTO_LINE_SECONDS, ADV_DIALOGUE_FONTS, ADV_TEXT_SPEEDS, DEFAULT_ADV_AUTO_SPEED, DEFAULT_ADV_TEXT_SPEED,
    AdvDialogueStyle, AdvPlayback, AdvScene, AdvSkipOptions,
)
from ferrial_drive.adv_storage import AdvStorage
from ferrial_drive.animation import smooth_step
from ferrial_drive.audio.adv_beep import PicoAdvBeep
from ferrial_drive.audio.effects import SoundEffects
from ferrial_drive.audio.adv_voice import load_adv_voices
from ferrial_drive.ui.adv_dialogue_controls import AdvDialogueControls
from ferrial_drive.ui.adv_fonts import DialogueFont, DialogueFonts, FontFace
from ferrial_drive.ui.adv_title_card import (
    FONT_FILES as TITLE_CARD_FONT_FILES, FONT_SIZES as TITLE_CARD_FONT_SIZES, TitleCard, draw_title_card,
)
from ferrial_drive.ui.adv_jump_panel import (
    FONT_FILES as JUMP_FONT_FILES, FONT_SIZES as JUMP_FONT_SIZES, draw_jump_panel, jump_buttons,
)
from ferrial_drive.ui.adv_menu_icons import (
    ICON_LABEL_GAP_PIXELS, ICON_LABEL_PIXELS, ICON_ONLY_PIXELS, AdvMenuIcons,
)
from ferrial_drive.ui.adv_opening import AdvOpeningBackground, OPENING_FADE_SECONDS
from ferrial_drive.ui.adv_tv_effect import (
    OFF_TOTAL_SECONDS, TV_NEWS_EFFECT, AdvTvEffect, power_off_state,
)
from ferrial_drive.ui.components import Button, Rect
from ferrial_drive.ui.pico_renderer import PicoRenderer
from ferrial_drive.ui.portrait_state import PortraitConfig, PortraitState


ROOT = Path(__file__).resolve().parents[2]
SCENE_PATH = ROOT / "game" / "scenes" / "scene_00.json"
SAVE_DIR = ROOT / "data" / "local" / "adv" / "scene_00"
OPENING_ART_DIR = ROOT / "data" / "runtime" / "adv"
FONT_PATH = ROOT / "data" / "fonts" / "SUITE-otf" / "SUITE-Regular.otf"
PORTRAIT_CONFIG_PATH = ROOT / "game" / "rose_portrait.json"
VOICE_CONFIG_PATH = ROOT / "game" / "adv_voices.json"
SOUND_BANK_PATH = ROOT / "game" / "adv_sound_bank.json"
SOUND_DIRECTORY = ROOT / "data" / "source" / "audio" / "sources" / "mechanical"
DIALOGUE_FONTS = {
    "suite": DialogueFont(ADV_DIALOGUE_FONTS["suite"], FontFace(FONT_PATH),
                          FontFace(FONT_PATH.with_name("SUITE-ExtraBold.otf"))),
    "s_core_dream": DialogueFont(
        ADV_DIALOGUE_FONTS["s_core_dream"], FontFace(FONT_PATH.parent.parent / "s_core_dream" / "SCDream4.otf"),
        FontFace(FONT_PATH.parent.parent / "s_core_dream" / "SCDream6.otf"),
    ),
}
LANGUAGES = {"ko": "한국어", "en": "English"}
FONT_SIZES = {"indicator": 18, "menu": 22, "small": 28, "heading": 66}
SKIP_SETTINGS = (
    ("unread", "안 읽은 대사도 넘김", "Skip unread lines"),
    ("live2d", "Live2D 연출 스킵", "Skip Live2D animation"),
    ("voice", "음성 스킵", "Skip voice"),
)
TEXT_SPEED_LABELS = (("slow", "느림", "Slow"), ("normal", "보통", "Normal"),
                     ("fast", "고속", "Fast"), ("none", "없음", "None"))
AUTO_SPEED_LABELS = (("fast", "빠름", "Fast"), ("normal", "보통", "Normal"), ("slow", "느림", "Slow"))
TEXT_COLORS = {"narration": "#F1F2F4", "dialogue": "#FFFFFF", "quote": "#CBE5FA", "cue": "#D5CCA9",
               "title_card": "#D5CCA9"}
# 색을 공급하지 않는 단독 실행의 대화 화면 색
DEFAULT_COLORS = {"background": "#344A5D", "shade": "#030508", "speaker": "#96CEE6", "text": None,
                  "cue": "#CBE5FA", "menu": "#C8CFD8"}
DIALOGUE_BOTTOM_PIXELS = 1009
PREVIEW_BOTTOM_PADDING_PIXELS = 12
TEXT_AREA = Rect(200, 524, 1520, DIALOGUE_BOTTOM_PIXELS - 524)
HISTORY_AREA = Rect(200, 210, 1520, 720)
ADVANCE_HINT_AREA = Rect(1656, DIALOGUE_BOTTOM_PIXELS - 44, 64, 46)
GRADIENT_TOP_PIXELS = 396
MENU_TRIGGER_TOP_PIXELS = ADVANCE_HINT_AREA.y + ADVANCE_HINT_AREA.height
MENU_SLIDE_SECONDS = 0.22
FOOTER_TOP_PIXELS = 988
FOOTER_HEIGHT_PIXELS = 56
SCENE_MENU_TOP_PIXELS = 1026
SCENE_MENU_BUTTON_HEIGHT_PIXELS = 38
SCENE_MENU_BUTTON_WIDTH_PIXELS = 140
SCENE_MENU_GAP_PIXELS = 16
DIALOGUE_LINE_COUNT = 3
DIALOGUE_LINE_PIXELS = 60
SPEAKER_MAX_HEIGHT_PIXELS = 60
SPEAKER_OFFSET_PIXELS = 66
ADVANCE_HINT_PERIOD_SECONDS = 1.2
ADVANCE_HINT_FLOAT_PIXELS = 5
ADVANCE_HINT_TOP_INSET_PIXELS = 23
ADVANCE_HINT_HALF_WIDTH_PIXELS = 13
AUTO_INDICATOR_GAP_PIXELS = 18
BACKLOG_LINE_PIXELS = 46
BACKLOG_ENTRY_GAP_PIXELS = 28
BACKLOG_PADDING_X_PIXELS = 28
BACKLOG_PADDING_Y_PIXELS = 14
SKIP_INTERVAL_SECONDS = 0.09
TYPEWRITER_MAX_PER_FRAME = 2


def _display_speaker(name):
    return name.replace("—", "-")


class AdvApplication:
    window_size = (1920, 1080)
    render_driver = "opengl"

    def __init__(self, language=None, *, save_dir=SAVE_DIR, mute=False, scene=None, scenes=None,
                 preferences=None, open_settings=None, preview=False, colors=None, voice_gain=1.0,
                 carry_portrait=False, comm_portrait=False):
        # 항목 하나짜리 장면을 이어 바꾸는 호출자(맵 훈련)는 직전 스탠딩 상태를 넘겨받는다.
        self.carry_portrait = carry_portrait
        # 장면 전체가 통신인 호출자(맵 훈련)는 모든 스탠딩을 홀로그램으로 표시한다.
        self.comm_portrait = comm_portrait
        self.portrait_visible = True
        self.portrait = self.portrait_config = None
        self.portrait_state = PortraitState()
        self.portrait_layout = "standing"
        self._use_colors(colors)
        self.voice_gain = voice_gain
        self.scene = scene if scene is not None else AdvScene.load(SCENE_PATH)
        self.storage = AdvStorage(save_dir, self.scene, scenes=scenes)
        self.preferences = preferences
        self.open_settings = open_settings
        self.campaign = scenes is not None
        self.preview = preview
        self.finished = False
        self.leave_requested = False
        self.initial_language = language
        self.mute = mute
        self.beep = None
        # 겹쳐 울리는 실녹음 효과음(제목 카드 타자기 등). 대사 비프·음성은 beep 큐를 쓴다.
        self.effects = None
        # 화자명→인물 음성. 없는 화자는 scene_00에서만 기존 비프를 쓴다.
        self.voices = {}
        self.comm_speakers = frozenset()
        self._radio_opened = False
        self._radio_wait_seconds = 0.0
        self.running = True
        self.playback = None
        self.options = AdvSkipOptions()
        self.screen_effects = True
        self.text_speed = DEFAULT_ADV_TEXT_SPEED
        self.auto_speed = DEFAULT_ADV_AUTO_SPEED
        self.dialogue_style = AdvDialogueStyle()
        self.dialogue_lines = ()
        self.dialogue_scale = 1.0
        self.dialogue_fonts = None
        self.dialogue_controls = None
        self.menu_icons = None
        self.visible_characters = 0.0
        self.title_card = None
        self.advance_hint_seconds = 0.0
        self.menu_progress = 0.0
        self.renderer = None
        self.gradient = None
        self.opening_background = None
        self.scene_backdrops = {}            # 배경 이미지 이름 → 텍스처(씬에 배경이 여러 장이면 위치에 따라 바꿔 그린다)
        self.opening_elapsed_seconds = OPENING_FADE_SECONDS
        self.tv_effect = None
        self.tv_off_seconds = None
        self.overlay = ""
        self.slots = {}
        self.history_entries = []
        self.history_offset = 0
        self.mouse = (-1, -1)
        self.ctrl_keys = set()
        self.mode = ""
        self.elapsed_seconds = 0.0
        self.notice = ""
        self.notice_seconds = 0.0
        self.show_advance_hint = True

    def enter(self):
        font_paths = dict.fromkeys(FONT_SIZES, FONT_PATH)
        font_paths.update((role, FONT_PATH.with_name(name))
                          for role, name in (TITLE_CARD_FONT_FILES | JUMP_FONT_FILES).items())
        self.renderer = PicoRenderer(font_paths, FONT_SIZES | TITLE_CARD_FONT_SIZES | JUMP_FONT_SIZES)
        self.dialogue_fonts = DialogueFonts(self.renderer, DIALOGUE_FONTS)
        self.dialogue_controls = AdvDialogueControls(
            self.dialogue_fonts.font_choices, self._save_dialogue_style,
            lambda: self._show_notice("글꼴 크기를 18~64로 입력한다.", "Enter a font size from 18 to 64."),
        )
        self._create_gradient()
        if not self.preview:
            self.menu_icons = AdvMenuIcons(self.renderer)
            self._create_portrait()
        self._apply_dialogue_style(AdvDialogueStyle())
        audio_unavailable = False
        if not self.mute:
            self.effects = SoundEffects(SOUND_BANK_PATH, SOUND_DIRECTORY, volume=self.voice_gain, channels=8,
                                        warn_missing_files=False)
            try:
                self.beep = PicoAdvBeep(self.renderer.pico, self.voice_gain)
            except OSError:
                audio_unavailable = True
            if self.beep is not None:
                try:
                    self.voices = load_adv_voices(VOICE_CONFIG_PATH)
                    for voice in set(self.voices.values()):
                        voice.warm(ADV_TEXT_SPEEDS[DEFAULT_ADV_TEXT_SPEED], self.voice_gain)
                    portrait = json.loads(PORTRAIT_CONFIG_PATH.read_text(encoding="utf-8"))
                    self.comm_speakers = frozenset(portrait["comm_speakers"])
                except (OSError, ValueError, KeyError):
                    self.voices = {}
                    self._show_notice("인물 음성 설정 읽기 실패", "Could not load character voices")
        settings_unavailable = False
        try:
            preferences = self.preferences if self.preferences is not None else self.storage.load_preferences()
            self.apply_preferences(preferences)
        except (ValueError, OSError):
            settings_unavailable = True
        if self.initial_language is not None:
            self._use_playback(AdvPlayback(self.scene, self.initial_language), start_opening=True)
        if settings_unavailable:
            self._show_notice("ADV 설정 읽기 실패", "Could not load ADV settings")
        if audio_unavailable:
            self._show_notice("오디오 장치를 열 수 없다.", "Could not open the audio device.")

    def _create_portrait(self):
        """로제 스탠딩을 연다. 모델이나 모듈이 없는 환경에서는 대사만 표시한다."""
        try:
            from ferrial_drive.rendering.live2d_portrait import Live2DPortrait

            self.portrait_config = PortraitConfig.load(PORTRAIT_CONFIG_PATH, ROOT)
            self.portrait = Live2DPortrait(self.renderer.pico, self.portrait_config)
        except (ImportError, OSError, ValueError, KeyError, RuntimeError) as error:
            print(f"Live2D 스탠딩 없이 진행한다: {error}")
            self.portrait = None

    def _close_portrait(self):
        if self.portrait is not None:
            portrait, self.portrait = self.portrait, None
            portrait.close()

    def _show_portrait(self):
        if self.portrait is None or self.playback is None or self.playback.current is None:
            return
        previous = self.portrait_state if self.carry_portrait else PortraitState()
        self.portrait_state = self.portrait_config.resolve(
            self.playback.beats[:self.playback.position + 1], previous)
        self.portrait.show(self.portrait_state)

    def _close_scene_backdrops(self):
        for backdrop in self.scene_backdrops.values():
            backdrop.close()
        self.scene_backdrops = {}

    def exit(self):
        self._close_portrait()
        if self.opening_background is not None:
            self.opening_background.close()
            self.opening_background = None
        self._close_scene_backdrops()
        if self.tv_effect is not None:
            self.tv_effect.close()
            self.tv_effect = None
        if self.dialogue_controls is not None and self.renderer is not None:
            self.dialogue_controls.cancel(self.renderer.pico)
        if self.beep is not None:
            self.beep.close()
            self.beep = None
        if self.effects is not None:
            self.effects.close()
            self.effects = None
        if self.gradient:
            self.renderer.pico.SDL_DestroyTexture(self.gradient)
            self.gradient = None
        if self.menu_icons is not None:
            self.menu_icons.close()
            self.menu_icons = None
        if self.renderer is not None:
            self.renderer.close()
            self.renderer = None

    def set_voice_gain(self, gain):
        """대사 비프의 0~1 음량 배율을 바꾼다."""
        self.voice_gain = gain
        if self.beep is not None:
            self.beep.set_gain(gain)
        if self.effects is not None:
            self.effects.set_volume(gain)

    def _use_colors(self, colors):
        self.colors = DEFAULT_COLORS | (colors or {})
        self.text_colors = dict(TEXT_COLORS)
        if self.colors["text"] is not None:
            self.text_colors.update(narration=self.colors["text"], dialogue=self.colors["text"],
                                    quote=self.colors["cue"])

    def set_colors(self, colors):
        """실행 중 대화 화면 색을 바꾼다. 투명도는 이어지는 대화창 설정 적용에서 다시 맞춘다."""
        self._use_colors(colors)
        if self.gradient:
            self.renderer.pico.SDL_DestroyTexture(self.gradient)
            self.gradient = None
            self._create_gradient()
            self._apply_dialogue_style(self.dialogue_style)

    def _create_gradient(self):
        pico = self.renderer.pico
        height = self.window_size[1] - GRADIENT_TOP_PIXELS
        self.gradient = pico.SDL_CreateTexture(
            pico.renderer, pico.SDL_PIXELFORMAT_RGBA32, pico.SDL_TEXTUREACCESS_STATIC, 1, height
        )
        if not self.gradient:
            raise RuntimeError("ADV 그라데이션 텍스처 생성 실패")
        shade = bytes.fromhex(self.colors["shade"].removeprefix("#"))
        pixels = create_string_buffer(bytes(
            value
            for row in range(height)
            for value in (*shade, round(255 * (row / (height - 1)) ** 1.35))
        ))
        if (pico.SDL_UpdateTexture(self.gradient, None, pixels, 4) != 0
                or pico.SDL_SetTextureBlendMode(self.gradient, pico.SDL_BLENDMODE_BLEND) != 0):
            raise RuntimeError("ADV 그라데이션 텍스처 설정 실패")

    def _label(self, ko, en):
        return en if self.playback is not None and self.playback.language == "en" else ko

    def _show_notice(self, ko, en):
        self.notice = self._label(ko, en)
        self.notice_seconds = 3.0

    @property
    def accept_text(self):
        return self.overlay == "settings" and self.dialogue_controls.editing_size

    def _apply_dialogue_style(self, style):
        pico = self.renderer.pico
        self.dialogue_fonts.select(style.font, style.font_size)
        alpha = round(255 * (100 - style.transparency_percent) / 100)
        if pico.SDL_SetTextureAlphaMod(self.gradient, alpha) != 0:
            self.dialogue_fonts.select(self.dialogue_style.font, self.dialogue_style.font_size)
            raise OSError("ADV 대화창 투명도 설정 실패")
        self.dialogue_style = style
        self._refresh_dialogue_lines()

    def apply_preferences(self, preferences):
        try:
            self._apply_dialogue_style(preferences.style)
        except OSError:
            self._apply_dialogue_style(replace(preferences.style, font="suite"))
        self.options = preferences.options
        self.screen_effects = preferences.screen_effects
        self.text_speed = preferences.text_speed
        self.auto_speed = preferences.auto_speed
        if self.playback is not None and self.text_speed == "none":
            self.visible_characters = len(self.playback.current.text) if self.playback.current else 0
            if self.title_card is not None:
                self.title_card.finish_typing()

    def set_scene(self, scene, language, *, flags=()):
        mode, ctrl_keys = self.mode, self.ctrl_keys.copy()
        self._use_playback(AdvPlayback(scene, language, flags=flags), start_opening=True)
        self.mode, self.ctrl_keys = mode, ctrl_keys

    def set_language(self, language):
        current = self.playback
        beats = AdvPlayback(current.scene, language, flags=current.flags).beats
        position = min(current.position, max(0, len(beats) - 1))
        self._use_playback(AdvPlayback(current.scene, language, position=position, flags=current.flags))

    def _save_dialogue_style(self, style):
        previous = self.dialogue_style
        if style == previous:
            return
        try:
            self._apply_dialogue_style(style)
            self.storage.save_dialogue_style(style)
        except OSError:
            if self.dialogue_style != previous:
                self._apply_dialogue_style(previous)
            self._show_notice("대화창 설정 적용 실패", "Could not apply dialogue settings")

    def _refresh_dialogue_lines(self):
        beat = self.playback.current if self.playback is not None else None
        if beat is None:
            self.dialogue_lines = ()
            return
        role = self.dialogue_fonts.body_role(beat.text)
        width = TEXT_AREA.width
        _, height = self.renderer.text_size("Ag", role)
        scale = 1.0
        lines = tuple(self._wrap(beat.text, width, role))
        if len(lines) > 1:
            scale = min(scale, DIALOGUE_LINE_PIXELS / height)
            lines = tuple(self._wrap(beat.text, width / scale, role))
        while len(lines) > DIALOGUE_LINE_COUNT:
            scale *= 0.9
            lines = tuple(self._wrap(beat.text, width / scale, role))
        if len(lines) == DIALOGUE_LINE_COUNT:
            last_line_y = TEXT_AREA.y + TEXT_AREA.height - DIALOGUE_LINE_PIXELS
            if last_line_y + height * scale > ADVANCE_HINT_AREA.y:
                label_width, _ = self.renderer.text_size("AUTO", "indicator")
                indicator_left = (
                    ADVANCE_HINT_AREA.x + ADVANCE_HINT_AREA.width / 2
                    - ADVANCE_HINT_HALF_WIDTH_PIXELS - AUTO_INDICATOR_GAP_PIXELS - label_width
                )
                last_width, _ = self.renderer.text_size(lines[-1], role)
                if last_width:
                    scale = min(scale, (indicator_left - TEXT_AREA.x - 10) / last_width)
        widest = max(self.renderer.text_size(line, role)[0] for line in lines)
        if widest:
            scale = min(scale, width / widest)
        self.dialogue_lines = tuple(self._wrap(beat.text, width / scale, role))
        self.dialogue_body_role = role
        self.dialogue_scale = scale
        self.dialogue_speaker_role, self.dialogue_speaker_bold = self.dialogue_fonts.speaker_role(
            _display_speaker(beat.speaker)
        )

    @property
    def opening_active(self):
        return self.opening_background is not None and self.opening_elapsed_seconds < OPENING_FADE_SECONDS

    @property
    def tv_off_active(self):
        return self.tv_off_seconds is not None

    @property
    def _tv_news_ready(self):
        """뉴스 화면 효과를 쓸 수 있는지. 배경 이미지가 없으면 효과도 생략한다."""
        return (self.screen_effects and self.tv_effect is not None and self.opening_background is not None
                and self.opening_background.texture is not None)

    def _use_playback(self, playback, *, start_opening=False):
        self.tv_off_seconds = None
        if self.playback is None or self.scene is not playback.scene:
            if self.tv_effect is not None:
                self.tv_effect.close()
                self.tv_effect = None
            if self.opening_background is not None:
                self.opening_background.close()
                self.opening_background = None
            self._close_scene_backdrops()
            opening = playback.scene.opening
            if opening is not None and not self.preview:
                path = OPENING_ART_DIR / opening.art if opening.art is not None else None
                self.opening_background = AdvOpeningBackground(self.renderer.pico, path)
                if opening.effect == TV_NEWS_EFFECT and self.opening_background.texture is not None:
                    self.tv_effect = AdvTvEffect(self.renderer.pico, self.window_size[1])
            if not self.preview:
                for backdrop in playback.scene.backdrops:
                    if backdrop.art not in self.scene_backdrops:
                        self.scene_backdrops[backdrop.art] = AdvOpeningBackground(
                            self.renderer.pico, OPENING_ART_DIR / backdrop.art)
        self.opening_elapsed_seconds = 0.0 if start_opening and self.opening_background else OPENING_FADE_SECONDS
        if self.playback is None:
            self.mouse = (-1, -1)
        self.playback = playback
        self.scene = playback.scene
        self.storage.scene = playback.scene
        self.finished = self.campaign and playback.current is None
        self._set_overlay("")
        if not self.preview:
            try:
                count = self.storage.read_count(playback.language, playback.flags)
                playback.read_count = max(playback.read_count, min(count, len(playback.beats)))
            except (ValueError, OSError):
                self._show_notice("읽은 위치 불러오기 실패", "Could not load reading progress")
        self._reset_text()

    def _set_overlay(self, overlay):
        if self.overlay == "settings" and overlay != "settings":
            self.dialogue_controls.cancel(self.renderer.pico)
        self.overlay = overlay
        self.ctrl_keys.clear()
        self.mode = ""
        self.elapsed_seconds = 0.0
        self.notice_seconds = 0.0
        self._stop_beep()

    def _stop_beep(self):
        if self.beep is not None and self.beep.playing:
            self.beep.stop()

    def _reset_text(self, *, complete=False):
        beat = self.playback.current
        self._refresh_dialogue_lines()
        complete = complete or self.text_speed == "none"
        self.visible_characters = len(beat.text) if beat and complete else 0.0
        self.title_card = TitleCard(beat.text) if beat and beat.kind == "title_card" else None
        if self.title_card is not None and complete:
            self.title_card.finish_typing()
        self.advance_hint_seconds = 0.0
        self._radio_opened = False
        self._radio_wait_seconds = 0.0
        self._show_portrait()

    @property
    def _text_complete(self):
        beat = self.playback.current if self.playback is not None else None
        return beat is not None and self.visible_characters >= len(beat.text)

    def _advance_input(self):
        beat = self.playback.current
        if beat is not None and self.visible_characters < len(beat.text):
            self.visible_characters = len(beat.text)
            if self.title_card is not None:
                self.title_card.finish_typing()
            self.elapsed_seconds = 0.0
            self._stop_beep()
        else:
            self._leave_beat()

    def _leave_beat(self):
        """제목 카드은 퇴장 연출을 거친다. 퇴장 중 다시 넘기면 바로 다음 항목으로 간다."""
        title = self.title_card
        if title is not None and not title.exiting:
            title.start_exit()
        else:
            self._advance()

    def _advance(self, *, skipping=False):
        if self.playback.current is None:
            if not self.campaign:
                self._activate("language")
            return
        self._stop_beep()
        previous_count = self.playback.read_count
        self.playback.advance()
        if self.playback.read_count > previous_count:
            try:
                self.storage.save_read_count(self.playback.language, self.playback.read_count, self.playback.flags)
            except (ValueError, OSError):
                self._show_notice("읽은 위치 기록 실패", "Could not save reading progress")
        self.elapsed_seconds = 0.0
        keep_skipping = skipping and self.playback.can_skip(self.options)
        self._reset_text(complete=keep_skipping)
        # 뉴스 마지막 대사에서 넘어갈 때만 TV를 끈다. SKIP과 불러오기에서는 생략한다.
        if (self._tv_news_ready and not skipping and not self.ctrl_keys and self.mode != "skip"
                and self.playback.current is not None
                and self.playback.position == self.scene.opening.beats):
            self.tv_off_seconds = 0.0
        if self.playback.current is None:
            self.finished = self.campaign
            if not self.campaign:
                self.mode = ""
                self.ctrl_keys.clear()

    def _reveal_text(self, delta_seconds):
        beat = self.playback.current
        end = len(beat.text)
        title = self.title_card
        if title is not None:
            # 제목 카드은 대사 속도 대신 자체 시간표로 찍는다.
            before = title.typed_count
            title.advance(delta_seconds)
            self._play_typewriter(before, title.typed_count)
            if title.typed:
                self.visible_characters = end
            return self.visible_characters >= end
        if self.visible_characters >= end:
            return True
        if self._radio_hold(beat, delta_seconds):
            return False
        first = int(self.visible_characters)
        speed = ADV_TEXT_SPEEDS[self.text_speed]
        self.visible_characters = min(end, self.visible_characters + delta_seconds * speed) if speed else end
        if not (speed and self.beep is not None and beat.kind == "dialogue" and beat.speaker):
            return False
        last = int(self.visible_characters)
        voice = self.voices.get(beat.speaker)
        try:
            if voice is not None:
                self._play_voice(voice, beat, first, last, speed)
            elif self.scene.scene_id == "scene_00":
                count = sum(not char.isspace() for char in beat.text[first:last])
                if count:
                    self.beep.play(count)
        except OSError:
            self.beep.close()
            self.beep = None
            self._show_notice("비프 재생 실패", "Could not play the dialogue beep")
        return False

    def _play_typewriter(self, before, after):
        """제목 카드에 새로 찍힌 글자마다 자판 소리를 넣는다. 즉시 완성으로 글자가 몰려도 소리는 프레임당 최대 개수까지만 낸다."""
        if self.effects is None:
            return
        for _ in range(min(after - before, TYPEWRITER_MAX_PER_FRAME)):
            self.effects.play("title_card_key")

    def _radio_line(self, beat):
        return self.comm_portrait or beat.speaker in self.comm_speakers

    def _radio_hold(self, beat, delta_seconds):
        """통신 대사는 송신 시작음(치익)을 먼저 내고, 그 소리가 끝날 때까지 글자를 멈춘다."""
        if self._radio_wait_seconds > 0:
            self._radio_wait_seconds -= delta_seconds
            return self._radio_wait_seconds > 0
        speed = ADV_TEXT_SPEEDS[self.text_speed]
        voice = self.voices.get(beat.speaker)
        if (self._radio_opened or self.visible_characters > 0 or not speed or self.beep is None
                or voice is None or beat.kind != "dialogue" or not self._radio_line(beat)):
            return False
        voice.configure(speed, self.voice_gain)
        self._radio_opened = True
        try:
            self.beep.queue((voice.radio_cue(closing=False),))
        except OSError:
            self.beep.close()
            self.beep = None
            self._show_notice("비프 재생 실패", "Could not play the dialogue beep")
            return False
        self._radio_wait_seconds = voice.radio.open_seconds
        return True

    def _play_voice(self, voice, beat, first, last, speed):
        """새로 나타난 글자의 음절을 넣는다. 통신 대사는 무전 음색과 송신 끝 소리를 붙인다."""
        voice.configure(speed, self.voice_gain)
        radio = self._radio_line(beat)
        buffers = voice.line_buffers(beat.text, first, last, radio=radio)
        # 글자보다 소리가 밀리면 음절을 건너뛴다. 음절 길이는 글자 간격에 맞춘다.
        self.beep.queue(buffers, max_backlog_seconds=voice.seconds)
        if radio and self._radio_opened and last >= len(beat.text):
            self.beep.queue((voice.radio_cue(closing=True),))

    def update(self, delta_seconds):
        self.notice_seconds = max(0, self.notice_seconds - delta_seconds)
        if self.effects is not None:
            self.effects.update(delta_seconds)
        if self.overlay or self.playback is None:
            return
        if self.portrait is not None:
            self.portrait.update(delta_seconds)
        if self.opening_background is not None:
            was_opening = self.opening_active
            self.opening_elapsed_seconds += delta_seconds
            if was_opening:
                return
        if self.tv_off_seconds is not None:
            self.tv_off_seconds += delta_seconds
            if self.tv_off_seconds >= OFF_TOTAL_SECONDS:
                self.tv_off_seconds = None
            return
        menu_step = delta_seconds / MENU_SLIDE_SECONDS
        if MENU_TRIGGER_TOP_PIXELS <= self.mouse[1] < self.window_size[1]:
            self.menu_progress = min(1.0, self.menu_progress + menu_step)
        else:
            self.menu_progress = max(0.0, self.menu_progress - menu_step)
        if self.playback.current is None:
            return
        title = self.title_card
        if title is not None and title.exiting:
            title.advance(delta_seconds)
            if title.gone:
                self._advance()
            return
        text_complete = self._text_complete
        if text_complete:
            self.advance_hint_seconds += delta_seconds
        skip = bool(self.ctrl_keys) or self.mode == "skip"
        if skip:
            if not self.playback.can_skip(self.options):
                if self.mode == "skip":
                    self.mode = ""
                self.elapsed_seconds = 0.0
                self._reveal_text(delta_seconds)
                return
            self.visible_characters = len(self.playback.current.text)
            if title is not None:
                title.finish_typing()
            if self.beep is not None and self.beep.playing:
                if not self.options.voice:
                    return
                self.beep.stop()
            if self.ctrl_keys:
                if text_complete:
                    self._advance(skipping=True)
                return
            interval = SKIP_INTERVAL_SECONDS
        elif self._reveal_text(delta_seconds) and self.mode == "auto":
            line_count = 1 if title is not None else len(self.dialogue_lines)
            interval = line_count * ADV_AUTO_LINE_SECONDS[self.auto_speed]
        else:
            return
        self.elapsed_seconds += delta_seconds
        if self.elapsed_seconds >= interval:
            if skip:
                self._advance(skipping=True)
            else:
                self._leave_beat()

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

    def _listed_slots(self, overlay):
        """저장·불러오기 화면의 슬롯. 자동 체크포인트 슬롯은 캠페인의 불러오기에만 보인다."""
        if overlay == "load" and self.campaign:
            return (*self.storage.slots, self.storage.auto_slot)
        return self.storage.slots

    def _open_slots(self, overlay):
        self.slots = {}
        for slot in self._listed_slots(overlay):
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
        self.history_entries = []
        y = HISTORY_AREA.y
        text_width = HISTORY_AREA.width - 2 * BACKLOG_PADDING_X_PIXELS
        for beat in self.playback.backlog:
            if self.history_entries:
                y += BACKLOG_ENTRY_GAP_PIXELS
            lines = [(_display_speaker(beat.speaker), "#94C5DF")] if beat.speaker else []
            lines.extend((line, self.text_colors[beat.kind]) for line in self._wrap(beat.text, text_width, "small"))
            height = 2 * BACKLOG_PADDING_Y_PIXELS + len(lines) * BACKLOG_LINE_PIXELS
            self.history_entries.append((Rect(HISTORY_AREA.x, y, HISTORY_AREA.width, height), lines))
            y += height
        self.history_limit = max(0, y - (HISTORY_AREA.y + HISTORY_AREA.height))
        self.history_offset = self.history_limit
        self._set_overlay("backlog")

    def _scroll_backlog(self, change):
        self.history_offset = max(0, min(self.history_limit, self.history_offset + change))

    def _jump_scene(self):
        """현재 씬을 끝난 상태로 만든다. 다음 씬이나 전투 연결은 캠페인 소유자가 처리한다."""
        self._set_overlay("")
        if self.playback.current is None:
            return
        # 건너뛴 대사는 읽은 위치로 저장하지 않는다.
        self.playback.position = len(self.playback.beats)
        self._reset_text()
        self.finished = self.campaign

    def _activate(self, action):
        if action in LANGUAGES:
            self._use_playback(AdvPlayback(self.scene, action), start_opening=True)
        elif action == "language":
            if self.campaign:
                self.leave_requested = True
                return
            self.playback = None
            self.menu_progress = 0.0
            self._set_overlay("")
        elif action in ("auto", "skip"):
            self.mode = "" if self.mode == action else action
            self.elapsed_seconds = 0.0
            if self.mode == "skip" and not self.playback.can_skip(self.options):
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
            if self.open_settings is None:
                self._set_overlay(action)
            else:
                self._set_overlay("")
                self.open_settings()
        elif action == "close":
            self._set_overlay("")
        elif action == "jump":
            if self.playback.current is not None:
                self._set_overlay(action)
        elif action == "jump_confirm":
            self._jump_scene()
        elif action in self.storage.slots or action == self.storage.auto_slot:
            if self.overlay == "save" and action in self.storage.slots:
                self._save(action)
            elif self.overlay == "load":
                self._load(action)
        elif action in ADV_TEXT_SPEEDS:
            try:
                self.storage.save_text_speed(action)
            except OSError:
                self._show_notice("대사 표시 설정 저장 실패", "Could not save the text speed setting")
            else:
                self.text_speed = action
                if action == "none":
                    self._reset_text(complete=True)
        elif action.startswith("auto_speed_"):
            speed = action.removeprefix("auto_speed_")
            try:
                self.storage.save_auto_speed(speed)
            except OSError:
                self._show_notice("AUTO 속도 저장 실패", "Could not save the AUTO speed")
            else:
                self.auto_speed = speed
        else:
            options = replace(self.options, **{action: not getattr(self.options, action)})
            try:
                self.storage.save_options(options)
            except OSError:
                self._show_notice("ADV 설정 저장 실패", "Could not save ADV settings")
            else:
                self.options = options

    def handle_event(self, event):
        if self.opening_active or self.tv_off_active:
            return
        pico = self.renderer.pico
        ctrl = (pico.SDLK_LCTRL, pico.SDLK_RCTRL)
        if event.type == pico.SDL_MOUSEMOTION:
            self.mouse = (event.x, event.y)
        if self.overlay == "settings" and self.dialogue_controls.handle_event(event, pico, self.dialogue_style):
            return
        if event.type == pico.SDL_WINDOWEVENT:
            if event.window_event == pico.SDL_WINDOWEVENT_FOCUS_LOST:
                self.ctrl_keys.clear()
                self.elapsed_seconds = 0.0
            elif event.window_event == pico.SDL_WINDOWEVENT_LEAVE:
                self.mouse = (-1, -1)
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
                change = {pico.SDLK_UP: -60, pico.SDLK_DOWN: 60,
                          pico.SDLK_PAGEUP: -620, pico.SDLK_PAGEDOWN: 620}[event.key]
                self._scroll_backlog(change)
            elif not self.overlay and self.playback is None and event.key in (pico.SDLK_1, pico.SDLK_2):
                self._activate("ko" if event.key == pico.SDLK_1 else "en")
            elif not self.overlay and self.playback is not None:
                if event.key in ctrl:
                    self.ctrl_keys.add(event.key)
                    self.elapsed_seconds = 0.0
                elif event.key in (pico.SDLK_RETURN, pico.SDLK_SPACE):
                    self._advance_input()
        elif event.type == pico.SDL_MOUSEWHEEL and self.overlay == "backlog":
            self._scroll_backlog(-event.y * 92)
        elif event.type == pico.SDL_MOUSEBUTTONDOWN and event.button == pico.SDL_BUTTON_LEFT:
            for button in self._buttons():
                if button.rect.contains(event.x, event.y):
                    if button.enabled:
                        self._activate(button.action)
                    return
            if not self.overlay and self.playback is not None and (
                self._dialogue_click_area().contains(event.x, event.y)
                or (self._text_complete and ADVANCE_HINT_AREA.contains(event.x, event.y))
            ):
                self._advance_input()

    def _dialogue_click_area(self):
        if self.title_card is None:
            return TEXT_AREA
        # 제목 카드은 대사 영역보다 왼쪽에서 시작하므로 화면 폭 전체를 받는다.
        return Rect(0, TEXT_AREA.y, self.window_size[0], TEXT_AREA.height)

    def _buttons(self):
        if self.overlay == "jump":
            return jump_buttons(self._label)
        if self.overlay:
            label = self._label("닫기", "Close")
            buttons = [Button("close", "close", label, Rect(1520, FOOTER_TOP_PIXELS, 200, FOOTER_HEIGHT_PIXELS))]
            if self.overlay in ("save", "load"):
                for index, slot in enumerate(self._listed_slots(self.overlay)):
                    saved = self.slots[slot]
                    if isinstance(saved, AdvPlayback):
                        progress = (f"{saved.position + 1:02d} / {len(saved.beats):02d}" if saved.current
                                    else self._label("완료", "Complete"))
                        scene = saved.scene.scene_id.removeprefix("scene_").replace("_", " ").upper()
                        prefix = f"SCENE {scene}   ·   " if self.campaign else ""
                        label = f"{prefix}{LANGUAGES[saved.language]}   ·   {progress}"
                    else:
                        label = saved or self._label("빈 슬롯", "Empty slot")
                    enabled = self.overlay == "save" or isinstance(saved, AdvPlayback)
                    name = "AUTO" if slot == self.storage.auto_slot else slot
                    buttons.append(Button(slot, slot, f"{name}      {label}", Rect(200, 240 + index * 128, 1040, 96),
                                          enabled=enabled))
            elif self.overlay == "settings":
                for index, (field, ko, en) in enumerate(SKIP_SETTINGS):
                    buttons.append(Button(field, field, self._label(ko, en), Rect(200, 256 + index * 90, 720, 70)))
                for index, (speed, ko, en) in enumerate(TEXT_SPEED_LABELS):
                    buttons.append(Button(speed, speed, self._label(ko, en), Rect(200 + index * 190, 730, 170, 62)))
                for index, (speed, ko, en) in enumerate(AUTO_SPEED_LABELS):
                    seconds = ADV_AUTO_LINE_SECONDS[speed]
                    label = self._label(f"{ko} · {seconds:g}초/줄", f"{en} · {seconds:g} s/line")
                    action = f"auto_speed_{speed}"
                    buttons.append(Button(action, action, label, Rect(200 + index * 254, 882, 234, 62)))
            return buttons
        if self.playback is None:
            return [
                Button(code, code, label, Rect(606 + index * 368, FOOTER_TOP_PIXELS, 340, FOOTER_HEIGHT_PIXELS))
                for index, (code, label) in enumerate(LANGUAGES.items())
            ]
        if not self.menu_progress:
            return []
        hidden_y = self.window_size[1]
        menu_y = hidden_y + (SCENE_MENU_TOP_PIXELS - hidden_y) * smooth_step(self.menu_progress)
        controls = (("save", "Save"), ("load", "Load"), ("quick_save", "Q.Save"), ("quick_load", "Q.Load"),
                    ("auto", "AUTO"), ("skip", "SKIP"), ("jump", "Jump"), ("backlog", "Backlog"),
                    ("settings", self._label("설정", "Settings")))
        step = SCENE_MENU_BUTTON_WIDTH_PIXELS + SCENE_MENU_GAP_PIXELS
        menu_x = (self.window_size[0] - (len(controls) * step - SCENE_MENU_GAP_PIXELS)) / 2
        return [
            Button(action, action, label,
                   Rect(menu_x + index * step, menu_y, SCENE_MENU_BUTTON_WIDTH_PIXELS, SCENE_MENU_BUTTON_HEIGHT_PIXELS),
                   enabled=self.playback.current is not None or action not in ("auto", "skip", "jump"))
            for index, (action, label) in enumerate(controls)
        ]

    def _draw_menu_button(self, button, rect, label_y, color, *, expanded):
        """평소에는 아이콘만, 호버하거나 켜 둔 항목은 아이콘과 이름을 함께 가운데에 둔다."""
        size = ICON_LABEL_PIXELS if expanded else ICON_ONLY_PIXELS
        width = size
        if expanded:
            width += ICON_LABEL_GAP_PIXELS + self.renderer.text_size(button.label, "menu")[0]
        left = round(rect.x + (rect.width - width) / 2)
        self.menu_icons.draw(button.action, left, rect.y + (rect.height - size) / 2, size, color)
        if expanded:
            self.renderer.text(button.label, left + size + ICON_LABEL_GAP_PIXELS, label_y, "menu", color)

    def _draw_controls(self, *, offset=(0, 0)):
        menu = self.playback is not None and not self.overlay
        role = "menu" if menu else "small"
        label_height = self.renderer.text_size("Ag", role)[1] if menu else 32
        selected_settings = (self.text_speed, f"auto_speed_{self.auto_speed}") if self.overlay == "settings" else ()
        for button in self._buttons():
            selected = button.action == self.mode or button.action in selected_settings
            hovered = button.enabled and button.rect.contains(*self.mouse)
            color = self.colors["menu"] if button.enabled else "#667282"
            rect = button.rect.translated(*offset) if offset != (0, 0) else button.rect
            if selected or hovered:
                color = "#ECF8FF"
                self.renderer.rect(rect, "#263847")
            label_y = rect.y + (rect.height - label_height) / 2
            if self.overlay == "settings" and button.action in ("unread", "live2d", "voice"):
                box = Rect(rect.x + 16, label_y, 32, 32)
                self.renderer.rect(box, color, filled=False)
                if getattr(self.options, button.action):
                    self.renderer.text("✓", box.x + 16, label_y, "small", color, align="center")
                self.renderer.text(button.label, rect.x + 68, label_y, "small", color)
            elif menu:
                self._draw_menu_button(button, rect, label_y, color, expanded=selected or hovered)
            else:
                self.renderer.text(button.label, rect.x + rect.width / 2, label_y, role, color, align="center")

    def _draw_overlay(self):
        titles = {"save": "Save", "load": "Load", "settings": self._label("설정", "Settings"),
                  "backlog": "Backlog"}
        self.renderer.clear("#121C26")
        self.renderer.text(titles[self.overlay], 200, 95, "heading", "#F1F2F4")
        if self.overlay == "backlog":
            with self.renderer.clip(HISTORY_AREA):
                for rect, lines in self.history_entries:
                    box = rect.translated(0, -self.history_offset)
                    if box.y + box.height <= HISTORY_AREA.y or box.y >= HISTORY_AREA.y + HISTORY_AREA.height:
                        continue
                    self.renderer.rect(box, "#192630")
                    self.renderer.rect(box, "#334552", filled=False)
                    x, y = box.x + BACKLOG_PADDING_X_PIXELS, box.y + BACKLOG_PADDING_Y_PIXELS
                    for text, color in lines:
                        self.renderer.text(text, x, y, "small", color)
                        y += BACKLOG_LINE_PIXELS
        elif self.overlay == "settings":
            help_text = self._label("스킵 설정", "Skip settings")
            beep_help = self._label("이 장면의 음성 스킵은 대사 비프에 적용한다.",
                                    "Skip voice applies to dialogue beeps in this scene.")
            text_speed = self._label("대사 스크롤링", "Text speed")
            self.renderer.text(help_text, 200, 200, "small", "#A0ADBD")
            self.renderer.text(beep_help, 200, 529, "small", "#A0ADBD")
            self.renderer.text(text_speed, 200, 675, "small", "#A0ADBD")
            self.renderer.text(self._label("AUTO 속도", "AUTO speed"), 200, 827, "small", "#A0ADBD")

    def update_preview(self, delta_seconds):
        if self._reveal_text(delta_seconds):
            self.advance_hint_seconds += delta_seconds
            if self.advance_hint_seconds >= ADV_AUTO_LINE_SECONDS[self.auto_speed]:
                self._reset_text()

    def draw_preview(self, viewport, *, transparency_percent=None):
        if transparency_percent is not None:
            self.renderer.pico.SDL_SetTextureAlphaMod(self.gradient, round(255 * (1 - transparency_percent / 100)))
        try:
            self._draw_scene(viewport)
        finally:
            if transparency_percent is not None:
                alpha = round(255 * (1 - self.dialogue_style.transparency_percent / 100))
                self.renderer.pico.SDL_SetTextureAlphaMod(self.gradient, alpha)

    def draw_overlay(self, *, shade=1.0, advance_hint=True, compact_portrait=False, portrait=True):
        """교전 화면 위에 대화창만 그린다. 화면 지우기·배경·하단 메뉴는 그리지 않는다.

        `shade`는 대화창 배경 그라데이션 진하기에 곱하는 0~1 배율이다. 교전이 계속되는 동안 옅게 한다.
        `advance_hint`를 끄면 클릭해서 넘기라는 화살표를 그리지 않는다.
        `compact_portrait`는 교전이 보이도록 인물을 작은 상반신 배치로 그린다. `portrait`를 끄면 인물을 숨긴다.
        """
        if not 0 <= shade <= 1:
            raise ValueError("대화창 배경 진하기 배율은 0~1이어야 한다.")
        pico = self.renderer.pico
        alpha = round(255 * (100 - self.dialogue_style.transparency_percent) / 100)
        if shade != 1:
            pico.SDL_SetTextureAlphaMod(self.gradient, round(alpha * shade))
        self.show_advance_hint = advance_hint
        self.portrait_layout = "compact" if compact_portrait else "standing"
        self.portrait_visible = portrait
        try:
            self._draw_scene(overlay=True)
        finally:
            self.show_advance_hint = True
            self.portrait_layout, self.portrait_visible = "standing", True
            if shade != 1:
                pico.SDL_SetTextureAlphaMod(self.gradient, alpha)

    def handle_overlay_event(self, event):
        """교전 위 대화창의 입력. 메뉴·저장 없이 넘기기와 Ctrl 빨리 넘기기만 받는다."""
        pico = self.renderer.pico
        ctrl = (pico.SDLK_LCTRL, pico.SDLK_RCTRL)
        if event.type == pico.SDL_KEYDOWN and event.key in ctrl:
            self.ctrl_keys.add(event.key)
            self.elapsed_seconds = 0.0
        elif event.type == pico.SDL_KEYUP and event.key in ctrl:
            self.ctrl_keys.discard(event.key)
        elif ((event.type == pico.SDL_KEYDOWN and event.key in (pico.SDLK_RETURN, pico.SDLK_SPACE))
              or (event.type == pico.SDL_MOUSEBUTTONDOWN and event.button == pico.SDL_BUTTON_LEFT)):
            if self.playback is not None:
                self._advance_input()

    def _draw_scene(self, viewport=None, *, overlay=False):
        renderer = self.renderer
        beat = self.playback.current if self.playback else None
        opening = self.playback is not None and self.playback.position == 0
        show_backdrop = (viewport is None and not overlay and self.playback is not None
                         and self.opening_background is not None
                         and self.playback.position < self.scene.opening.beats)
        current = self.scene.backdrop_at(self.playback.position) if self.playback is not None else None
        scene_backdrop = self.scene_backdrops.get(current.art) if current is not None else None
        show_scene_backdrop = (viewport is None and not overlay and scene_backdrop is not None
                               and scene_backdrop.texture is not None)
        width, height = self.window_size
        # 미리보기는 축소하지 않고 대사 영역을 잘라 본편과 같은 글자 크기로 보여 준다.
        offset_x = viewport.x + (viewport.width - width) / 2 if viewport else 0
        offset_y = (viewport.y + viewport.height - DIALOGUE_BOTTOM_PIXELS - PREVIEW_BOTTOM_PADDING_PIXELS
                    if viewport else 0)

        def point(x, y):
            return offset_x + x, offset_y + y

        def text(value, x, y, role, color, *, scale=1, clip_rect=None, **options):
            if clip_rect:
                clip_rect = clip_rect.translated(offset_x, offset_y)
            renderer.text(value, *point(x, y), role, color, clip_rect=clip_rect,
                          scale_x=scale, scale_y=scale, **options)

        if viewport:
            renderer.rect(viewport, self.colors["background"])
        elif not overlay:
            renderer.clear("#000000" if show_backdrop or show_scene_backdrop else "#11161D" if opening
                           else self.colors["background"])
        tv_off = (power_off_state(self.tv_off_seconds)
                  if viewport is None and not overlay and self.tv_off_active else None)
        if tv_off is not None:
            renderer.clear("#000000")
            if tv_off["phase"] != "reveal":
                self.tv_effect.draw_power_off(self.opening_background, self.window_size, tv_off)
            elif show_scene_backdrop:
                scene_backdrop.draw(renderer, self.window_size, tv_off["progress"] * OPENING_FADE_SECONDS)
            return
        if show_backdrop:
            self.opening_background.draw(renderer, self.window_size, self.opening_elapsed_seconds)
            if self._tv_news_ready:
                self.tv_effect.draw_broadcast(self.opening_background, self.window_size,
                                              self.opening_elapsed_seconds,
                                              smooth_step(self.opening_elapsed_seconds / OPENING_FADE_SECONDS))
            if self.opening_active:
                return
        elif show_scene_backdrop:
            scene_backdrop.draw(renderer, self.window_size, OPENING_FADE_SECONDS)
        if viewport is None:
            self._draw_portrait()
        with renderer.clip(viewport) if viewport else nullcontext():
            pico = renderer.pico
            left, top = point(0, GRADIENT_TOP_PIXELS)
            target = pico.SDL_Rect(round(left), round(top), width, height - GRADIENT_TOP_PIXELS)
            pico.SDL_RenderCopy(pico.renderer, self.gradient, None, byref(target))
            if self.playback is None:
                return
            if self.title_card is not None:
                draw_title_card(renderer, self.title_card, point(0, 0))
            else:
                self._draw_lines(beat, text, point)

    def idle_comm(self, delta_seconds):
        """대사가 없는 동안 통신창의 인물을 기본 분위기로 유지한다."""
        if self.portrait is None or not self.portrait_config.comm_persist:
            return
        if self.portrait_state.visible:
            self.portrait.show(replace(self.portrait_state, mood=self.portrait_config.default_mood))
        self.portrait.update(delta_seconds)

    def draw_comm(self):
        """대화창 없이 통신창만 그린다."""
        if self.portrait is not None and self.portrait_config.comm_persist:
            self.portrait_layout = "compact"
            try:
                self._draw_portrait()
            finally:
                self.portrait_layout = "standing"

    def _draw_portrait(self):
        if self.portrait is None or not self.portrait_visible:
            return
        config = self.portrait_config
        layout = config.layouts[self.portrait_layout]
        beat = self.playback.current if self.playback is not None else None
        hologram = self.comm_portrait or (beat is not None and beat.speaker in config.comm_speakers)
        opacity = self.portrait.opacity
        framed = bool(layout.panel_color) and opacity > 0
        if framed:
            self.renderer.rect(Rect(*layout.rect_px), layout.panel_color, layout.panel_opacity * opacity)
        self.renderer.flush_batch()
        try:
            self.portrait.draw(self.portrait_layout, hologram=hologram)
        except (OSError, RuntimeError) as error:
            print(f"Live2D 스탠딩을 끈다: {error}")
            self._close_portrait()
            return
        if framed and hologram:
            self._draw_comm_frame(layout.rect_px, config.hologram_tint, opacity)

    def _draw_comm_frame(self, rect_px, color, opacity):
        """통신창의 얇은 테두리와 모서리 표시."""
        x, y, width, height = rect_px
        for edge in ((x, y, width, 1), (x, y + height - 1, width, 1), (x, y, 1, height), (x + width - 1, y, 1, height)):
            self.renderer.rect(Rect(*edge), color, 0.35 * opacity)
        for corner_x, step_x in ((x, 1), (x + width, -1)):
            for corner_y, step_y in ((y, 1), (y + height, -1)):
                for wide, tall in ((28, 3), (3, 28)):
                    self.renderer.rect(Rect(min(corner_x, corner_x + wide * step_x),
                                            min(corner_y, corner_y + tall * step_y), wide, tall), color, 0.9 * opacity)

    def _draw_lines(self, beat, text, point):
        renderer = self.renderer
        y = TEXT_AREA.y + TEXT_AREA.height - DIALOGUE_LINE_COUNT * DIALOGUE_LINE_PIXELS
        if beat is None:
            completed = self._label("장면 완료", "Scene complete")
            text(completed, TEXT_AREA.x, y, self.dialogue_fonts.body_role(completed), self.text_colors["narration"])
            return
        if beat.speaker:
            name = _display_speaker(beat.speaker)
            _, height = renderer.text_size(name, self.dialogue_speaker_role, bold=self.dialogue_speaker_bold)
            scale = min(1.0, SPEAKER_MAX_HEIGHT_PIXELS / height)
            text(name, TEXT_AREA.x, y - SPEAKER_OFFSET_PIXELS, self.dialogue_speaker_role, self.colors["speaker"],
                          scale=scale, bold=self.dialogue_speaker_bold)
        body_role = self.dialogue_body_role
        scale = self.dialogue_scale
        remaining = int(self.visible_characters)
        for line in self.dialogue_lines:
            if remaining <= 0:
                break
            clip_rect = None
            if remaining < len(line):
                width, height = renderer.text_size(line[:remaining], body_role)
                clip_rect = Rect(TEXT_AREA.x, y, width * scale, round(height * scale))
            text(line, TEXT_AREA.x, y, body_role, self.text_colors[beat.kind], clip_rect=clip_rect,
                          scale=scale)
            remaining -= len(line) + 1
            y += DIALOGUE_LINE_PIXELS
        hint = ADVANCE_HINT_AREA
        center_x = hint.x + hint.width / 2
        arrow_top_y = hint.y + ADVANCE_HINT_TOP_INSET_PIXELS
        arrow_half_width, arrow_height = ADVANCE_HINT_HALF_WIDTH_PIXELS, 13
        if self.mode == "auto":
            _, label_height = renderer.text_size("AUTO", "indicator")
            label_y = arrow_top_y + (arrow_height - label_height) / 2
            text("AUTO", center_x - arrow_half_width - AUTO_INDICATOR_GAP_PIXELS,
                          label_y, "indicator", self.colors["cue"], align="right")
        if self._text_complete and self.show_advance_hint:
            phase = tau * self.advance_hint_seconds / ADVANCE_HINT_PERIOD_SECONDS
            top_y = arrow_top_y + ADVANCE_HINT_FLOAT_PIXELS * sin(phase)
            renderer.filled_triangle(point(center_x - arrow_half_width, top_y), point(center_x + arrow_half_width, top_y),
                                     point(center_x, top_y + arrow_height), self.colors["cue"])

    def draw_intro_menu(self, offset):
        self.renderer.clear("#000000")
        self._draw_controls(offset=offset)

    def draw(self):
        if self.overlay == "jump":
            self._draw_scene()
            draw_jump_panel(self.renderer, self.scene.summary(self.playback.language),
                            self._label, self._wrap)
        elif self.overlay:
            self._draw_overlay()
        else:
            self._draw_scene()
        self._draw_controls()
        if self.overlay == "settings":
            style = self.dialogue_style
            font = self.dialogue_fonts.catalog[style.font].label
            self.dialogue_controls.draw(self.renderer, style, font, self.mouse, self._label)
        if self.notice_seconds:
            self.renderer.text(self.notice, 1720, 115, "small", "#F3D4A7", align="right")
