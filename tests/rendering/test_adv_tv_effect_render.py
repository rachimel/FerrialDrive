"""ADV 방송 화면과 TV 끄기 전환을 실제 SDL 화면에서 확인한다."""

import ctypes as ct
import tempfile
import unittest
from pathlib import Path

from ferrial_drive.runtime import run_application
from ferrial_drive.ui.adv_application import AdvApplication, OPENING_ART_DIR
from ferrial_drive.ui.adv_tv_effect import OFF_TOTAL_SECONDS


ART_PATH = OPENING_ART_DIR / "scene00_attack_layers_v24.png"


class AdvTvEffectRenderTests(unittest.TestCase):
    @unittest.skipUnless(ART_PATH.is_file(), "로컬 도입부 배경이 없다.")
    def _check_broadcast_and_power_off(self, driver):
        results = {}

        class ProbeAdv(AdvApplication):
            def _column_pixels(self, x, top, count):
                pico = self.renderer.pico
                sample = (ct.c_ubyte * (4 * count))()
                if pico.SDL_RenderReadPixels(pico.renderer, ct.byref(pico.SDL_Rect(x, top, 1, count)),
                                             pico.SDL_PIXELFORMAT_RGBA32, sample, 4):
                    raise RuntimeError("ADV TV 픽셀 읽기 실패")
                return [sum(sample[row * 4:row * 4 + 3]) for row in range(count)]

            def _finish_text_and_advance(self):
                self._advance_input()
                self._advance_input()

            def enter(self):
                super().enter()
                self.opening_elapsed_seconds = 10.0
                self._reset_text(complete=True)
                self._draw_scene()
                results["with_effect"] = self._column_pixels(120, 100, 40)
                effect, self.tv_effect = self.tv_effect, None
                self._draw_scene()
                results["without_effect"] = self._column_pixels(120, 100, 40)
                self.tv_effect = effect

                # 뉴스 중간 진행에는 끄기 전환이 없다.
                self.playback.position = 0
                self._reset_text(complete=True)
                self._advance()
                results["middle"] = self.tv_off_active

                # 마지막 뉴스에서 직접 넘기면 시작하고, 재생 중에는 입력을 받지 않는다.
                self.playback.position = 5
                self._reset_text(complete=True)
                self._advance()
                results["manual"] = self.tv_off_active
                event = type("Event", (), {"type": self.renderer.pico.SDL_KEYDOWN,
                                           "key": self.renderer.pico.SDLK_RETURN})()
                self.handle_event(event)
                results["blocked_position"] = self.playback.position
                self.update(0.30)  # 가로선 단계
                self._draw_scene()
                results["line_center"] = self._column_pixels(960, 540, 1)[0]
                results["line_outside"] = self._column_pixels(960, 200, 1)[0]
                self.update(0.30)  # 암전 단계
                self._draw_scene()
                results["black"] = max(self._column_pixels(960, 100, 40))
                results["text_held"] = self.visible_characters
                self.update(OFF_TOTAL_SECONDS)
                results["finished"] = self.tv_off_active
                self._draw_scene()
                results["street"] = self._column_pixels(960, 100, 1)[0]

                # SKIP과 불러오기 경로에서는 전환하지 않는다.
                self.playback.position = 5
                self._advance(skipping=True)
                results["skip"] = self.tv_off_active
                self.playback.position = 5
                self._reset_text(complete=True)
                self._advance()
                self._use_playback(self.playback)
                results["reload"] = self.tv_off_active

        with tempfile.TemporaryDirectory() as folder:
            run_application(lambda: ProbeAdv("ko", mute=True, save_dir=Path(folder)),
                            title="ADV TV 효과 검사", frame_limit=1, render_driver=driver)

        self.assertNotEqual(results["with_effect"], results["without_effect"])
        self.assertFalse(results["middle"])
        self.assertTrue(results["manual"])
        self.assertEqual(results["blocked_position"], 6)
        self.assertGreater(results["line_center"], results["line_outside"] + 100)
        self.assertEqual(results["black"], 0)
        self.assertEqual(results["text_held"], 0)
        self.assertFalse(results["finished"])
        self.assertGreater(results["street"], 200)
        self.assertFalse(results["skip"])
        self.assertFalse(results["reload"])

    def test_broadcast_and_power_off(self):
        # 본편 ADV는 native_gl, 독립 ADV 실행은 SDL opengl을 쓸 수 있어 두 렌더러를 모두 확인한다.
        for driver in ("native_gl", "opengl"):
            with self.subTest(driver=driver):
                self._check_broadcast_and_power_off(driver)


if __name__ == "__main__":
    unittest.main()
