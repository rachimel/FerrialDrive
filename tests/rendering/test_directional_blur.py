"""실제 OpenGL 방향성 필터의 연속성·방향·알파·상태 복원·자원 수명을 검사한다."""

from ctypes import c_ubyte
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ferrial_drive.rendering import PicoCanvas
from ferrial_drive.ui.components import Rect
from ferrial_drive.ui.hud_renderer import PicoV2Renderer


class DirectionalBlurTests(unittest.TestCase):
    driver = "opengl"

    def setUp(self):
        self.environment = patch.dict(os.environ)
        self.environment.start()
        os.environ.pop('SDL_VIDEODRIVER', None)
        import pico2d.pico2d as p
        self.p = p
        create_window = p.SDL_CreateWindow
        def hidden(title, x, y, width, height, flags):
            return create_window(title, x, y, width, height, (flags & ~p.SDL_WINDOW_SHOWN) | p.SDL_WINDOW_HIDDEN)
        with patch.object(p, 'SDL_CreateWindow', side_effect=hidden):
            self.canvas = PicoCanvas(96, 64, 'Directional blur tests', driver=self.driver).open()
        self.renderer = PicoV2Renderer({}, {})
        self.assertEqual(self.canvas.info.name, 'opengl')
        self.renderer.clear('#000000')

    def tearDown(self):
        self.renderer.close()
        self.canvas.close()
        self.environment.stop()

    def pixels(self):
        data = (c_ubyte * (96 * 64 * 4))()
        self.assertEqual(self.p.SDL_RenderReadPixels(self.p.renderer, None, self.p.SDL_PIXELFORMAT_RGBA32,
                                                   data, 96 * 4), 0)
        return bytes(data)

    def test_both_directions_form_centered_continuous_streak_without_repeated_shapes(self):
        for displacement in (12, -12):
            self.renderer.clear('#000000')
            with self.renderer.directional_blur(Rect(40, 24, 6, 8), (displacement, 0), 1):
                self.renderer.rect(Rect(40, 24, 6, 8), '#FFFFFF')
            data = self.pixels()
            row = [data[(28 * 96 + x) * 4] for x in range(96)]
            support = [x for x, value in enumerate(row) if value > 0]
            self.assertGreater(len(support), 6)
            self.assertEqual(support, list(range(min(support), max(support) + 1)))
            self.assertLess(min(support), 40)
            self.assertGreater(max(support), 45)
            center = sum(x * value for x, value in enumerate(row)) / sum(row)
            self.assertAlmostEqual(center, 42.5, delta=0.05)

    def test_forward_bias_pulls_vertical_streak_up_and_resets_for_other_effects(self):
        for bias, expected_center in ((1, 19.5), (0, 27.5)):
            self.renderer.clear('#000000')
            with self.renderer.directional_blur(Rect(40, 24, 6, 8), (0, -16), 1, 49, forward_bias=bias):
                self.renderer.rect(Rect(40, 24, 6, 8), '#FFFFFF')
            data = self.pixels()
            column = [data[(y * 96 + 43) * 4] for y in range(64)]
            center = sum(y * value for y, value in enumerate(column)) / sum(column)
            self.assertAlmostEqual(center, expected_center, delta=0.15)
            if bias:
                support = [y for y, value in enumerate(column) if value]
                self.assertLess(min(support), 24)
                self.assertLessEqual(max(support), 32)

    def test_changing_blur_width_does_not_move_visible_center(self):
        centers = []
        for displacement in (0, 0.1, 1, 8, 24, 48, 8, 0):
            self.renderer.clear('#000000')
            with self.renderer.directional_blur(Rect(40, 24, 6, 8), (displacement, 0), 0.9, 49):
                self.renderer.rect(Rect(40, 24, 6, 8), '#FFFFFF')
            data = self.pixels()
            row = [data[(28 * 96 + x) * 4] for x in range(96)]
            centers.append(sum(x * value for x, value in enumerate(row)) / sum(row))
        self.assertLess(max(centers) - min(centers), 0.1)

    def test_translucent_layer_is_not_multiplied_by_alpha_twice(self):
        with self.renderer.directional_blur(Rect(24, 20, 40, 20), (8, 0), 1):
            self.renderer.rect(Rect(24, 20, 40, 20), '#FF0000', 0.5)
        data = self.pixels()
        red = data[(28 * 96 + 40) * 4]
        self.assertGreaterEqual(red, 120)
        self.assertLessEqual(red, 130)

    def test_scaled_blur_keeps_vertical_profile_of_direct_drawing(self):
        for scale in (0.9, 0.81):
            profiles = []
            transforms = []
            from contextlib import nullcontext
            for filtered in (False, True):
                self.renderer.clear('#000000')
                with self.renderer.scaled(scale, (96, 64)):
                    before = self.renderer.draw_transform()
                    scope = (self.renderer.directional_blur(Rect(30, 21, 24, 12), (12, 0), 0.9, 49)
                             if filtered else nullcontext())
                    with scope:
                        self.renderer.filled_triangle((30, 21), (54, 21), (54, 33), '#FFFFFF')
                        self.renderer.filled_triangle((30, 21), (54, 33), (30, 33), '#FFFFFF')
                    transforms.append((before, self.renderer.draw_transform()))
                data = self.pixels()
                profiles.append([sum(data[(y * 96 + x) * 4] for x in range(96)) for y in range(64)])
            with self.subTest(scale=scale):
                self.assertEqual(transforms[1][0], transforms[1][1])
                centers = [sum(y * value for y, value in enumerate(row)) / sum(row) for row in profiles]
                self.assertAlmostEqual(*centers, delta=0.1)
                supports = [[y for y, value in enumerate(row) if value > 0] for row in profiles]
                self.assertEqual(supports[0], supports[1])

    def test_a_nested_blur_keeps_what_the_outer_layer_already_drew(self):
        # 필살기 구도의 월드 블러 안에서 돌진 잔상이 블러를 한 번 더 건다.
        with self.renderer.directional_blur(Rect(0, 0, 96, 64), (2, 0), 1, zoom_center=(48, 32)):
            self.renderer.rect(Rect(10, 20, 20, 20), '#FFFFFF')
            with self.renderer.directional_blur(Rect(60, 20, 20, 20), (6, 0), 1):
                self.renderer.rect(Rect(60, 20, 20, 20), '#FFFFFF')
        data = self.pixels()
        for x in (20, 70):
            self.assertGreater(data[(30 * 96 + x) * 4], 200, x)
        self.assertEqual(self.renderer.motion_depth, 0)

    def test_the_world_layer_hides_the_previous_frame_and_fills_its_edges(self):
        self.renderer.clear('#FFFFFF')
        with self.renderer.directional_blur(Rect(0, 0, 96, 64), (0, 0), 1, zoom_amount=.2, zoom_center=(48, 32)):
            self.renderer.rect(Rect(0, 0, 96, 64), '#808080')
            self.renderer.rect(Rect(40, 24, 16, 16), '#000000', 1)
        data = self.pixels()
        # 가장자리도 바깥의 빈 값이 섞이지 않고 그린 색 그대로이며, 이전 화면의 흰색이 비치지 않는다.
        for x, y in ((0, 0), (95, 0), (0, 63), (95, 63), (2, 32)):
            self.assertAlmostEqual(data[(y * 96 + x) * 4], 128, delta=2, msg=(x, y))

    def test_sdl_state_is_restored_on_success_and_failure(self):
        with self.renderer.scaled(0.8, (48, 32)), self.renderer.clip(Rect(2, 3, 90, 55)):
            before = self.renderer.draw_transform()
            with self.renderer.directional_blur(Rect(20, 20, 20, 20), (8, 0), 0.75):
                self.renderer.rect(Rect(20, 20, 20, 20), '#FFFFFF')
            self.assertEqual(self.renderer.draw_transform(), before)
            with self.assertRaises(RuntimeError):
                with self.renderer.directional_blur(Rect(20, 20, 20, 20), (8, 0), 0.75):
                    raise RuntimeError('의도한 그리기 실패')
            self.assertEqual(self.renderer.draw_transform(), before)
            self.assertFalse(self.p.SDL_GetRenderTarget(self.p.renderer))

    def test_render_target_is_reused_and_resources_are_released(self):
        textures = []
        import ctypes
        for x in (20, 25):
            with self.renderer.directional_blur(Rect(x, 20, 20, 20), (8, 0), 0.75):
                self.renderer.rect(Rect(x, 20, 20, 20), '#FFFFFF')
            textures.append(ctypes.cast(self.renderer.motion_texture, ctypes.c_void_p).value)
        self.assertEqual(textures[0], textures[1])
        sampler = self.renderer.motion_sampler
        self.renderer.close()
        self.assertEqual(sampler.program, 0)
        self.assertIsNone(self.renderer.motion_texture)


