"""교전 로딩화면의 배치·격자 퇴장·팁 자원과, 선택 실행하는 렌더 스레드 검사."""

from contextlib import nullcontext
import json
import os
from pathlib import Path
from random import Random
import unittest

from ferrial_drive.diagnostics.gpu_profile import PROJECT_GL_FUNCTIONS
from game.boot_loading.assets import Baker
from game.boot_loading.gl_canvas import GL_FUNCTION_NAMES
from game.boot_loading.scene import (CELL, EXIT_DELAY_SECONDS, EXIT_SECONDS, HEIGHT, TIP_LINE_HEIGHT, TIP_WIDTH,
                                     WIDTH, GridExit, State, boot_screen)
from game.boot_loading.screen import SETTINGS


class RecordingCanvas:
    area = (0, 0, WIDTH, HEIGHT)

    def __init__(self):
        self.rects, self.images = [], []

    def rect(self, x, y, width, height, color, alpha):
        self.rects.append((x, y, width, height, alpha))

    def image(self, key, x, y, width, height, color, alpha, uv=(0, 0, 1, 1)):
        self.images.append((key, x, y, width, height, alpha))

    def clip(self, *_):
        return nullcontext()

    def scaled(self, *_):
        return nullcontext()


class BootLoadingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
        cls.baker = Baker(cls.settings, SETTINGS.parent, 1.0)
        cls.sprites = cls.baker.sprites()

    def test_every_tip_fits_above_the_percentage(self):
        for index, row in enumerate(self.settings["tips"]):
            tip = self.baker.tip(index, row)
            self.assertLessEqual(len(tip.lines), 3, row[1])
            self.assertTrue(all(line.advance <= TIP_WIDTH + 1 for line in tip.lines), row[1])
            self.assertLess(332 + (len(tip.lines) - 1) * TIP_LINE_HEIGHT, 420)
            self.assertTrue(row[2].endswith("."), row[1])

    def test_each_loading_picks_distinct_tips(self):
        tips = self.baker.tips(Random(3))
        self.assertEqual(len(tips), self.settings["tips_per_loading"])
        self.assertEqual(len({tip.title.key for tip in tips}), len(tips))

    def test_percentage_follows_progress(self):
        canvas = RecordingCanvas()
        boot_screen(canvas, self.settings["theme"], self.sprites, State(progress=.405))
        digits = [key for key, *_ in canvas.images if key.startswith("digit")]
        self.assertEqual(digits, ["digit0", "digit4", "digit0"])

    def test_grid_covers_the_screen_then_clears(self):
        grid = GridExit((0, 0, WIDTH, HEIGHT), self.settings["theme"]["exit_glow"])
        count = (WIDTH // CELL) * (HEIGHT // CELL)
        cells, glow = grid.vertices(-.2)
        self.assertEqual((len(cells), len(glow)), (count * 6, 0))
        _, middle = grid.vertices(.5)
        self.assertGreater(len(middle), 0)
        cells, glow = grid.vertices(EXIT_SECONDS - EXIT_DELAY_SECONDS)
        self.assertEqual((len(cells), len(glow)), (0, 0))

    def test_render_thread_uses_reviewed_gl_functions(self):
        self.assertEqual(set(GL_FUNCTION_NAMES) - PROJECT_GL_FUNCTIONS, set())


@unittest.skipUnless(os.environ.get("FDRIVE_GPU_TESTS") == "1", "실제 GPU 검사는 선택 실행한다.")
class BootLoadingThreadTest(unittest.TestCase):
    def test_enter_load_exit_on_a_second_context(self):
        from tests.loading_boot_test import fake_loading, fake_screen, FONT
        from game.boot_loading import BootLoading, capture_screen
        from ferrial_drive.rendering.canvas import PicoCanvas
        from ferrial_drive.ui.pico_renderer import PicoRenderer

        with PicoCanvas(WIDTH, HEIGHT, "boot loading test", driver="native_gl") as canvas:
            pico = canvas.pico
            renderer = PicoRenderer({"body": FONT}, {"body": 20})
            try:
                battle = fake_screen(renderer, "battle", "#27332D")
                previous = capture_screen(pico, fake_screen(renderer, "previous", "#1C2A38"))
                loading = BootLoading(pico, previous=previous,
                                      probe=lambda phase, seconds: phase if phase == "exit" else None)
                try:
                    fake_loading(loading, .2, "[0]")
                    loading.finish(battle)
                finally:
                    loading.close()
                    loading.close()
                self.assertIsNone(loading.failure)
                self.assertEqual(loading.gl_errors, 0)
                phases = [phase for _, phase in loading.frame_stamps]
                self.assertEqual(sorted(set(phases), key=phases.index), ["enter", "load", "exit"])
                # 퇴장의 마지막 프레임은 넘겨받은 교전 화면과 같다.
                width, height, last = loading.captures["exit"]
                _, _, expected = capture_screen(pico, battle)
                differing = sum(abs(a - b) > 8 for a, b in zip(last[::97], expected[::97]))
                self.assertLess(differing / len(last[::97]), .01)
                self.assertEqual(pico.fdrive_native_gl.GetError(), 0)
            finally:
                renderer.close()


if __name__ == "__main__":
    unittest.main()
