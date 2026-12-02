"""색 변화의 텍스처 재사용과 글자·노이즈·배치 색 순서의 실제 픽셀을 검사한다."""

from ctypes import c_ubyte
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ferrial_drive.diagnostics.gpu_profile import Uhd630Profile
from ferrial_drive.rendering.canvas import PicoCanvas
from ferrial_drive.ui.components import Rect
from ferrial_drive.ui.hud_renderer import PicoV2Renderer


ROOT = Path(__file__).resolve().parents[2]


class TintCacheChecks:
    driver = "dummy"

    def setUp(self):
        self.environment = patch.dict(os.environ, SDL_VIDEODRIVER=self.driver)
        self.environment.start()
        self.canvas = PicoCanvas(480, 320, "HUD 색 마스크 대조").open()
        font = ROOT / "data/fonts/SUITE-otf/SUITE-Bold.otf"
        sizes = {"body": 24, "v2_ammo": 54, "damage_number": 24, "damage_total": 32, "v2_hp": 30}
        self.renderer = PicoV2Renderer(dict.fromkeys(sizes, font), sizes)

    def tearDown(self):
        self.renderer.close()
        self.canvas.close()
        self.environment.stop()

    def draw_scene(self, color):
        r = self.renderer
        r.clear("#213142")
        shape = ((12.25, 12.25), (218.25, 12.25), (200.25, 90.25), (12.25, 90.25))
        r.filtered_polygons((shape,), color, .73, grain=(.15, 32, 1.25, 173))
        r.filtered_polygons((((260.25, 15.25), (420.25, 15.25), (380.25, 90.25)),), color, .51)
        with r.hud_batch():
            r.scanline_layer(shape, color, .4, 4, 1, 1.25)
            r.scanline_layer(((260, 20), (420, 20), (420, 90), (260, 90)), "#55E8B8", .7, 4, 1, 1.25)
            r.text("HIT", 15, 110, "body", color, .6)
            r.warped_text("HIT", 0, 0, "body", "#FF5B90", lambda x, y: (120 + x + y * .15, 110 + y), .7)
            r.warped_text("HIT", 0, 0, "body", color, lambda x, y: (230 + x, 110 + y), .9)
            r.neon_text("60", 15, 170, "v2_ammo", color, .8, glow_color=color,
                        radius_pixels=3, glow_opacity=.12, gradient_bottom_ratio=.6)
            r.text("SLASH", 150, 180, "body", color, letter_spacing_pixels=2, stroke_inset_pixels=.5)
        r.weapon_silhouette("ranged", Rect(280, 175, 150, 100), color, .65, "#F9B74C", 2)

    def pixels(self):
        p = self.canvas.pico
        pixels = (c_ubyte * (480 * 320 * 4))()
        self.assertEqual(p.SDL_RenderReadPixels(p.renderer, None, p.SDL_PIXELFORMAT_RGBA32, pixels, 480 * 4), 0)
        return bytes(pixels)

    def test_plain_warped_and_neon_text_share_one_submission(self):
        r = self.renderer
        images = []
        for enabled in (False, True):
            r.batch_queue.enabled = enabled
            r.clear("#213142")
            with r.hud_batch():
                r.text("HIT", 8, 20, "body", "#FFFFFF")
                r.warped_text("HIT", 0, 0, "body", "#FF5B90", lambda x, y: (80 + x + y * .15, 20 + y))
                r.neon_text("60", 200, 20, "body", "#FFFFFF", glow_color="#FF5B90", radius_pixels=3)
                r.text("HIT", 300, 20, "body", "#FFFFFF", clip_rect=Rect(308, 20, 30, 25))
            images.append(self.pixels())
        stats = r.batch_queue.stats
        self.assertEqual((stats["text_requests"], stats["text_submits"]), (5, 1))
        self.assertEqual(r.text_atlas.uploads, 3)
        errors = [abs(a - b) for a, b in zip(*images)]
        self.assertLess(sum(errors) / len(errors), .5)

    def test_masks_match_baked_colors_with_grain_gradient_and_shared_text(self):
        r = self.renderer
        for color in ("#95AFC7", "#A35499", "#F14B58", "#20BEEF"):
            images = []
            for masked in (False, True):
                r.mask_tint_cache = masked
                self.draw_scene(color)
                images.append(self.pixels())
            delta = [abs(a - b) for a, b in zip(*images)]
            self.assertLess(sum(delta) / len(delta), .5, color)
            self.assertLessEqual(max(delta), 8, color)

    def test_damage_atlas_rollover_preserves_hud_neon(self):
        r = self.renderer

        def draw():
            r.clear("#213142")
            with r.hud_batch():
                r.neon_text("ENERGY", 15, 20, "body", "#FFFFFF", glow_color="#FF5B90")
                r.text("1234", 24, 24, "damage_number", "#95AFC7", scale_x=.85)
                r.neon_text("60", 50, 24, "v2_ammo", "#FFFFFF", glow_color="#FF5B90")
            return self.pixels()

        with patch.object(r, "damage_text_atlas", None):
            reference = draw()
        self.assertEqual(draw(), reference)
        hud_counts = r.text_atlas.uploads, r.text_atlas.resets
        with r.hud_batch():
            for amount in range(10000, 10500):
                r.text(str(amount), 12, 10, "damage_number", "#FFFFFF")
        self.assertGreater(r.damage_text_atlas.resets, 0)
        with patch.object(r, "_neon_glow_surface", side_effect=AssertionError("네온 광 재생성")), \
             patch.object(r, "_neon_core_surface", side_effect=AssertionError("네온 본문 재생성")):
            self.assertEqual(draw(), reference)
        self.assertEqual((r.text_atlas.uploads, r.text_atlas.resets), hud_counts)

    def test_damage_popups_keep_palette_order_and_tv_pixels_when_batched(self):
        from ferrial_drive.ui.config import UiConfig
        from ferrial_drive.ui.damage import DamageVisual
        from ferrial_drive.ui.hud_view import UiV2View

        r = self.renderer
        view = UiV2View(UiConfig(ROOT / "samples/ui_unit_test_v2/ui_config.json"), r)
        view.overdrive_palette = True
        view.overdrive_palette_ratio = .42
        visuals = tuple(DamageVisual(109 + i * 7, 100.5 + i % 15 * 11, 52.4 + i % 8 * 17,
                                    .68, "player" if i % 2 else "enemy", (.37, 1)[i % 2],
                                    (0, .31, 1)[i % 3], (.81, 1.10)[i % 2])
                        for i in range(78))
        original_text = r.text

        def reference_text(*args, **options):
            return original_text(*args, **options, clip_rect=Rect(-4096, -4096, 8192, 8192))

        for scale in (1, .875):
            with self.subTest(scale=scale):
                view.style["hud_scale"] = scale
                r.clear("#213142")
                with r.hud_batch(), patch.object(r, "text", side_effect=reference_text):
                    for v in visuals:
                        with r.scaled(scale, (v.x, v.y)):
                            view.damage_number(v, .85, 14)
                reference = self.pixels()
                r.clear("#213142")
                with r.hud_batch(), patch.object(view, "transform_ui_colors", wraps=view.transform_ui_colors) as palette:
                    view.draw_damage_popups(visuals, .85, 14)
                palette.assert_called_once()
                self.assertEqual(self.pixels(), reference)

    def test_dynamic_page_rollover_preserves_labels_and_pixels(self):
        r = self.renderer
        def draw():
            r.clear("#213142")
            with r.hud_batch():
                r.rich_text("대기 · 3.1m/s · **E/F** 무장", 5, 5, "body", "#FFFFFF", dynamic_prefix=True)
                r.text("99,295", 20, 35, "v2_hp", "#FFFFFF")
                r.neon_text("42", 50, 50, "v2_ammo", "#FFFFFF", glow_color="#FF5B90")
                r.warped_text("4", 0, 0, "damage_total", "#FFFFFF", lambda x, y: (100+x, 50+y))
                r.neon_text("IMPACT", 120, 40, "body", "#FFFFFF", glow_color="#FF5B90")
            return self.pixels()

        with patch.object(r, "dynamic_text_atlas", None):
            reference = draw()
        r.text_atlas.close()
        self.assertEqual(draw(), reference)
        self.assertEqual({k[0] for k in r.text_atlas.entries}, {"E/F", " 무장", "glow", "neon_core"})
        self.assertEqual({k[0] for k in r.dynamic_text_atlas.entries},
                         {"대기 · 3.1m/s · ", "99,295", "glow", "neon_core", "4"})
        uploads = r.text_atlas.uploads
        with r.hud_batch():
            for i in range(500):
                r.text(str(80000+i), 0, 0, "v2_hp", "#FFFFFF")
        self.assertGreater(r.dynamic_text_atlas.resets, 0)
        self.assertEqual(draw(), reference)
        self.assertEqual(r.text_atlas.uploads, uploads)

    def test_trace_names_reset_and_next_frame_restored_neon(self):
        from ferrial_drive.diagnostics.benchmark_report import atlas_reset_details
        from ferrial_drive.diagnostics.interactive_frame_trace import InteractiveFrameTrace
        from ferrial_drive.diagnostics.render_breakdown import RenderBreakdown

        r = self.renderer
        hud = SimpleNamespace(renderer=r, view=object())
        probe = RenderBreakdown(SimpleNamespace(hud=hud), detailed=True)
        trace = InteractiveFrameTrace(probe, self.canvas)
        probe.frame_trace = trace
        rows = []
        try:
            probe._install_text_detail(r, hud.view)
            trace._install_atlas_events(r.text_atlas)
            with r.hud_batch():
                r.neon_text("60", 0, 0, "body", "#FFFFFF", glow_color="#FFFFFF")
            r.text_atlas.y = r.text_atlas.content_height
            for frame in (1, 2):
                trace.begin()
                with probe.scope("hud.draw.weapons"), r.hud_batch():
                    if frame == 1:
                        r.text("reload", 0, 0, "body", "#FFFFFF")
                    else:
                        r.neon_text("60", 0, 0, "body", "#FFFFFF", glow_color="#FFFFFF")
                row = dict(frame=frame, work_ms=5)
                trace.finish(row, 16)
                rows.append(row)
            trigger, = rows[0]["hud_atlas_uploads"]
            self.assertTrue(trigger["reset"])
            self.assertEqual((trigger["text"], trigger["hud"]), ("reload", "hud.draw.weapons"))
            self.assertTrue(all(e["restored"] and e["atlas_upload_ns"] > 0 and e["mask_reused"]
                                and e["surface_ns"] == 0 for e in rows[1]["hud_atlas_uploads"]))
            self.assertIn("glow", {e["kind"] for e in rows[1]["hud_atlas_uploads"]})
            self.assertIn("초기화 유발", "\n".join(atlas_reset_details({"frames": rows})))
        finally:
            probe.close()

    def test_trace_records_panel_mask_builds_with_reason_and_caller(self):
        from ferrial_drive.diagnostics.benchmark_report import panel_mask_details
        from ferrial_drive.diagnostics.interactive_frame_trace import InteractiveFrameTrace
        from ferrial_drive.diagnostics.render_breakdown import RenderBreakdown

        r = self.renderer
        hud = SimpleNamespace(renderer=r, view=object())
        probe = RenderBreakdown(SimpleNamespace(hud=hud), detailed=True)
        trace = InteractiveFrameTrace(probe, self.canvas)
        probe.frame_trace = trace
        first = (((10.25, 10.25), (60.25, 10.25), (40.25, 50.25)),)
        second = (((110.25, 10.25), (190.25, 10.25), (150.25, 70.25)),)
        rows = []
        try:
            trace._install_panel_mask_events(r)
            # 준비 프레임의 생성은 기록하지 않지만 이력에 남아 다음 생성을 재생성으로 분류한다.
            r.filtered_polygons(first, "#FFFFFF", .5)
            with patch("ferrial_drive.ui.hud_renderer.FILTERED_MASK_LIMIT", 1):
                for frame, polygons in ((1, second), (2, first), (3, first)):
                    trace.begin()
                    with probe.scope("hud.draw.weapons"):
                        r.filtered_polygons(polygons, "#FFFFFF", .5)
                    row = dict(frame=frame, work_ms=5)
                    trace.finish(row, 16)
                    rows.append(row)
            built, = rows[0]["hud_panel_masks"]
            self.assertEqual((built["hud"], built["reason"], built["evicted"], built["passes"]),
                             ("hud.draw.weapons", "new", 1, 1))
            # 도형 폭 80px에 필터 여백이 붙는다.
            self.assertGreater(built["width"], 80)
            self.assertEqual(built["samples"], 2)
            self.assertGreater(built["build_ns"], 0)
            restored, = rows[1]["hud_panel_masks"]
            self.assertEqual((restored["reason"], restored["evicted"]), ("restored", 1))
            self.assertNotIn("hud_panel_masks", rows[2])
            text = "\n".join(panel_mask_details({"frames": rows}))
            self.assertIn("| hud.draw.weapons | 2 | 1 | 2 | 2 | 2 |", text)
        finally:
            probe.close()

    def test_palette_changes_reuse_masks_without_texture_creation(self):
        r, p = self.renderer, self.canvas.pico
        self.draw_scene("#95AFC7")
        self.pixels()
        with patch.object(p, "SDL_CreateTexture", side_effect=AssertionError("색 변화로 텍스처 생성")), \
             patch.object(p, "SDL_CreateTextureFromSurface", side_effect=AssertionError("색 변화로 surface 업로드")):
            for color in ("#AB6C8F", "#DC4A52", "#183A4C", "#F1F2F3"):
                self.draw_scene(color)
                self.pixels()


class TintCacheSoftwareTests(TintCacheChecks, unittest.TestCase):
    pass


@unittest.skipUnless(os.environ.get("FDRIVE_GPU_TESTS") == "1", "실제 GPU 선택 실행")
class TintCacheGpuTests(TintCacheChecks, unittest.TestCase):
    driver = "windows"

    def test_feature_guard_accepts_tint_masks(self):
        with Uhd630Profile(self.canvas.pico) as guard:
            self.draw_scene("#C06783")
            self.pixels()
            self.assertFalse(guard.violations)


if __name__ == "__main__":
    unittest.main()