class NativeDirectionalBlurTests(DirectionalBlurTests):
    driver = "native_gl"

    def test_composite_keeps_the_outer_target_and_its_transform(self):
        p, renderer = self.p, self.renderer
        native = p.fdrive_native_gl
        outer = p.SDL_CreateTexture(p.renderer, p.SDL_PIXELFORMAT_RGBA8888,
                                    p.SDL_TEXTUREACCESS_TARGET, 96, 64)
        self.assertTrue(outer)
        self.assertEqual(p.SDL_SetRenderTarget(p.renderer, outer), 0)
        try:
            bounds = Rect(35, 21, 16, 12)
            with renderer.directional_blur(bounds, (10, 0), 0.8, 49, resolution_scale=0.5):
                pass
            renderer.clear("#000000")
            with renderer.scaled(0.8, (48, 32)), renderer.clip(Rect(25, 14, 42, 25)), renderer.hud_batch():
                before = renderer.draw_transform()
                with (patch.object(native, "BindFramebuffer", wraps=native.BindFramebuffer) as bind,
                      patch.object(renderer, "flush_batch", wraps=renderer.flush_batch) as flush):
                    with renderer.directional_blur(bounds, (10, 0), 0.8, 49, resolution_scale=0.5):
                        renderer.rect(bounds, "#FFFFFF")
                    self.assertEqual(bind.call_count, 2)
                    self.assertEqual(flush.call_count, 1)
                self.assertIs(p.SDL_GetRenderTarget(p.renderer), outer)
                self.assertEqual(renderer.draw_transform(), before)
                self.assertEqual(native.state.scale, before[0])
                with self.assertRaisesRegex(RuntimeError, "그리기 실패"):
                    with renderer.directional_blur(bounds, (10, 0), 0.8, 49, resolution_scale=0.5):
                        raise RuntimeError("그리기 실패")
                self.assertIs(p.SDL_GetRenderTarget(p.renderer), outer)
                self.assertEqual(renderer.draw_transform(), before)
            pixels = self.pixels()
            self.assertGreater(pixels[(27 * 96 + 43) * 4], 100)
            self.assertEqual(pixels[(27 * 96 + 80) * 4], 0)
        finally:
            p.SDL_SetRenderTarget(p.renderer, None)
            p.SDL_DestroyTexture(outer)


if __name__ == '__main__':
    unittest.main()
