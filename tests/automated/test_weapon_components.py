"""앱 없이 톤파 타격 판정·손 궤적과 미사일 비행 표현 컴포넌트를 검사한다."""

from math import cos, sin
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.missile_flight import MissileFlight
from ferrial_drive.combat.sword_effects import SwordTarget
from ferrial_drive.combat.tonfa_strikes import resolve_tonfa_strikes, tonfa_hand_path
from ferrial_drive.combat.training_ground import GroundProjection


class FakeTonfa:
    attack_hand = "r"
    combo = SimpleNamespace(direction="e")

    def sector_edge(self, origin, direction):
        return (origin + direction, origin + direction * 2)

    def touches(self, origin, direction, point):
        return (point - origin).x * direction.x > 0 and abs((point - origin).x) <= 3


class TonfaStrikeTests(unittest.TestCase):
    def test_strikes_keep_order_project_sector_and_hand_off_shotgun_followups(self):
        projection = GroundProjection(10, .5)
        targets = [SwordTarget("front", Vec2(), 1, position_m=(2, 0)),
                   SwordTarget("behind", Vec2(), 1, position_m=(-2, 0)),
                   SwordTarget("hidden", Vec2(), 1)]
        strikes = (SimpleNamespace(origin_m=None, direction=Vec2(1, 0), shotgun_hand=None),
                   SimpleNamespace(origin_m=Vec2(1, 0), direction=Vec2(-1, 0), shotgun_hand="l"))
        first, second = resolve_tonfa_strikes(FakeTonfa(), strikes, (0, 0), targets, projection.project)
        self.assertEqual((first.center, first.edge), (Vec2(0, 0), (Vec2(10, 0), Vec2(20, 0))))
        self.assertEqual(first.hit_target_ids, ("front",))
        self.assertIsNone(first.followup)
        self.assertEqual(second.center, Vec2(10, 0))
        self.assertEqual(second.hit_target_ids, ("behind",))
        self.assertIs(second.followup, strikes[1])

    def test_hand_path_uses_tracks_when_present_and_default_arc_otherwise(self):
        facing = Vec2(1, 0)
        hand_at = tonfa_hand_path(FakeTonfa(), Vec2(100, 50), .5, facing, None)
        angle = 1.1
        expected = Vec2(100, 50) + (Vec2(0, -110) + (facing * cos(angle) + Vec2(0, 1) * sin(angle)) * 70) * .5
        self.assertAlmostEqual(hand_at(0).x, expected.x)
        self.assertAlmostEqual(hand_at(0).y, expected.y)
        tracks = SimpleNamespace(tracks={"tonfa_fist_r/e": [(0, None), (.4, None)]},
                                 sample=lambda clip, time: Vec2(time * 10, 0))
        self.assertEqual(tonfa_hand_path(FakeTonfa(), Vec2(), 1, facing, tracks)(.5), Vec2(4, 0))


class MissileFlightTests(unittest.TestCase):
    def setUp(self):
        self.swap = SimpleNamespace(settings={"missile_visual_scale": 2}, pending_missile=False,
                                    followup_targets=(), missiles=(), blast_hits=())
        self.flight = MissileFlight(self.swap, GroundProjection(10, .5), Mock())

    def test_busy_follows_rule_state(self):
        self.assertFalse(self.flight.busy())
        self.swap.pending_missile = True
        self.assertTrue(self.flight.busy())

    def test_nozzle_sits_behind_the_projected_head_by_visual_scale(self):
        origin, axis = self.flight.nozzle(Vec2(1, 2), 30, Vec2(0, 1))
        self.assertEqual(axis, Vec2(0, 1))
        self.assertEqual(origin, Vec2(10, 10 - 30) - Vec2(0, 24))

    def test_blast_hits_go_through_the_callback_and_return_shake(self):
        impact = SimpleNamespace(position=Vec2(5, 0), age_seconds=0)
        self.swap.blast_radius_m = 2
        self.swap.steer = Mock(return_value=([impact], []))
        self.swap.launch = Mock(return_value=())
        self.swap.take_blast_hits = Mock(return_value=[(None, Vec2(5, 0), ("a",), 40, 0)])
        hits = []
        shake = self.flight.update(.1, {"a": Vec2(5, 1), "far": Vec2(9, 0)}, Vec2(), Vec2(1, 0),
                                   locked_target_id=None, energy_level=1, overdrive=False,
                                   hit=lambda target_id, damage: hits.append((target_id, damage)))
        self.assertEqual(hits, [("a", 40)])
        self.assertEqual(shake, (10, 0))
        blast_hits = self.swap.take_blast_hits.call_args.args[1]
        self.assertEqual(blast_hits[0].targets, ("a",))
        self.flight.effects.emit_missile_blast.assert_called_once_with(Vec2(50, 0), 20, 0)


class GunLoadoutTests(unittest.TestCase):
    def setUp(self):
        import json
        from pathlib import Path

        root = Path(__file__).resolve().parents[2]
        self.config = json.loads((root / "samples/sword_movement/movement_config.json").read_text(encoding="utf-8"))

    def test_gun_damage_follows_energy_level_and_overdrive(self):
        from ferrial_drive.combat.gun_loadout import GunSettings

        settings = GunSettings.from_config(self.config["weapons"])
        self.assertEqual([settings.damage(level, False) for level in (1, 2, 3)], [15, 20, 25])
        self.assertEqual(settings.damage(1, True), 25)
        with self.assertRaises(ValueError):
            GunSettings.from_config({"damage_by_energy_level": (1, 2)})
        with self.assertRaises(ValueError):
            GunSettings.from_config({"overdrive_explosion": {"radius_m": 0}})

    def test_shotgun_plan_switches_hip_pan_overdrive(self):
        from ferrial_drive.combat.gun_loadout import ShotgunSettings

        shotgun = ShotgunSettings.from_config(self.config["shotgun"])
        hip = shotgun.fire_plan(1, aiming=False, overdrive=False)
        self.assertEqual((hip.mode, hip.pattern.pellet_count, hip.damage, hip.max_shots, hip.rate), ("hip", 8, 11, 1, 1))
        pan = shotgun.fire_plan(2, aiming=True, overdrive=False)
        self.assertEqual((pan.mode, pan.pattern.pellet_count, pan.max_shots, pan.penetration_count), ("pan", 12, None, 0))
        self.assertAlmostEqual(pan.rate, .48 / .18)
        overdrive = shotgun.fire_plan(3, aiming=False, overdrive=True)
        self.assertEqual((overdrive.mode, overdrive.damage, overdrive.penetration_count), ("overdrive", 19, 1))
        self.assertAlmostEqual(overdrive.rate, .48 / .18 * 1.5)
        self.assertGreater(overdrive.pattern.range_m, shotgun.patterns["hip"][2].range_m)


if __name__ == "__main__":
    unittest.main()
