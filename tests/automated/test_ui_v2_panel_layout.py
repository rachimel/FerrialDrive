"""패널 배치 계산이 기존 전체 조사와 같은 범위를 만들고 내용 계산을 생략하는지 확인한다."""

from contextlib import ExitStack, nullcontext
from dataclasses import replace
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from ferrial_drive.rendering.canvas import PicoCanvas
from ferrial_drive.ui.counter import CounterVisual
from ferrial_drive.ui.weapon_swap import WeaponSwapVisual
from ferrial_drive.ui.effects import DialoguePanelVisual, HealthHitVisual, ScanlineVisual
from ferrial_drive.ui.counter_motion import CounterMotionVisual
from ferrial_drive.ui.hud_renderer import PicoV2Renderer
from ferrial_drive.ui.preview import HudPreview
from ferrial_drive.ui.hud_view import UiV2View


ROOT = Path(__file__).resolve().parents[2]


class PanelLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.environment = patch.dict(os.environ, SDL_VIDEODRIVER="dummy")
        cls.environment.start()
        cls.canvas = PicoCanvas(1920, 1080, "패널 배치 범위").open()
        cls.program = HudPreview(ROOT / "samples/ui_unit_test_v2/ui_config.json", initial_scene="combat")
        # 현재 설정은 스캔라인을 끈다. 구간 수집 경로는 켠 값으로 확인한다.
        scanlines = cls.program.config.data["v2"]["style"]["panel_scanlines"]
        scanlines["motion"]["highlight_opacity"] = 0.22
        for name, opacity in (("minimap", 0.07), ("dialogue", 0.08), ("panels", 0.06)):
            scanlines[name]["line_opacity"] = opacity
        cls.renderer = PicoV2Renderer(cls.program.config.font_paths, cls.program.config.font_sizes)
        cls.view = UiV2View(cls.program.config, cls.renderer)

    @classmethod
    def tearDownClass(cls):
        cls.renderer.close()
        cls.canvas.close()
        cls.environment.stop()

    def test_layout_matches_same_frame_ranges_during_digit_dialogue_and_hit_motion(self):
        view, program = self.view, self.program
        for value, dialogue_ratio, hit in ((0, 0, 0), (9, .2, 2.5), (100, .65, -3.2), (10000, 1, 0)):
            with self.subTest(value=value, dialogue_ratio=dialogue_ratio):
                state = replace(program.state, hud=replace(program.state.hud,
                    combo_count=value, total_damage_dealt=value * 35))
                options = dict(counter_visual=CounterVisual(max(0, value - 1), value, .09, .18),
                    combo_visual=CounterVisual(max(0, value - 1), value, .09, .18),
                    counter_motion_visual=CounterMotionVisual(fraction=dialogue_ratio, entering=True,
                                                              offset_x=hit * 12),
                    dialogue_visual=DialoguePanelVisual(width_ratio=dialogue_ratio, height_ratio=dialogue_ratio),
                    player_hit_visual=HealthHitVisual(offset_pixels=(hit, -hit),
                                                      velocity_pixels_per_second=(200, -300)))
                draw = lambda: view.combat(state, **options)
                view.prepare_panel_effects(draw)
                expected = view._panel_y_ranges
                view.prepare_panel_layout(draw)
                self.assertEqual(view._panel_y_ranges, expected)
                self.assertTrue(expected)
        self.assertFalse(view._panel_layout_only)
        self.assertIs(view.renderer, self.renderer)

    def test_layout_skips_non_panel_content_and_restores_after_failure(self):
        view = self.view
        with ExitStack() as stack:
            for name in ("radar", "target", "player_health", "ultimate_icon", "absorption", "damage_number"):
                stack.enter_context(patch.object(view, name, side_effect=AssertionError(name)))
            view.prepare_panel_layout(lambda: view.combat(self.program.state))
        with self.assertRaisesRegex(ValueError, "취소"):
            view.prepare_panel_layout(lambda: (_ for _ in ()).throw(ValueError("취소")))
        self.assertFalse(view._panel_layout_only)
        self.assertIsNone(view._panel_probe)
        self.assertIs(view.renderer, self.renderer)

    def test_combined_background_reuses_the_same_scanline_ranges_and_geometry(self):
        view, renderer = self.view, self.renderer
        state = self.program.state
        for travel in (0, 180, 480):
            visual = ScanlineVisual(highlight_travel_pixels=travel)
            view.prepare_panel_layout(lambda: view.combat(state, scanline_visual=visual))
            with patch.object(renderer, "_submit_panel_scanline", wraps=renderer._submit_panel_scanline) as submit:
                view.combat(state, scanline_visual=visual)
                reference = list(submit.call_args_list)
                self.assertTrue(reference)
                submit.reset_mock()
                view._panel_y_ranges = None
                view.combat(state, scanline_visual=visual)
                self.assertEqual(submit.call_args_list, reference)

    def test_blurred_panel_ranges_are_collected_before_local_submissions(self):
        view, renderer = self.view, self.renderer
        state = self.program.state
        options = dict(scanline_visual=ScanlineVisual(highlight_travel_pixels=180),
                       weapon_swap_visual=WeaponSwapVisual(0, 1, .14, .4),
                       player_hit_visual=HealthHitVisual(offset_pixels=(2, 3),
                                                        velocity_pixels_per_second=(100, 80)))
        with (patch.object(renderer, "_blur_available", True),
              patch.object(renderer, "directional_blur", side_effect=lambda *a, **kw: nullcontext()) as blur,
              patch.object(renderer, "_submit_panel_scanline", wraps=renderer._submit_panel_scanline) as submit):
            view.prepare_panel_layout(lambda: view.combat(state, **options))
            expected_ranges = view._panel_y_ranges
            view.combat(state, **options)
            reference = list(submit.call_args_list)
            self.assertGreater(blur.call_count, 0)
            expected_blurs = blur.call_count
            submit.reset_mock()
            blur.reset_mock()
            view._panel_y_ranges = None
            view.combat(state, **options)
            self.assertEqual(view._panel_y_ranges, expected_ranges)
            self.assertEqual(submit.call_args_list, reference)
            self.assertEqual(blur.call_count, expected_blurs)


if __name__ == "__main__":
    unittest.main()
