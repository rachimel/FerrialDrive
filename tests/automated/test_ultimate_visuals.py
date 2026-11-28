"""앱 없이 궁극기 표현 색·선·충격 프레이밍·명중 효과 수명·화면 섬광을 검사한다."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.training_ground import GroundProjection
from ferrial_drive.combat.ultimate_visuals import UltimateVisuals, rgb
from ferrial_drive.ui.energy import energy_color


def visuals(shockwave_emitted=True):
    shockwaves = Mock()
    shockwaves.emit.return_value = shockwave_emitted
    shockwaves.profiles = {"sword_ultimate": {"lifetime_seconds": .9, "radius_pixels": 40}}
    return UltimateVisuals(("#112233", "#445566", "#778899"), GroundProjection(10, .5), Mock(), shockwaves,
                           {"ultimate_impact_shake_pixels": 50})


class UltimateVisualsTests(unittest.TestCase):
    def test_level_picks_effect_color_and_overdrive_reddens_only_sword_accent(self):
        v = visuals()
        v.impact_frame = ((0, 0), 1)
        v.begin(5, sword_cast=False, overdrive_red=(255, 0, 0))
        self.assertEqual((v.effect_color, v.accent_color, v.impact_frame), ("#778899", "#778899", None))
        v.begin(2, sword_cast=True, overdrive_red=(255, 0, 0))
        self.assertEqual(v.effect_color, "#445566")
        self.assertEqual(v.accent_color, energy_color("#445566", (255, 0, 0), 1))
        v.begin(1, sword_cast=True)
        self.assertEqual(v.accent_color, "#112233")
        self.assertEqual(v.impact_shake_pixels, 50)
        self.assertEqual(UltimateVisuals((), GroundProjection(1, 1), None, None, {}).colors, ("#9DDFEA",))

    def test_line_and_rail_beam_follow_projection_and_muzzle_tracks(self):
        v = visuals()
        cast = SimpleNamespace(area=SimpleNamespace(start=Vec2(1, 2), end=Vec2(3, 2)),
                               origin=Vec2(1, 2), direction=Vec2(1, 0))
        self.assertEqual(v.line(cast), (Vec2(10, -44), Vec2(30, -44)))
        self.assertEqual(v.rail_beam(cast, None, .5, 1), v.line(cast))
        tracks = SimpleNamespace(sample=Mock(return_value=Vec2(2, -3)))
        start, end = v.rail_beam(cast, tracks, .6, 2)
        tracks.sample.assert_called_once_with("ultimate_rail/e", .3)
        self.assertEqual((start, end - start), (Vec2(18, -2), Vec2(20, 0)))

    def test_impact_frame_contains_player_and_targets(self):
        center, zoom = UltimateVisuals.frame_impact([(0, 0, 100, 100), (300, 50, 100, 50)], (1920, 1080))
        self.assertEqual(center, (200, 50))
        self.assertEqual(zoom, 1.05)
        _, wide = UltimateVisuals.frame_impact([(0, 0, 10, 10), (4000, 0, 10, 10)], (1920, 1080))
        self.assertAlmostEqual(wide, .84 * 1920 / 4010)

    def test_hit_lifetime_extends_to_shockwave_only_when_emitted(self):
        effects = Mock()
        effects.emit_hit.return_value = .25
        self.assertEqual(visuals(True).emit_hit(effects, Vec2(1, 1), 0, 1), .9)
        self.assertEqual(effects.emit_hit.call_args.args[2], rgb("#112233"))
        self.assertEqual(visuals(False).emit_hit(effects, Vec2(1, 1), 0, 1), .25)

    def test_screen_flash_only_after_sword_hits(self):
        self.assertEqual(UltimateVisuals.screen_flash_opacity(None), 0)
        cast = SimpleNamespace(attack=SimpleNamespace(travel_m=1), hits_emitted=True, elapsed_seconds=1,
                               timing=SimpleNamespace(impact_start_seconds=1))
        self.assertEqual(UltimateVisuals.screen_flash_opacity(cast), 1)
        cast.elapsed_seconds = 1.2
        self.assertEqual(UltimateVisuals.screen_flash_opacity(cast), 0)
        cast.attack.travel_m = 0
        self.assertEqual(UltimateVisuals.screen_flash_opacity(cast), 0)


if __name__ == "__main__":
    unittest.main()
