"""검 콤보 타수별 타격 정지·카메라 펀치를 검사한다."""

from pathlib import Path
import unittest

from ferrial_drive.combat.movement_application import MovementApplication
from ferrial_drive.combat.movement_combat import AttackStep

CONFIG = Path(__file__).resolve().parents[2] / "samples/sword_movement/movement_config.json"


class ComboFeedbackTests(unittest.TestCase):
    def setUp(self):
        from tests.automated.test_sword_movement_combat import combat

        self.app = MovementApplication(CONFIG, demo=True, mute=True)
        self.app.combat = combat(acceleration="constant")
        self.settings = self.app.config["combo_feedback"]

    def strike(self, strike_id, index):
        self.app.combat.attack_steps = [AttackStep(strike_id, f"combo_0{index}/e", 0, .1, .5, .1, (0, 0), (0, 0))]
        return self.app.start_combo_feedback(strike_id)

    def test_later_strikes_stop_longer_and_punch_harder(self):
        stops, punches = [], []
        for index in range(1, 5):
            self.app.combat_clock.reset()
            self.app.update_combo_punch(1)
            self.assertEqual(self.strike(index, index), self.settings["shake_scale"][index - 1])
            stops.append(self.app.combat_clock.stop_remaining_seconds)
            punches.append(self.app.combo_punch[0])
        self.assertEqual(stops, sorted(stops))
        self.assertEqual(punches, sorted(punches))
        self.assertAlmostEqual(stops[-1], self.settings["hit_stop_seconds"][3])

    def test_punch_zooms_camera_then_returns(self):
        base = self.app.camera.zoom
        self.strike(9, 4)
        self.app.update_combo_punch(0)
        self.assertAlmostEqual(self.app.camera.zoom, base * (1 + self.settings["punch_zoom"][3]))
        self.app.update_combo_punch(self.settings["punch_seconds"] / 2)
        self.assertTrue(base < self.app.camera.zoom < base * (1 + self.settings["punch_zoom"][3]))
        self.app.update_combo_punch(self.settings["punch_seconds"])
        self.assertEqual(self.app.camera.zoom, base)

    def test_same_window_hits_react_once_and_later_window_reacts_again(self):
        self.strike(3, 3)
        self.app.combat_clock.reset()
        self.strike(3, 3)
        self.assertEqual(self.app.combat_clock.stop_remaining_seconds, 0)
        self.app.update_combo_punch(self.settings["repeat_after_seconds"] + .01)
        self.strike(3, 3)
        self.assertGreater(self.app.combat_clock.stop_remaining_seconds, 0)

    def test_kill_punch_is_bigger_and_longer_than_any_strike(self):
        self.strike(1, 4)
        self.app.update_combo_punch(.02)
        self.app.start_kill_punch()
        amount, elapsed, duration = self.app.combo_punch
        self.assertEqual(elapsed, 0)
        self.assertGreater(amount, max(self.settings["punch_zoom"]))
        self.assertGreater(duration, self.settings["punch_seconds"])

    def test_punch_darkens_edges_and_blurs_then_clears(self):
        self.strike(2, 4)
        self.app.update_combo_punch(0)
        extra = self.settings["punch_zoom"][3]
        self.assertAlmostEqual(self.app.movement_vignette.kick, min(1, extra * self.settings["vignette_per_zoom"]))
        self.assertAlmostEqual(self.app.punch_blur_amount, extra * self.settings["blur_zoom_per_zoom"])
        self.app.update_combo_punch(1)
        self.assertEqual(self.app.movement_vignette.kick, 0)
        self.assertEqual(self.app.punch_blur_amount, 0)

    def test_disabled_zoom_preference_skips_punch(self):
        from dataclasses import replace

        settings = self.app.game_settings
        self.app.game_settings = replace(settings, effects=replace(settings.effects, camera_zoom=False))
        self.strike(4, 4)
        self.app.start_kill_punch()
        self.assertIsNone(self.app.combo_punch)


if __name__ == "__main__":
    unittest.main()
