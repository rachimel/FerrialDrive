"""맵 훈련에서 교전 시간이 멈춘 대사 중에 일시정지를 풀면 메뉴가 닫히는지 실제 창에서 확인한다."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from ferrial_drive.runtime import run_application
from game.application import GameApplication, GameRenderSession


class GameTrainingPauseTests(unittest.TestCase):
    def test_pause_menu_closes_after_resuming_a_stopped_line(self):
        states = []

        class ProbeGame(GameApplication):
            def enter(self):
                super().enter()
                self.frames = 0
                self._start_training(self.campaign.routes["scene_04"])

            def escape(self):
                self.handle_event(SimpleNamespace(type=self.pico.SDL_KEYDOWN, key=self.pico.SDLK_ESCAPE,
                                                  repeat=False, mod=0))

            def sample(self):
                states.append((self.training.director.stops_time, self.paused, self.hud.pause.opened,
                               self.hud.pause.opacity > 0))

            def update(self, delta_seconds):
                super().update(.1)
                self.frames += 1
                if self.frames == 2:
                    self.escape()
                elif self.frames == 10:
                    self.sample()
                    self.escape()
                elif self.frames == 20:
                    self.sample()
                    self.running = False
                    self.exit_fade_started = True

        with tempfile.TemporaryDirectory() as folder:
            run_application(lambda: ProbeGame(demo=True, mute=True, adv_save_dir=Path(folder),
                                              render_session=GameRenderSession("native_gl")),
                            title="맵 훈련 일시정지 검사", frame_limit=30)
        self.assertEqual(len(states), 2)
        self.assertTrue(states[0][0], "교전 시간이 멈춘 대사에서 검사해야 한다.")
        self.assertEqual(states[0][1:], (True, True, True))
        self.assertEqual(states[1][1:], (False, False, False))


if __name__ == "__main__":
    unittest.main()
