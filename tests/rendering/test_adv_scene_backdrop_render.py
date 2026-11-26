"""ADV 장면 중간 배경 전환을 실제 SDL 화면에서 확인한다."""

import ctypes as ct
import unittest

from ferrial_drive.runtime import run_application
from ferrial_drive.ui.adv_application import AdvApplication, OPENING_ART_DIR


ART_PATH = OPENING_ART_DIR / "street_unicorn_preview.jpg"


class AdvSceneBackdropRenderTests(unittest.TestCase):
    @unittest.skipUnless(ART_PATH.is_file(), "로컬 거리 배경이 없다.")
    def test_news_to_street_background(self):
        pixels = []

        class ProbeAdv(AdvApplication):
            def enter(self):
                super().enter()
                self.opening_elapsed_seconds = 100.0
                for position in (5, 6):
                    self.playback.position = position
                    self._reset_text(complete=True)
                    self._draw_scene()
                    sample = (ct.c_ubyte * 4)()
                    rect = self.renderer.pico.SDL_Rect(960, 100, 1, 1)
                    result = self.renderer.pico.SDL_RenderReadPixels(
                        self.renderer.pico.renderer, ct.byref(rect),
                        self.renderer.pico.SDL_PIXELFORMAT_RGBA32, sample, 4,
                    )
                    if result:
                        raise RuntimeError("ADV 배경 픽셀 읽기 실패")
                    pixels.append(tuple(sample))

        run_application(lambda: ProbeAdv("ko", mute=True), title="ADV 거리 배경 검사", frame_limit=1)
        self.assertNotEqual(pixels[0], pixels[1])
        self.assertGreater(sum(pixels[1][:3]), sum(pixels[0][:3]))


if __name__ == "__main__":
    unittest.main()
