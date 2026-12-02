"""본편 ADV의 ESC 일시 정지 메뉴가 SDL 화면에 합성되는지 확인한다."""

import ctypes as ct
from types import SimpleNamespace
import unittest

from ferrial_drive.runtime import run_application
from game.application import GameApplication, GameRenderSession


class GameAdvPauseRenderTests(unittest.TestCase):
    def _check_pause_dims_adv_and_resume_releases_playback(self, driver):
        pixels = []
        states = []

        class ProbeGame(GameApplication):
            def enter(self):
                super().enter()
                # 맵 훈련(stage)으로 지정된 씬은 ADV를 열지 않으므로 ADV 전용 씬을 쓴다.
                self._play_adv("scene_01")
                self.adv.menu_progress = 1.0
                self.adv.opening_elapsed_seconds = 100.0
                self._capture()
                self.handle_event(SimpleNamespace(type=self.pico.SDL_KEYDOWN,
                                                  key=self.pico.SDLK_ESCAPE, repeat=False))
                self._update_adv(.2)
                states.append((self.hud.pause.opened, self.hud.pause.blocking))
                self._capture()
                self.handle_event(SimpleNamespace(type=self.pico.SDL_KEYDOWN,
                                                  key=self.pico.SDLK_ESCAPE, repeat=False))
                self._update_adv(.2)
                states.append((self.hud.pause.opened, self.hud.pause.blocking))

            def _capture(self):
                self.draw()
                sample = (ct.c_ubyte * 4)()
                rect = self.pico.SDL_Rect(20, 20, 1, 1)
                result = self.pico.SDL_RenderReadPixels(self.pico.renderer, ct.byref(rect),
                                                         self.pico.SDL_PIXELFORMAT_RGBA32, sample, 4)
                if result:
                    raise RuntimeError("ADV 화면 픽셀 읽기 실패")
                pixels.append(tuple(sample))

        run_application(lambda: ProbeGame(demo=True, mute=True,
                                          render_session=GameRenderSession(driver)),
                        title="ADV 일시 정지 화면 검사", frame_limit=1)
        self.assertEqual(states, [(True, True), (False, False)])
        self.assertNotEqual(pixels[0], pixels[1])
        self.assertLess(sum(pixels[1][:3]), sum(pixels[0][:3]))

    def test_pause_dims_adv_and_resume_releases_playback(self):
        # 본편 ADV는 native_gl, 독립 ADV 실행은 SDL opengl을 쓸 수 있어 두 렌더러를 모두 확인한다.
        for driver in ("native_gl", "opengl"):
            with self.subTest(driver=driver):
                self._check_pause_dims_adv_and_resume_releases_playback(driver)


if __name__ == "__main__":
    unittest.main()
