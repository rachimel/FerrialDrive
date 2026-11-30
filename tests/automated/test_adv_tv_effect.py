"""ADV 방송 화면 효과의 시간 계산과 씬 데이터 규약을 확인한다."""

import unittest
from pathlib import Path

from ferrial_drive.adv_scene import AdvOpening, AdvScene
from ferrial_drive.ui import adv_tv_effect as tv


ROOT = Path(__file__).resolve().parents[2]


class AdvTvEffectTests(unittest.TestCase):
    def test_flicker_stays_subtle(self):
        values = [tv.flicker_alpha(step / 120) for step in range(1200)]
        self.assertGreaterEqual(min(values), 0)
        self.assertLessEqual(max(values), tv.FLICKER_MAX_ALPHA)

    def test_glitch_is_short_and_periodic(self):
        self.assertEqual(tv.glitch_strength(0.0), 0.0)
        self.assertEqual(tv.glitch_strength(tv.GLITCH_FIRST_SECONDS + 0.01), 1.0)
        self.assertEqual(tv.glitch_strength(tv.GLITCH_FIRST_SECONDS + tv.GLITCH_PERIOD_SECONDS + 0.01), -1.0)
        self.assertEqual(tv.glitch_strength(tv.GLITCH_FIRST_SECONDS + tv.GLITCH_SECONDS + 0.01), 0.0)

    def test_power_off_phase_order(self):
        phases = []
        for step in range(int(tv.OFF_TOTAL_SECONDS * 200) + 4):
            state = tv.power_off_state(step / 200)
            name = state["phase"] if state else None
            if not phases or phases[-1] != name:
                phases.append(name)
            if state:
                self.assertTrue(0.0 <= state["progress"] <= 1.0)
        self.assertEqual(phases, ["collapse", "line", "black", "reveal", None])

    def test_effect_name_is_validated(self):
        self.assertIsNone(AdvOpening(art=None, beats=1).effect)
        with self.assertRaises(ValueError):
            AdvOpening(art=None, beats=1, effect="tv")

    def test_scene_00_uses_tv_news(self):
        scene = AdvScene.load(ROOT / "docs" / "tutorial" / "scene_00.json")
        self.assertEqual(scene.opening.effect, tv.TV_NEWS_EFFECT)


if __name__ == "__main__":
    unittest.main()
