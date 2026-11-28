"""Overdrive 전환 연속성·실제 시간·정지·실험 비활성 경계를 검사한다."""

import unittest
from unittest.mock import Mock

from ferrial_drive.rendering.overdrive_feedback import OverdriveFeedback
from ferrial_drive.ui.preview import HudPreview
from ferrial_drive.ui.hud_view import UiV2View


class OverdriveFeedbackTests(unittest.TestCase):
    def test_reversing_a_transition_keeps_current_value_and_reaches_endpoints(self):
        effect = OverdriveFeedback()
        effect.update(True, 0.1)
        value = effect.ratio
        self.assertTrue(0 < value < 1)
        effect.update(False, 0)
        self.assertEqual(effect.ratio, value)
        effect.update(False, 0.55)
        self.assertEqual(effect.ratio, 0)
        self.assertEqual(effect.offset_pixels, (0, 0))
        effect.update(True, 0.35)
        self.assertEqual(effect.ratio, 1)

    def test_hud_uses_real_seconds_and_freezes_in_pause_and_menu(self):
        hud = HudPreview(initial_scene="combat")
        hud.perform("overdrive")
        hud.update(0.175)
        self.assertAlmostEqual(hud.overdrive_feedback.ratio, 0.5)
        before = hud.overdrive_feedback.ratio, hud.overdrive_feedback.offset_pixels
        hud.pause.request(True)
        hud.update(1)
        self.assertEqual((hud.overdrive_feedback.ratio, hud.overdrive_feedback.offset_pixels), before)
        hud.pause.reset()
        hud.transition.request("menu")
        hud.update(1)
        self.assertEqual(hud.overdrive_feedback.ratio, before[0])

    def test_ready_to_active_rim_does_not_drop_to_zero(self):
        effect = OverdriveFeedback()
        effect.update(False, 0.35, ready=True)
        self.assertEqual(effect.rim_ratio, 0.25)
        effect.update(True, 0)
        self.assertEqual(effect.rim_ratio, 0.25)
        effect.update(True, 0.35)
        self.assertEqual(effect.rim_ratio, 1)
        effect.update(False, 0)
        self.assertEqual(effect.rim_ratio, 1)

    def test_disabled_experiment_restores_instant_palette_and_zero_shake(self):
        effect = OverdriveFeedback(enabled=False)
        effect.update(True, 0)
        self.assertEqual(effect.ratio, 1)
        self.assertEqual(effect.offset_pixels, (0, 0))
        effect.update(False, 0)
        self.assertEqual(effect.ratio, 0)

    def test_intermediate_palette_preserves_energy_roles_and_saved_colors(self):
        hud = HudPreview(initial_scene="combat")
        view = UiV2View(hud.config, Mock())
        colors = dict(hud.config.colors)
        view.overdrive_palette = True
        view.overdrive_palette_ratio = 0
        self.assertEqual(view.transform_ui_colors(colors), colors)
        view.overdrive_palette_ratio = 0.5
        mixed = view.transform_ui_colors(colors)
        view.overdrive_palette_ratio = 1
        red = view.transform_ui_colors(colors)
        self.assertNotEqual(mixed["accent"], colors["accent"])
        self.assertNotEqual(mixed["accent"], red["accent"])
        self.assertEqual(mixed["energy"], colors["energy"])
        self.assertEqual(hud.config.colors, colors)

    def test_invalid_times_and_non_finite_settings_are_rejected(self):
        for value in (-1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                OverdriveFeedback().update(True, value)
        for options in ({"enter_seconds": 0}, {"shake_pixels": -1}, {"afterimage_opacity": 1}):
            with self.assertRaises(ValueError):
                OverdriveFeedback(**options)


if __name__ == "__main__":
    unittest.main()
