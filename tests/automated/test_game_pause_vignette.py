"""본편 ADV 일시정지 입력과 이동 비네팅 수명을 검사한다."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from ferrial_drive.rendering.movement_vignette import MovementVignette
from ferrial_drive.ui.components import Button, ButtonInput, Rect
from ferrial_drive.ui.pause import PauseState
from game.application import GameApplication


class GamePauseTests(unittest.TestCase):
    def setUp(self):
        pico = SimpleNamespace(SDL_KEYDOWN=1, SDL_MOUSEMOTION=2, SDL_MOUSEBUTTONDOWN=3,
                               SDL_MOUSEBUTTONUP=4, SDL_BUTTON_LEFT=1, SDLK_ESCAPE=27, SDLK_F10=121)
        buttons = tuple(Button(action, action, action, Rect(100, 330 + index * 84, 360, 64))
                        for index, action in enumerate(("resume", "settings", "show_menu", "quit")))
        hud = SimpleNamespace(pause=PauseState(.16), inputs=ButtonInput(),
                              config=SimpleNamespace(buttons={"pause": buttons},
                                                     data={"title_menu": {"hover_seconds": .18}}),
                              graphics_settings=Mock(opened=False), scanline_motion=Mock(),
                              pause_hover_phases={})
        app = GameApplication.__new__(GameApplication)
        app.hud = hud
        playback = SimpleNamespace(scene=SimpleNamespace(scene_id="scene_00"))
        app.adv = Mock(overlay="", playback=playback, ctrl_keys={pico.SDLK_ESCAPE},
                       leave_requested=False, finished=False)
        # 맵 훈련 씬이 아니면 ADV 진행을 그대로 한다.
        app.campaign = SimpleNamespace(routes={})
        app.pico = pico
        app.new_game_started_at = None
        app.paused = False
        app.running = True
        self.app = app

    def key(self):
        return SimpleNamespace(type=self.app.pico.SDL_KEYDOWN, key=self.app.pico.SDLK_ESCAPE)

    def click(self, y):
        for kind in (self.app.pico.SDL_MOUSEBUTTONDOWN, self.app.pico.SDL_MOUSEBUTTONUP):
            self.app.handle_event(SimpleNamespace(type=kind, button=self.app.pico.SDL_BUTTON_LEFT,
                                                  x=150, y=y))

    def test_adv_escape_opens_pause_and_resume_freezes_then_restores_playback(self):
        self.app.handle_event(self.key())
        self.assertTrue(self.app.hud.pause.opened)
        self.assertTrue(self.app.paused)
        self.assertEqual(self.app.adv.ctrl_keys, set())
        self.app.adv._stop_beep.assert_called_once()
        self.app._update_adv(.2)
        self.app.adv.update.assert_not_called()
        self.click(350)
        self.assertFalse(self.app.hud.pause.opened)
        self.app._update_adv(.2)
        self.app.adv.update.assert_called_once_with(.2)

    def test_adv_pause_buttons_and_backlog_escape(self):
        self.app.adv.overlay = "backlog"
        self.app.handle_event(self.key())
        self.app.adv.handle_event.assert_called_once()
        self.assertFalse(self.app.hud.pause.opened)
        self.app.adv.overlay = ""
        self.app.handle_event(self.key())
        self.app._update_adv(.2)
        self.click(434)
        self.app.hud.graphics_settings.open.assert_called_once_with("adv")
        with patch.object(self.app, "_return_to_title") as return_to_title:
            self.click(518)
            return_to_title.assert_called_once()


class MovementVignetteTests(unittest.TestCase):
    def test_movement_strength_decays_and_reset_clears_it(self):
        vignette = MovementVignette()
        vignette.update(.08, "run")
        self.assertGreater(vignette.opacity, 0)
        self.assertLess(vignette.opacity, .12)
        vignette.update(1, "boost")
        self.assertAlmostEqual(vignette.opacity, .32, places=5)
        vignette.update(.16, "idle")
        self.assertLess(vignette.opacity, .32)
        vignette.reset()
        self.assertEqual(vignette.opacity, 0)

    def test_texture_is_prepared_once_and_released(self):
        vignette = MovementVignette()
        vignette.update(1, "dash")
        pico = Mock()
        pico.SDL_CreateTexture.return_value = object()
        pico.SDL_UpdateTexture.return_value = 0
        pico.SDL_SetTextureBlendMode.return_value = 0
        pico.SDL_SetTextureScaleMode.return_value = 0
        renderer = SimpleNamespace(pico=pico, flush_batch=Mock())
        vignette.draw(renderer)
        vignette.draw(renderer)
        pico.SDL_CreateTexture.assert_called_once()
        self.assertEqual(pico.SDL_RenderCopy.call_count, 2)
        vignette.close()
        pico.SDL_DestroyTexture.assert_called_once()


if __name__ == "__main__":
    unittest.main()
