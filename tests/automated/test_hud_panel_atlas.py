"""패널 공용 페이지의 픽셀·제출 수·한도·실패 상태 복원을 검사한다."""

import os
import ctypes as ct
import unittest
from unittest.mock import patch

from test_hud_preparation import PreparationPixelChecks
from ferrial_drive.ui.components import Rect
from ferrial_drive.ui.hud_renderer import PicoV2Renderer
from ferrial_drive.rendering.hud_panel_atlas import HudPanelAtlas, PanelRegion


class PanelAtlasChecks:
    setUp = PreparationPixelChecks.setUp
    pixels = PreparationPixelChecks.pixels
    video_driver = 'dummy'
    render_driver = 'opengl'

    def test_filtered_masks_preserve_cold_warm_clip_scale_and_noise(self):
        shapes = [((12.25+i*17, 12.5+i*11), (130+i*9, 17+i*8), (115+i*7, 96+i*6), (14+i*17, 92+i*11))
                  for i in range(6)]
        for scale in (1, .8, 1.25):
            images = []
            for enabled in (False, True):
                r = PicoV2Renderer({}, {})
                r.panel_atlas_enabled = enabled
                try:
                    for cold in (True, False):
                        r.clear('#31435C')
                        with r.hud_batch(), r.clip(Rect(14, 17, 410, 280)), r.translated(3, 2), r.scaled(scale, (200, 160)):
                            for index, shape in enumerate(shapes):
                                grain = (.18, 32, 1.25, 173) if index % 2 else None
                                r.filtered_polygons((shape,), '#2165A8', .63, grain=grain)
                                r.filtered_polygons((shape,), '#F955AB', .28)
                        images.append(self.pixels())
                finally:
                    r.close()
            self.assertEqual(images[0], images[2], ('cold', scale))
            self.assertEqual(images[1], images[3], ('warm', scale))

    def test_distinct_masks_share_submission_after_warmup(self):
        if self.render_driver != 'native_gl':
            self.skipTest('SDL은 배율별 픽셀 호환을 위해 개별 텍스처를 유지한다.')
        r = self.r
        r.panel_atlas_enabled = True
        shapes = [((i*22, 3), (i*22+18, 5), (i*22+16, 20+i), (i*22, 19)) for i in range(6)]
        for shape in shapes:
            r.filtered_polygons((shape,), '#FFFFFF')
        with r.hud_batch():
            for shape in shapes:
                r.filtered_polygons((shape,), '#AABBCC', .5)
        self.assertEqual(r.batch_queue.stats['filtered_requests'], 6)
        self.assertEqual(r.batch_queue.stats['geometry_submits'], 1)
        self.assertEqual(len(r.panel_atlas.pages), 1)

    def test_full_page_fallback_and_copy_failure_restore_target(self):
        if self.render_driver != 'native_gl':
            self.skipTest('아틀라스 할당은 native GL에서만 사용한다.')
        r, p = self.r, self.canvas.pico
        r.panel_atlas.close()
        r.panel_atlas = HudPanelAtlas(p, r.flush_batch, size=64)
        r.panel_atlas_enabled = True
        shapes = [((0, 0), (23+i, 0), (23+i, 18), (0, 18)) for i in range(4)]
        for shape in shapes:
            r.filtered_polygons((shape,), '#FFFFFF')
        self.assertGreater(r.panel_atlas.fallbacks, 0)
        self.assertLessEqual(r.panel_atlas.storage_bytes, 2*64*64*4)
        for entry in r.filtered_textures.values():
            for mask in entry if isinstance(entry, tuple) else (entry,):
                r._release_panel_mask(mask)
        r.filtered_textures.clear()
        r.panel_atlas.close()
        r.panel_atlas = HudPanelAtlas(p, r.flush_batch)
        state = r.draw_transform()
        with self.assertRaisesRegex(RuntimeError, '패널 마스크 복사 실패'):
            with patch.object(p, 'SDL_RenderCopy', return_value=-1):
                r.filtered_polygons((((1, 1), (15, 3), (20, 30)),), '#FFFFFF')
        self.assertEqual(r.draw_transform(), state)
        self.assertFalse(p.SDL_GetRenderTarget(p.renderer))
        self.assertEqual(r.batch_queue.depth, 0)


class PanelAtlasSoftwareTests(PanelAtlasChecks, unittest.TestCase):
    pass


@unittest.skipUnless(os.environ.get('FDRIVE_GPU_TESTS') == '1', '실제 GPU 검사는 선택 실행한다.')
class PanelAtlasSdlTests(PanelAtlasChecks, unittest.TestCase):
    video_driver = 'windows'


@unittest.skipUnless(os.environ.get('FDRIVE_GPU_TESTS') == '1', '실제 GPU 검사는 선택 실행한다.')
class PanelAtlasNativeTests(PanelAtlasChecks, unittest.TestCase):
    video_driver = 'windows'
    render_driver = 'native_gl'

    def test_cache_eviction_and_immediate_batch_transitions(self):
        images = []
        for enabled in (False, True):
            r = PicoV2Renderer({}, {})
            r.panel_atlas_enabled = enabled
            try:
                # 크기가 같은 다른 도형으로 LRU 퇴출 뒤 슬롯 재사용을 유발한다.
                for index in range(140):
                    shape = ((0, 0), (24, 0), (24, 20), (index / 10, 19))
                    r.filtered_polygons((shape,), '#FFFFFF')
                self.assertEqual(len(r.filtered_textures), 128)
                if enabled:
                    self.assertGreater(r.panel_atlas.reuses, 0)
                r.clear('#31435C')
                shape = (((10, 10), (150, 12), (132, 110), (12, 103)),)
                for index, scale in enumerate((1, .8, 1, 1.25, 1)):
                    with r.hud_batch(), r.translated(index * 31, index * 13):
                        with r.scaled(scale, (100, 100)):
                            r.filtered_polygons(shape, '#A35BE7', .47, grain=(.18, 32, 1.25, 173))
                        r.filtered_polygons(shape, '#31A567', .33)
                images.append(self.pixels())
            finally:
                r.close()
        self.assertEqual(images[0], images[1])

    def test_source_rgba_and_reused_slot_remain_exact(self):
        r, p = self.r, self.canvas.pico
        atlas = HudPanelAtlas(p, r.flush_batch, size=128)
        self.addCleanup(atlas.close)
        def read(texture, rect):
            target = p.SDL_GetRenderTarget(p.renderer)
            try:
                p.SDL_SetRenderTarget(p.renderer, texture)
                data = (ct.c_ubyte * (rect.w * rect.h * 4))()
                self.assertEqual(p.SDL_RenderReadPixels(p.renderer, ct.byref(rect),
                    p.SDL_PIXELFORMAT_RGBA32, data, rect.w * 4), 0)
                return bytes(data)
            finally:
                p.SDL_SetRenderTarget(p.renderer, target)
        previous = None
        for color in ('#112233', '#E0A731'):
            mask = r._filtered_texture((((1, 1), (19, 2), (21, 14), (3, 15)),), color, 24, 18, 2,
                                       grain=(.18, 16, 1.25, 173))
            try:
                expected = read(mask, p.SDL_Rect(0, 0, 48, 36))
                region = atlas.pack(mask, 48, 36, p.SDL_BLENDMODE_BLEND)
                self.assertEqual(read(region.texture, region.rect), expected)
                if previous is not None:
                    self.assertIs(region, previous)
                    self.assertEqual(atlas.reuses, 1)
                previous = region
                atlas.release(region)
            finally:
                p.SDL_DestroyTexture(mask)
