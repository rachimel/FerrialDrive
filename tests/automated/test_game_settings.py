"""품질 기본값·원자적 저장·취소·메뉴 입력 차단·실행용 프로필 선택을 검사한다."""

from pathlib import Path
from dataclasses import replace
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ferrial_drive.settings import GAME_FPS_LIMITS, GameSettings, GameSettingsStore, SCREEN_RESOLUTIONS
from ferrial_drive.ui.settings import GraphicsSettingsMenu
from ferrial_drive.ui.config import UiConfig


def movement_application():
    from ferrial_drive.combat.movement_application import MovementApplication

    app = MovementApplication(ROOT / "samples/sword_movement/movement_config.json")
    app.game_settings = GameSettings("low")
    app.pico = None
    return app


class GameSettingsTests(unittest.TestCase):
    def test_combat_settings_save_frame_pacing_and_restore_vsync_on_failed_write(self):
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as folder:
            store = GameSettingsStore(Path(folder) / "preferences.json")
            menu = GraphicsSettingsMenu(store)
            config = UiConfig(ROOT / "samples/ui_unit_test_v2/ui_config.json")
            menu.enable_buttons(config)
            pacing = [button for button in menu.buttons(config)
                      if button.action.startswith(("fps_", "vsync_"))]
            self.assertEqual([button.action for button in pacing],
                             ["fps_60", "fps_120", "fps_144", "fps_165", "vsync_off", "vsync_on"])
            canvas = SimpleNamespace(info=SimpleNamespace(vsync_flag=False))
            canvas.set_vsync = Mock(side_effect=lambda enabled: setattr(canvas.info, "vsync_flag", enabled))
            app = movement_application()
            menu.prepare_apply = app.prepare_settings
            menu.open()
            menu.perform("fps_144")
            menu.perform("vsync_on")
            with patch("ferrial_drive.rendering.canvas._active_canvas", canvas):
                with patch.object(store, "save", side_effect=OSError("저장 실패")):
                    self.assertIsNone(menu.perform("settings_save"))
                self.assertFalse(canvas.info.vsync_flag)
                self.assertFalse(store.load().vsync)
                self.assertEqual(app.frame_rate_limit, 60)
                self.assertEqual(menu.perform("settings_save"), "settings_saved")
                self.assertTrue(canvas.info.vsync_flag)
                self.assertTrue(app.vsync_enabled)
                self.assertEqual(app.frame_rate_limit, 144)
            self.assertTrue(store.load().vsync)
            self.assertEqual(store.load().fps_limit, 144)

    def test_main_settings_saves_only_supported_fps_limits(self):
        from game.settings_menu import GameSettingsMenu

        with tempfile.TemporaryDirectory() as folder:
            store = GameSettingsStore(Path(folder) / "preferences.json")
            menu = GameSettingsMenu(store)
            config = UiConfig(ROOT / "samples/ui_unit_test_v2/ui_config.json")
            menu.enable_buttons(config)
            self.assertEqual(store.load().fps_limit, 60)
            menu.open("display")
            self.assertFalse([button for button in menu.buttons(config) if button.action.startswith("fps_")])
            menu.perform("combo_fps")
            self.assertEqual(tuple(button.action for button in menu.buttons(config) if button.action.startswith("fps_")),
                             tuple(f"fps_{rate}" for rate in GAME_FPS_LIMITS))
            for rate in GAME_FPS_LIMITS:
                menu.open()
                menu.perform(f"fps_{rate}")
                self.assertFalse(menu.requires_restart)
                self.assertEqual(menu.perform("settings_save"), "settings_saved")
                self.assertEqual(store.load().fps_limit, rate)
            menu.open()
            menu.perform("fps_60")
            menu.cancel()
            self.assertEqual(store.load().fps_limit, 165)
        for invalid in (24, 0, 60.0, "120"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                GameSettings(fps_limit=invalid)

    def test_main_settings_combo_blocks_covered_buttons_and_switch_toggles_vsync(self):
        from game.settings_menu import GameSettingsMenu

        with tempfile.TemporaryDirectory() as folder:
            menu = GameSettingsMenu(GameSettingsStore(Path(folder) / "preferences.json"))
            config = UiConfig(ROOT / "samples/ui_unit_test_v2/ui_config.json")
            menu.enable_buttons(config)
            menu.open("display")
            menu.update(1)

            def click(button_id):
                box = next(button.rect for button in menu.buttons(config) if button.button_id == button_id)
                for kind in ("down", "up"):
                    menu.pointer(kind, box.x + box.width / 2, box.y + box.height / 2, config)

            click("vsync_switch")
            self.assertTrue(menu.draft.vsync)
            click("vsync_switch")
            self.assertFalse(menu.draft.vsync)
            click("combo_resolution")
            click("resolution_1280x720")
            self.assertEqual(menu.draft.screen_resolution, (1280, 720))
            self.assertIsNone(menu.combo)
            click("combo_resolution")
            click("settings_save")
            self.assertIsNone(menu.combo)
            self.assertTrue(menu.opened and not menu.motion.closing)
            click("combo_fps")
            click("combo_fps")
            self.assertIsNone(menu.combo)

            menu.perform("tab_combat")
            click("key_hints_toggle")
            self.assertFalse(menu.draft.show_key_hints)
            for action, single in (("damage_sum", True), ("damage_split", False)):
                click("combo_damage")
                click(action)
                self.assertIs(menu.draft.damage_number_single, single)

            menu.perform("tab_adv")
            unread = menu.draft.adv.options.unread
            click("skip_unread")
            self.assertIs(menu.draft.adv.options.unread, not unread)
            click("combo_text")
            click("text_fast")
            click("combo_auto")
            click("auto_slow")
            self.assertEqual((menu.draft.adv.text_speed, menu.draft.adv.auto_speed), ("fast", "slow"))

    def test_relocated_dialogue_controls_hit_the_new_positions(self):
        from types import SimpleNamespace
        from ferrial_drive.adv_scene import AdvDialogueStyle
        from game.settings_menu import ADV_FONT_BOX, ADV_SIZE_BOX, ADV_SLIDER_BOX
        from ferrial_drive.ui.adv_dialogue_controls import AdvDialogueControls

        applied = []
        controls = AdvDialogueControls(lambda: (("suite", "SUITE"), ("s_core_dream", "S-Core Dream")), applied.append, Mock())
        controls.place(ADV_FONT_BOX, ADV_SIZE_BOX, ADV_SLIDER_BOX)
        pico = Mock(SDL_MOUSEBUTTONDOWN=1, SDL_MOUSEBUTTONUP=2, SDL_BUTTON_LEFT=1, SDL_WINDOWEVENT=3)
        style = AdvDialogueStyle()

        def mouse(kind, x, y):
            return controls.handle_event(SimpleNamespace(type=kind, button=1, x=x, y=y), pico, style)

        self.assertTrue(mouse(1, ADV_FONT_BOX.x + 5, ADV_FONT_BOX.y + 5))
        row = list(controls.visible_font_rows())[1][2]
        self.assertTrue(mouse(1, row.x + 5, row.y + 5))
        self.assertEqual(applied[-1].font, "s_core_dream")
        track = controls.slider_track()
        self.assertTrue(mouse(1, track.x + track.width, track.y + 5))
        self.assertTrue(mouse(2, track.x + track.width, track.y + 5))
        self.assertEqual(applied[-1].transparency_percent, 100)

    def test_ui_theme_selection_saves_and_recolors_menu_and_hud_roles(self):
        from types import SimpleNamespace
        from ferrial_drive.settings import UI_THEMES
        from ferrial_drive.ui.theme import resolve_widget_colors
        from game.settings_menu import GameSettingsMenu
        from game.ui_theme import CONFIG_ROLES, WIDGET_ROLES, apply_hud_theme, load_themes

        themes = load_themes()
        self.assertEqual(tuple(themes), UI_THEMES)
        for theme in themes.values():
            self.assertEqual(theme["colors"].keys(), themes["steel"]["colors"].keys())
            self.assertTrue(set(CONFIG_ROLES.values()) <= theme["colors"].keys())
        for role in ("energy_1", "energy_2", "energy_3", "energy_effect", "energy_core"):
            self.assertEqual(themes["cyan"]["colors"][role], themes["steel"]["colors"][role])

        with tempfile.TemporaryDirectory() as folder:
            store = GameSettingsStore(Path(folder) / "preferences.json")
            self.assertEqual(store.load().ui_theme, "steel")
            menu = GameSettingsMenu(store)
            config = UiConfig(ROOT / "samples/ui_unit_test_v2/ui_config.json")
            menu.enable_buttons(config)
            menu.open()
            menu.update(1)
            menu.perform("combo_ui_theme")
            self.assertEqual([button.action for button in menu.buttons(config)
                              if button.action.startswith("ui_theme_")],
                             [f"ui_theme_{name}" for name in UI_THEMES])
            menu.perform("ui_theme_cyan")
            menu.perform("settings_save")
            self.assertEqual(store.load().ui_theme, "cyan")
        with self.assertRaises(ValueError):
            GameSettings(ui_theme="olive")

        view = SimpleNamespace(base_theme_colors={}, ui_accent="", hud_theme=None)
        hud = SimpleNamespace(config=config, view=view)
        for name in ("gunmetal", "cyan"):
            apply_hud_theme(hud, name)
            palette = themes[name]["colors"]
            self.assertEqual(view.ui_accent, palette["menu_accent"])
            self.assertEqual(config.colors["crosshair"], palette["sight_crosshair"])
            for widget, role in (("global", "menu_accent"), ("radar", "sight_radar"), ("lock", "sight_lock"),
                                 ("weapons", "hud_trim")):
                colors = resolve_widget_colors(view.base_theme_colors, view.hud_theme, widget)
                self.assertEqual(colors["ui_accent"], palette[role], (name, widget))
        self.assertIn("lock", WIDGET_ROLES)

    def test_adv_colors_default_to_the_standalone_look_and_follow_a_theme(self):
        from ferrial_drive.ui.adv_application import AdvApplication, TEXT_COLORS
        from game.ui_theme import adv_colors

        standalone = AdvApplication("ko", mute=True)
        self.assertEqual(standalone.text_colors, TEXT_COLORS)
        self.assertEqual(standalone.colors["background"], "#344A5D")
        themed = AdvApplication("ko", mute=True, colors=adv_colors("gunmetal"))
        self.assertEqual(themed.text_colors["dialogue"], adv_colors("gunmetal")["text"])
        self.assertEqual(themed.text_colors["cue"], TEXT_COLORS["cue"])
        themed.set_colors(None)
        self.assertEqual(themed.text_colors, TEXT_COLORS)

    def test_audio_channels_round_trip_and_master_and_mute_scale_gains(self):
        from ferrial_drive.settings import AUDIO_CHANNELS

        with tempfile.TemporaryDirectory() as folder:
            store = GameSettingsStore(Path(folder) / "preferences.json")
            store.path.write_text('{"version":1,"graphics":{},"audio":{"effects_volume_percent":75}}',
                                  encoding="utf-8")
            old = store.load()
            self.assertEqual([old.channel_gain(c) for c in AUDIO_CHANNELS], [1, 1, .75, 1, 1])
            saved = replace(old, master_volume_percent=50, music_volume_percent=40, voice_volume_percent=0,
                            ambient_volume_percent=80, muted_channels=("ambient",))
            store.save(saved)
            self.assertEqual(store.load(), saved)
        self.assertEqual([saved.channel_gain(c) for c in AUDIO_CHANNELS], [.5, .2, .375, 0, 0])
        self.assertEqual(replace(saved, muted_channels=("master",)).channel_gain("music"), 0)
        for invalid in ({"master_volume_percent": 101}, {"voice_volume_percent": 1.5},
                        {"muted_channels": ("radio",)}, {"muted_channels": ("music", "music")},
                        {"muted_channels": ["music"]}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                GameSettings(**invalid)

    def test_effects_gain_follows_master_and_mute_and_reloads_the_running_mixer(self):
        app = movement_application()
        app.sound_player = Mock()
        full = app.effects_volume(GameSettings())
        self.assertAlmostEqual(app.effects_volume(GameSettings(master_volume_percent=50)), full / 2)
        for channel in ("master", "effects"):
            self.assertEqual(app.effects_volume(GameSettings(muted_channels=(channel,))), 0)
        self.assertEqual(app.effects_volume(GameSettings(muted_channels=("music",))), full)
        with app.prepare_settings(replace(app.game_settings, muted_channels=("music",))) as apply:
            apply()
        app.sound_player.set_volume.assert_not_called()
        with app.prepare_settings(replace(app.game_settings, muted_channels=("effects",))) as apply:
            apply()
        app.sound_player.set_volume.assert_called_once_with(0)

    def test_main_sound_tab_drags_each_channel_and_toggles_mute(self):
        from game.settings_menu import GameSettingsMenu
        from ferrial_drive.settings import AUDIO_CHANNELS

        with tempfile.TemporaryDirectory() as folder:
            store = GameSettingsStore(Path(folder) / "preferences.json")
            menu = GameSettingsMenu(store)
            config = UiConfig(ROOT / "samples/ui_unit_test_v2/ui_config.json")
            menu.enable_buttons(config)
            menu.open("sound")
            menu.update(1)

            def rect(button_id):
                return next(b.rect for b in menu.buttons(config) if b.button_id == button_id)

            for index, channel in enumerate(AUDIO_CHANNELS):
                track = rect(f"{channel}_volume")
                y = track.y + track.height / 2
                menu.pointer("down", track.x + track.width * .5, y, config)
                # 드래그가 다른 줄 위로 벗어나도 처음 잡은 채널만 바뀐다.
                menu.pointer("move", track.x + track.width * (.1 * (index + 1)), y + 88, config)
                menu.pointer("up", track.x + track.width * (.1 * (index + 1)), y + 88, config)
            self.assertEqual([getattr(menu.draft, f"{c}_volume_percent") for c in AUDIO_CHANNELS],
                             [10, 20, 30, 40, 50])

            def click(button_id):
                box = rect(button_id)
                for kind in ("down", "up"):
                    menu.pointer(kind, box.x + box.width / 2, box.y + box.height / 2, config)

            click("mute_voice")
            click("mute_master")
            self.assertEqual(menu.draft.muted_channels, ("master", "voice"))
            click("mute_voice")
            self.assertEqual(menu.draft.muted_channels, ("master",))
            self.assertEqual(menu.draft.voice_volume_percent, 40)
            click("settings_save")
            self.assertEqual(store.load().muted_channels, ("master",))
            self.assertEqual(store.load().ambient_volume_percent, 50)

    def test_dialogue_beep_and_title_music_apply_their_channel_gain(self):
        from struct import unpack
        from ferrial_drive.audio.adv_beep import dialogue_beep_pcm
        from game.title_music import BASE_GAIN, TitleMusic

        def peak(pcm):
            return max(abs(v) for v in unpack(f"<{len(pcm) // 2}h", pcm))

        self.assertEqual(peak(dialogue_beep_pcm(0)), 0)
        self.assertAlmostEqual(peak(dialogue_beep_pcm(.5)) * 2, peak(dialogue_beep_pcm()), delta=2)
        music = TitleMusic()
        music.set_scale(.5)
        music.handle, music.lib = 123, Mock()
        music.set_scale(.5)
        music.lib.fd_volume.assert_not_called()
        music.set_scale(0)
        music.lib.fd_volume.assert_called_once_with(123, 0)
        music.set_scale(1)
        music.lib.fd_volume.assert_called_with(123, BASE_GAIN)

    def test_running_loop_reads_the_current_fps_limit(self):
        from types import SimpleNamespace
        from ferrial_drive.runtime import _run_frames

        rates = iter((*GAME_FPS_LIMITS, 165))
        program = SimpleNamespace(running=True, draw=Mock())
        program.update = lambda elapsed: setattr(program, "frame_rate_limit", next(rates))
        canvas = SimpleNamespace(pico=object(), present=Mock())
        ticks = (0, 0, .001, .020, .021, .040, .041, .060, .061, .080)
        with (patch("ferrial_drive.runtime.poll_events", return_value=()),
              patch("ferrial_drive.runtime.perf_counter", side_effect=ticks),
              patch("ferrial_drive.runtime.sleep") as wait):
            self.assertEqual(_run_frames(program, canvas, 60, 5, None), 5)
        self.assertEqual(wait.call_count, len(GAME_FPS_LIMITS))
        for call, rate in zip(wait.call_args_list, GAME_FPS_LIMITS, strict=True):
            self.assertAlmostEqual(call.args[0], 1 / rate - .001)

    def test_world_smaa_toggle_reuses_the_bicubic_mesh(self):
        app = movement_application()
        app.world_smaa = Mock()
        app.player_mesh = mesh = Mock()
        with patch.object(app, "load_player_mesh") as load_mesh:
            for mode in ("off", "smaa"):
                settings = replace(app.game_settings, upscale_aa=mode)
                with app.prepare_settings(settings) as apply:
                    apply()
                self.assertEqual(app.game_settings.upscale_aa, mode)
                self.assertEqual(app.world_asset_settings(settings).upscale_aa, "off")
        load_mesh.assert_not_called()
        mesh.close.assert_not_called()
        self.assertIs(app.player_mesh, mesh)

    def test_upscale_aa_rollback_keeps_the_mesh_and_success_replaces_it(self):
        app = movement_application()
        app.player_mesh = live = Mock()
        failed, accepted = Mock(), Mock()
        with tempfile.TemporaryDirectory() as folder, patch.object(app, "load_player_mesh", side_effect=(failed, accepted)):
            store = GameSettingsStore(Path(folder) / "preferences.json")
            store.path.write_text('{"version": 1, "graphics": {"texture_quality": "low"}}', encoding="utf-8")
            menu = GraphicsSettingsMenu(store)
            menu.enable_buttons(UiConfig(ROOT / "samples/ui_unit_test_v2/ui_config.json"))
            menu.prepare_apply = app.prepare_settings
            self.assertEqual(menu.saved.upscale_aa, "smaa")
            menu.open()
            menu.perform("upscale_aa_off")
            self.assertFalse(menu.requires_restart)
            with patch.object(store, "save", side_effect=OSError("저장 실패")):
                self.assertIsNone(menu.perform("settings_save"))
            self.assertIs(app.player_mesh, live)
            failed.close.assert_called_once()
            live.close.assert_not_called()
            self.assertEqual(app.game_settings.upscale_aa, "smaa")
            self.assertEqual(menu.perform("settings_save"), "settings_saved")
            self.assertIs(app.player_mesh, accepted)
            live.close.assert_called_once()
            accepted.close.assert_not_called()
            self.assertEqual(store.load().upscale_aa, "off")
            self.assertEqual(app.game_settings.upscale_aa, "off")
        with self.assertRaises(ValueError):
            GameSettings(upscale_aa="taa")

    def test_effects_volume_drag_cancel_and_save_applies_to_running_mixer(self):
        app = movement_application()
        app.sound_player = Mock()
        config = UiConfig(ROOT / "samples/ui_unit_test_v2/ui_config.json")
        with tempfile.TemporaryDirectory() as folder:
            store = GameSettingsStore(Path(folder) / "preferences.json")
            store.path.write_text('{"version": 1, "graphics": {"texture_quality": "low"}}', encoding="utf-8")
            menu = GraphicsSettingsMenu(store)
            menu.enable_buttons(config)
            menu.prepare_apply = app.prepare_settings
            self.assertEqual(menu.saved.effects_volume_percent, 100)
            menu.open()
            menu.update(.16)
            track = next(button.rect for button in menu.buttons(config) if button.action == "effects_volume")
            y = track.y + track.height / 2
            menu.pointer("down", track.x + track.width / 2, y, config)
            menu.pointer("move", track.x - 5, y, config)
            menu.pointer("up", track.x - 5, y, config)
            self.assertEqual(menu.draft.effects_volume_percent, 0)
            menu.perform("settings_cancel")
            self.assertEqual(store.load().effects_volume_percent, 100)
            app.sound_player.set_volume.assert_not_called()

            menu.open()
            menu.update(.16)
            menu.pointer("down", track.x + track.width / 4, y, config)
            menu.pointer("up", track.x + track.width / 4, y, config)
            self.assertFalse(menu.requires_restart)
            with patch.object(store, "save", side_effect=OSError("저장 실패")):
                self.assertIsNone(menu.perform("settings_save"))
            app.sound_player.set_volume.assert_not_called()
            self.assertEqual(menu.perform("settings_save"), "settings_saved")
            self.assertEqual(store.load().effects_volume_percent, 25)
            self.assertEqual(app.game_settings.effects_volume_percent, 25)
            app.sound_player.set_volume.assert_called_once_with(.2)

    def test_effects_volume_interpolates_through_the_configured_quarter_gain(self):
        app = movement_application()
        for position, gain in ((0, 0), (10, .08), (25, .2), (50, 7 / 15), (100, 1.0)):
            with self.subTest(position=position):
                self.assertAlmostEqual(app.effects_volume(GameSettings(effects_volume_percent=position)), gain)
        app.config["audio"] = {"volume": .4}
        self.assertAlmostEqual(app.effects_volume(GameSettings(effects_volume_percent=25)), .2)

    def test_resolution_round_trip_cancel_and_other_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            store = GameSettingsStore(Path(folder)/"preferences.json")
            self.assertIsNone(store.load().screen_resolution)
            menu = GraphicsSettingsMenu(store)
            for resolution in SCREEN_RESOLUTIONS:
                menu.open()
                menu.perform(f"resolution_{resolution[0]}x{resolution[1]}")
                menu.perform("texture_medium")
                menu.draft = replace(menu.draft, show_key_hints=False)
                self.assertEqual(menu.perform("settings_save"), "settings_saved")
                self.assertEqual(store.load(), GameSettings("medium", False, resolution))
            menu.open()
            menu.perform("resolution_1280x720")
            menu.cancel()
            self.assertEqual(store.load().screen_resolution, (1920, 1080))

    def test_invalid_screen_resolutions_are_rejected(self):
        for resolution in ((0, 0), (1280, 800), (1280, True), (1280., 720), [1280, 720], "1280x720", (1280,)):
            with self.subTest(resolution=resolution), self.assertRaises(ValueError):
                GameSettings(screen_resolution=resolution)

    def test_resolution_changes_output_preserves_pointer_mapping_and_rolls_back_failed_save(self):
        from ctypes import byref, c_float, c_int
        from ferrial_drive.rendering import PicoCanvas
        from ferrial_drive.ui.pico_renderer import PicoRenderer

        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, SDL_VIDEODRIVER='dummy'), \
                PicoCanvas(1920, 1080, '해상도 설정') as canvas:
            p = canvas.pico
            store = GameSettingsStore(Path(folder)/"preferences.json")
            menu = GraphicsSettingsMenu(store)
            config = UiConfig(ROOT/"samples/ui_unit_test_v2/ui_config.json")
            menu.enable_buttons(config)
            for width, height in SCREEN_RESOLUTIONS:
                menu.open()
                menu.perform(f"resolution_{width}x{height}")
                self.assertEqual(menu.perform("settings_save"), "settings_saved")
                w, h = c_int(), c_int()
                self.assertEqual(p.SDL_GetRendererOutputSize(p.renderer, byref(w), byref(h)), 0)
                self.assertEqual((w.value, h.value), (width, height))
                p.SDL_RenderGetLogicalSize(p.renderer, byref(w), byref(h))
                self.assertEqual((w.value, h.value), (1920, 1080))
                x, y = c_float(), c_float()
                p.SDL_RenderWindowToLogical(p.renderer, width//2, height//2, byref(x), byref(y))
                self.assertAlmostEqual(x.value, 960, places=3)
                self.assertAlmostEqual(y.value, 540, places=3)
            menu.open()
            menu.perform("resolution_1280x720")
            with patch.object(store, 'save', side_effect=OSError('저장 실패')):
                self.assertIsNone(menu.perform("settings_save"))
            self.assertTrue(menu.opened)
            self.assertEqual((canvas.width, canvas.height), (1920, 1080))
            self.assertEqual(store.load().screen_resolution, (1920, 1080))
            menu.cancel()
            menu.open()
            menu.perform("resolution_1280x720")
            menu.perform("settings_save")
            from ferrial_drive.runtime import poll_events
            for event in poll_events(p):
                pass
            for event_type in (p.SDL_MOUSEMOTION, p.SDL_MOUSEBUTTONDOWN, p.SDL_MOUSEBUTTONUP):
                event = p.SDL_Event()
                event.type = event_type
                source = event.motion if event_type == p.SDL_MOUSEMOTION else event.button
                source.windowID, source.x, source.y = p.SDL_GetWindowID(p.window), 640, 360
                if event_type != p.SDL_MOUSEMOTION:
                    source.button = p.SDL_BUTTON_LEFT
                self.assertEqual(p.SDL_PushEvent(byref(event)), 1)
            pointers = [event for event in poll_events(p) if event.type in
                        (p.SDL_MOUSEMOTION, p.SDL_MOUSEBUTTONDOWN, p.SDL_MOUSEBUTTONUP)]
            self.assertEqual(len(pointers), 3)
            self.assertTrue(all((event.x, event.y) == (960, 540) for event in pointers))
            renderer = PicoRenderer({}, {})
            try:
                renderer.clear('#202020')
                image = Path(folder)/'output.png'
                renderer.save_frame(image, 1920, 1080)
                from PIL import Image
                with Image.open(image) as capture:
                    self.assertEqual(capture.size, (1280, 720))
            finally:
                renderer.close()

    def test_shadow_quality_is_independent_of_color_scale(self):
        for quality,scale in (("high",.5),("medium",.25),("low",.125)):
            self.assertEqual(GameSettings(quality).shadow_scale,scale)

    def test_failed_quality_save_closes_the_candidate_and_preserves_current_mesh(self):
        app = movement_application()
        app.player_mesh = live = Mock()
        candidate = Mock()
        with patch.object(app, "load_player_mesh", return_value=candidate), self.assertRaises(OSError):
            with app.prepare_settings(GameSettings("high")):
                raise OSError("저장 실패")
        self.assertIs(app.player_mesh, live)
        self.assertEqual(app.game_settings.texture_quality, "low")
        candidate.close.assert_called_once()
        live.close.assert_not_called()

    def test_old_settings_default_to_visible_hints_and_toggle_survives_reload(self):
        with tempfile.TemporaryDirectory() as folder:
            store = GameSettingsStore(Path(folder)/"preferences.json")
            store.path.write_text(json.dumps({"version":1, "graphics":{"texture_quality":"medium"},
                                              "interface":{"hud_scale":0.9}}), encoding="utf-8")
            self.assertTrue(store.load().show_key_hints)
            store.save(GameSettings("medium", show_key_hints=False))
            self.assertFalse(GameSettingsStore(store.path).load().show_key_hints)
            data = json.loads(store.path.read_text(encoding="utf-8"))
            self.assertEqual(data["interface"]["hud_scale"], 0.9)

    def test_hint_toggle_cancel_save_and_quality_selection_preserve_each_other(self):
        with tempfile.TemporaryDirectory() as folder:
            store = GameSettingsStore(Path(folder)/"preferences.json")
            menu = GraphicsSettingsMenu(store)
            menu.open()
            menu.perform("key_hints_toggle")
            self.assertFalse(menu.draft.show_key_hints)
            menu.cancel()
            self.assertTrue(menu.saved.show_key_hints)
            self.assertFalse(store.path.exists())
            menu.open()
            menu.perform("key_hints_toggle")
            menu.perform("texture_medium")
            self.assertFalse(menu.draft.show_key_hints)
            menu.perform("settings_save")
            self.assertEqual(store.load(), GameSettings("medium", False))
            menu.open()
            menu.perform("key_hints_toggle")
            menu.perform("settings_save")
            self.assertEqual(store.load(), GameSettings("medium", True))

    def test_ultimate_popup_choice_is_opt_in_and_persists_on_save(self):
        with tempfile.TemporaryDirectory() as folder:
            store = GameSettingsStore(Path(folder) / "preferences.json")
            store.path.write_text('{"version":1,"graphics":{}}', encoding="utf-8")
            menu = GraphicsSettingsMenu(store)
            menu.open()
            menu.perform("damage_number_toggle")
            menu.cancel()
            self.assertFalse(store.load().damage_number_single)
            menu.open()
            menu.perform("damage_number_toggle")
            menu.perform("settings_save")
            self.assertTrue(store.load().damage_number_single)

    def test_key_hint_setting_rejects_non_boolean_values(self):
        for value in (0, 1, "false", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                GameSettings(show_key_hints=value)

    def test_first_run_is_half_resolution_without_creating_file(self):
        with tempfile.TemporaryDirectory() as folder:
            store = GameSettingsStore(Path(folder)/"preferences.json")
            self.assertEqual(store.load().texture_quality, "low")
            self.assertEqual(store.load().texture_scale, 0.5)
            self.assertFalse(store.path.exists())

    def test_each_quality_round_trips_and_preserves_other_preferences(self):
        with tempfile.TemporaryDirectory() as folder:
            store = GameSettingsStore(Path(folder)/"preferences.json")
            store.path.write_text(json.dumps({"version": 1, "graphics": {"vsync": True}, "audio": {"volume": 0.5}}), encoding="utf-8")
            for quality, scale in (("high", 1.0), ("medium", 0.75), ("low", 0.5)):
                store.save(replace(store.load(), texture_quality=quality))
                self.assertEqual(store.load().texture_scale, scale)
                data = json.loads(store.path.read_text(encoding="utf-8"))
                self.assertTrue(data["graphics"]["vsync"])
                self.assertEqual(data["audio"]["volume"], 0.5)
            self.assertEqual(list(Path(folder).glob("*.tmp")), [])

    def test_cancel_does_not_write_draft_but_save_persists_it(self):
        with tempfile.TemporaryDirectory() as folder:
            store = GameSettingsStore(Path(folder)/"preferences.json")
            menu = GraphicsSettingsMenu(store)
            menu.open()
            menu.perform("texture_medium")
            self.assertEqual(menu.draft.texture_quality, "medium")
            menu.cancel()
            self.assertEqual(menu.saved.texture_quality, "low")
            self.assertFalse(store.path.exists())
            menu.open()
            menu.perform("texture_high")
            self.assertEqual(menu.perform("settings_save"), "settings_saved")
            self.assertFalse(menu.opened)
            self.assertEqual(store.load().texture_quality, "high")


class GameSettingsIntegrationTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("FDRIVE_GPU_TESTS") == "1", "실제 게임 OpenGL 검사는 선택 실행한다.")
    def test_pause_menu_save_and_fresh_process_quality_selection(self):
        config = ROOT / "samples/sword_movement/movement_config.json"
        mesh = json.loads(config.read_text(encoding="utf-8"))["upper_lower"]["runtime_mesh"]
        if not (config.parent / mesh).is_file():
            self.skipTest("플레이어 메시 패키지가 필요하다.")
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            code = r'''
import json,sys
from pathlib import Path
from types import SimpleNamespace
from ferrial_drive.combat.movement_application import MovementApplication
from ferrial_drive.runtime import run_application
from ferrial_drive.settings import GameSettingsStore,GameSettings
settings=Path(sys.argv[1]);report=Path(sys.argv[2])
GameSettingsStore(settings).save(GameSettings('high'))
class MenuApplication(MovementApplication):
 def click(self,button):
  x=button.rect.x+button.rect.width/2;y=button.rect.y+button.rect.height/2
  for event_type in (self.pico.SDL_MOUSEBUTTONDOWN,self.pico.SDL_MOUSEBUTTONUP):
   self.handle_event(SimpleNamespace(type=event_type,button=self.pico.SDL_BUTTON_LEFT,x=x,y=y))
 def update(self,dt):
  super().update(dt)
  p=self.pico
  if self.frame==1:
   self.paused=False
   self.handle_event(SimpleNamespace(type=p.SDL_KEYDOWN,key=p.SDLK_ESCAPE))
   assert self.paused
   self.click(next(b for b in self.hud.config.buttons['pause'] if b.action=='settings'))
   assert self.hud.graphics_settings.opened
   self.handle_event(SimpleNamespace(type=p.SDL_KEYDOWN,key=p.SDLK_w))
   assert 'w' not in self.keys
   self.before_position=self.controller.position_m
  elif self.frame==2:
   assert self.controller.position_m==self.before_position
   menu=self.hud.graphics_settings
   menu.update(1)
   self.click(next(b for b in menu.buttons(self.hud.config) if b.action=='texture_medium'))
   self.click(next(b for b in menu.buttons(self.hud.config) if b.action=='settings_save'))
   assert menu.motion.closing and self.paused, menu.error
   menu.update(1)
   assert not menu.opened
   assert self.settings_store.load().texture_quality=='medium'
   assert self.game_settings.texture_quality=='medium'
   self.previous_mesh=self.player_mesh
   menu.open()
   menu.update(1)
   self.click(next(b for b in menu.buttons(self.hud.config) if b.action=='upscale_aa_off'))
   assert menu.draft.upscale_aa=='off'
   self.click(next(b for b in menu.buttons(self.hud.config) if b.action=='settings_save'))
   assert menu.motion.closing and self.player_mesh is self.previous_mesh, menu.error
   menu.update(1)
   assert not menu.opened
   assert self.game_settings.upscale_aa=='off' and self.player_mesh.smaa is None
   assert self.player_mesh.bicubic is not None and self.world_smaa.draws > 0
app=MenuApplication('samples/sword_movement/movement_config.json',settings_file=settings,report=report,mute=True)
run_application(app,width=app.window_size[0],height=app.window_size[1],title='Game Settings Save Contract',
                frame_limit=3,render_driver='native_gl')
'''
            settings = directory/"settings.json"
            first, second = directory/"high.json", directory/"medium.json"
            changed = subprocess.run([sys.executable, "-c", code, str(settings), str(first)], cwd=ROOT,
                                     capture_output=True, text=True, timeout=120)
            self.assertEqual(changed.returncode, 0, changed.stderr)
            fresh = subprocess.run([sys.executable, str(ROOT/"tests/sword_movement_test.py"), "--settings-file", str(settings),
                                    "--frames", "3", "--report", str(second), "--mute"], cwd=ROOT,
                                   capture_output=True, text=True, timeout=120)
            self.assertEqual(fresh.returncode, 0, fresh.stderr)
            high = json.loads(first.read_text(encoding="utf-8"))
            medium = json.loads(second.read_text(encoding="utf-8"))
            self.assertEqual(high["texture_quality"], "medium")
            self.assertEqual(medium["texture_quality"], "medium")
            self.assertEqual(high["player_mesh"]["texture_size"], 256)
            self.assertEqual(medium["player_mesh"]["texture_size"], 256)
            self.assertEqual(high["player_mesh"]["triangles"], medium["player_mesh"]["triangles"])
            self.assertEqual(medium["player_mesh"]["upscale_aa"], "off")

    def test_invalid_settings_are_not_silently_replaced(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"preferences.json"
            path.write_text('{broken', encoding="utf-8")
            with self.assertRaises(ValueError):
                GameSettingsStore(path).load()
            self.assertEqual(path.read_text(encoding="utf-8"), '{broken')
        with self.assertRaises(ValueError):
            GameSettings("unsupported")

    def test_game_menu_buttons_and_hit_regions_use_same_layout(self):
        with tempfile.TemporaryDirectory() as folder:
            config = UiConfig(ROOT/"samples/ui_unit_test_v2/ui_config.json")
            menu = GraphicsSettingsMenu(GameSettingsStore(Path(folder)/"preferences.json"))
            menu.enable_buttons(config)
            for scene in ("menu", "pause"):
                self.assertTrue(next(button for button in config.buttons[scene] if button.action == "settings").enabled)
            menu.open()
            button = next(button for button in menu.buttons(config) if button.action == "texture_medium")
            menu.update(.16)
            x, y = button.rect.x+button.rect.width/2, button.rect.y+button.rect.height/2
            menu.pointer("down", x, y, config)
            menu.pointer("up", x, y, config)
            self.assertEqual(menu.draft.texture_quality, "medium")


if __name__ == "__main__":
    unittest.main()
