"""표식 일괄 기록·회전 숫자 형상 재사용·대화 텍스트의 전후 표시를 검사한다."""

import ctypes as ct
from dataclasses import replace
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from ferrial_drive.ui.components import Rect
from ferrial_drive.ui.geometry import CounterProjection, PerspectivePlane


class CounterGeometryTests(unittest.TestCase):
    def test_geometry_cache_keeps_clipping_projection_and_value_invalidation(self):
        plane = PerspectivePlane(30, 50, 240, 90, .25, .15, .06)
        CounterProjection.text_geometry.cache_clear()
        for shadow in (False, True):
            for clip in (None, (0, 0, 50, 40), (-8, 12, 30, 20), (200, 0, 1, 1)):
                project = CounterProjection(plane, -3.5, shadow)
                for x, y in ((0, 0), (-20, 7.3), (25, -30)):
                    width, height = 38.2, 60.4
                    left, top, right, bottom = x, y, x + width, y + height
                    if clip:
                        cx, cy, cw, ch = clip
                        left, top = max(left, cx), max(top, cy)
                        right, bottom = min(right, cx + cw), min(bottom, cy + ch)
                    result = project.text_geometry(x, y, width, height, clip)
                    if right <= left or bottom <= top:
                        self.assertIsNone(result)
                        continue
                    coordinates = ((left, top), (right, top), (right, bottom), (left, bottom))
                    points = tuple(plane.point(-3.5 + px, py) for px, py in coordinates)
                    if shadow:
                        points = tuple((px + 2, py + 3) for px, py in points)
                    uv = tuple(((px - x) / width, (py - y) / height) for px, py in coordinates)
                    self.assertEqual(result, (points, uv))
                    self.assertIs(result, CounterProjection(plane, -3.5, shadow).text_geometry(x, y, width, height, clip))
        before = CounterProjection(plane, 0).text_geometry(0, 0, 30, 50, None)
        self.assertNotEqual(before, CounterProjection(replace(plane, x=31), 0).text_geometry(0, 0, 30, 50, None))
        for x in range(1100):
            CounterProjection(plane, 0).text_geometry(x, 0, 30, 50, None)
        self.assertLessEqual(CounterProjection.text_geometry.cache_info().currsize, 1024)


