"""칼날이 한 프레임에 쓸고 간 면(스미어) 계산을 검사한다."""

from types import SimpleNamespace
import unittest

from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.sword_smear import SmearSettings, frame_sweep, smear_triangles


def section(angle_a, angle_b, length=100):
    from math import cos, radians, sin
    tip = lambda a: Vec2(cos(radians(a)) * length, sin(radians(a)) * length)
    return SimpleNamespace(root_a=Vec2(), tip_a=tip(angle_a), root_b=Vec2(), tip_b=tip(angle_b))


class SwordSmearTests(unittest.TestCase):
    settings = SmearSettings(min_sweep_pixels=28, opacity=.5, core_opacity=.8, previous_opacity=.4)

    def test_fast_sweep_makes_brighter_tip_band(self):
        sweep = frame_sweep([section(0, 15), section(15, 30)])
        self.assertEqual(len(sweep), 3)
        triangles = smear_triangles(sweep, self.settings)
        self.assertEqual(len(triangles), 8)
        alphas = sorted({round(t[4], 3) for t in triangles})
        self.assertEqual(alphas, [.5, .8])

    def test_slow_sweep_draws_nothing(self):
        self.assertEqual(smear_triangles(frame_sweep([section(0, 5)]), self.settings), [])
        self.assertEqual(smear_triangles(frame_sweep([]), self.settings), [])

    def test_previous_frame_scale_and_screen_mapping(self):
        sweep = frame_sweep([section(0, 30)])
        triangles = smear_triangles(sweep, self.settings, scale=.4, to_screen=lambda p: (p.x + 10, p.y))
        self.assertAlmostEqual(max(t[4] for t in triangles), .8 * .4)
        self.assertEqual(triangles[0][0], (10, 0))

    def test_invalid_settings_are_rejected(self):
        with self.assertRaises(ValueError):
            SmearSettings.load({"opacity": 1.5})


if __name__ == "__main__":
    unittest.main()


class SwordSmearLengthTests(unittest.TestCase):
    def test_length_scale_trims_reach_extended_blade(self):
        sweep = frame_sweep([section(0, 30, length=180)], length_scale=1 / 1.8)
        self.assertAlmostEqual(sweep[0][1].length, 100)
        self.assertAlmostEqual(sweep[0][0].length, 0)