class PreparationPixelChecks:
    video_driver = 'dummy'
    render_driver = 'opengl'

    def setUp(self):
        import pico2d.pico2d as pico
        from ferrial_drive.rendering.canvas import PicoCanvas
        from ferrial_drive.ui.config import UiConfig
        from ferrial_drive.ui.hud_renderer import PicoV2Renderer
        root = Path(__file__).resolve().parents[2]
        self.config = UiConfig(root / 'samples/ui_unit_test_v2/ui_config.json')
        self.environment = patch.dict(os.environ, SDL_VIDEODRIVER=self.video_driver)
        self.environment.start()
        original = pico.SDL_CreateWindow
        self.hidden = patch.object(pico, 'SDL_CreateWindow', side_effect=lambda title, x, y, w, h, flags:
            original(title, x, y, w, h, (flags & ~pico.SDL_WINDOW_SHOWN) | pico.SDL_WINDOW_HIDDEN))
        self.hidden.start()
        self.addCleanup(self.environment.stop)
        self.addCleanup(self.hidden.stop)
        self.canvas = PicoCanvas(480, 320, 'HUD preparation verification', driver=self.render_driver).open()
        self.addCleanup(self.canvas.close)
        self.r = PicoV2Renderer(self.config.font_paths, self.config.font_sizes)
        self.addCleanup(self.r.close)

    def pixels(self):
        p = self.canvas.pico
        data = (ct.c_ubyte * (480 * 320 * 4))()
        self.assertEqual(p.SDL_RenderReadPixels(p.renderer, None, p.SDL_PIXELFORMAT_RGBA32, data, 480 * 4), 0)
        return bytes(data)

    def test_colored_rects_preserve_rounding_order_and_capacity(self):
        from ferrial_drive.rendering.hud_batch import HudBatchQueue
        r = self.r
        rows = [(i % 47 * 5.25 + .5, i % 31 * 4.5 + .5, 4.5, 6.5,
                 '#EF4855' if i % 51 else '#4499FF') for i in range(1000)]
        rows += [(12, 12, 0, 4, '#EF4855'), (12, 12, -2, 4, '#EF4855')]
        for capacity, batched in ((3, True), (19, True), (2048, True), (2048, False)):
            images = []
            for candidate in (False, True):
                r.batch_queue = HudBatchQueue(r.pico, vertex_capacity=capacity)
                r.batch_queue.enabled = batched
                # native GL의 실제 단색 아틀라스 경로도 검사한다.
                with r.hud_batch():
                    r.text('MAP', 0, 0, 'body', '#FFFFFF')
                r.clear('#152637')
                with r.hud_batch(), r.clip(Rect(12, 14, 300, 200)), r.scaled(.8, (120, 100)):
                    if candidate:
                        r.colored_rects(iter(rows), .55)
                    else:
                        for x, y, w, h, color in rows:
                            r.rect(Rect(x, y, w, h), color, .55)
                images.append(self.pixels())
            self.assertEqual(images[0], images[1], (capacity, batched))

    def test_rich_text_keeps_dynamic_prefix_colors_truncation_and_atlas_reset(self):
        from ferrial_drive.rendering.hud_text_atlas import HudTextAtlas
        r = self.r
        def reference(text, x, y, width, alpha, prefix):
            cursor = x
            for index, (part, bold, advance, dy) in enumerate(r.rich_layout(text, 'body')):
                remaining = width - (cursor - x)
                if remaining <= 0:
                    break
                r.text(part, cursor, y + dy, 'body', '#FFEFAA' if bold else '#91BAD2',
                       alpha * (1 if bold else .6), bold=bold, dynamic=prefix and index == 0,
                       max_width=remaining if advance > remaining else None)
                if advance > remaining:
                    break
                cursor += advance
        images = []
        for candidate in (False, True):
            for name in ('text_atlas', 'dynamic_text_atlas'):
                getattr(r, name).close()
                setattr(r, name, HudTextAtlas(r.pico, r.flush_batch, size=128,
                                             solid_texel=self.render_driver == 'native_gl'))
            r.clear('#152637')
            with r.hud_batch(), r.clip(Rect(4, 5, 450, 310)), r.scaled(.8, (100, 100)):
                for index in range(35):
                    text = f'{index}.0m/s **E/F** 무장 전환'
                    width = (450, 180, 1)[index % 3]
                    x, y, alpha = 10.5, index % 7 * 38 + .5, .7
                    if candidate:
                        r.rich_text(text, x, y, 'body', '#91BAD2', alpha, max_width=width,
                                    bold_color='#FFEFAA', regular_opacity=.6, dynamic_prefix=index % 2 == 0)
                    else:
                        reference(text, x, y, width, alpha, index % 2 == 0)
            images.append(self.pixels())
        self.assertEqual(images[0], images[1])
        self.assertGreater(r.text_atlas.resets + r.dynamic_text_atlas.resets, 0)

    def test_hit_damage_counters_keep_roll_shadow_new_digits_and_clips(self):
        from ferrial_drive.ui.counter import CounterVisual
        from ferrial_drive.ui.hud_view import UiV2View
        r = self.r
        self.config.window['width'] = 480
        view = UiV2View(self.config, r)
        def reference_projection(plane, offset_x, shadow=False):
            def project(x, y):
                px, py = plane.point(offset_x + x, y)
                return (px + 2, py + 3) if shadow else (px, py)
            return project
        for before, after, elapsed in ((9, 10, 0), (99, 100, .07), (999, 1000, .14), (12345, 12345, .3)):
            images = []
            for candidate in (False, True):
                r.clear('#152637')
                projection = CounterProjection if candidate else reference_projection
                with patch('ferrial_drive.ui.hud_view.CounterProjection', projection), r.hud_batch():
                    visual = CounterVisual(before, after, elapsed, .18)
                    with r.clip(Rect(0, 0, 480, 320)), r.scaled(.8, (240, 160)):
                        view.perspective_counter(visual, 'combo_number', 'combo', 40, .73)
                        view.perspective_counter(visual, 'damage_total', 'damage', 180, .73)
                images.append(self.pixels())
            self.assertEqual(images[0], images[1], (before, after, elapsed))


class PreparationSoftwareTests(PreparationPixelChecks, unittest.TestCase):
    pass


@unittest.skipUnless(os.environ.get('FDRIVE_GPU_TESTS') == '1', '실제 GPU 검사는 선택 실행한다.')
class PreparationSdlGlTests(PreparationPixelChecks, unittest.TestCase):
    video_driver = 'windows'


@unittest.skipUnless(os.environ.get('FDRIVE_GPU_TESTS') == '1', '실제 GPU 검사는 선택 실행한다.')
class PreparationNativeGlTests(PreparationPixelChecks, unittest.TestCase):
    video_driver = 'windows'
    render_driver = 'native_gl'
