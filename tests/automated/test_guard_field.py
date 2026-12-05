"""가드 막의 구멍·표시 시간과 교전 판정 연결 검사."""

import unittest
from pathlib import Path

from ferrial_drive.combat.energy import EnergyAmount
from ferrial_drive.combat.guard_field import MAX_HOLES, GuardField
from ferrial_drive.combat.movement_application import MovementApplication
from ferrial_drive.ui.movement_hud import MovementHud

ROOT = Path(__file__).resolve().parents[2]


class GuardFieldStateTests(unittest.TestCase):
    def advance(self, field, seconds, step=.005):
        for _ in range(round(seconds / step)):
            field.update(step)

    def test_hole_faces_the_attacker_and_grows_with_damage(self):
        field = GuardField()
        weak = field.absorb((-1, 0), 30)
        strong = field.absorb((1, 0), 140)
        self.assertGreater(weak.aim[0], 0)
        self.assertLess(strong.aim[0], 0)
        self.advance(field, .06)
        self.assertGreater(field.hole_angle(strong), field.hole_angle(weak))

    def test_hole_closes_without_rebound_and_field_disappears(self):
        field = GuardField()
        hit = field.absorb((-1, 0), 75)
        angles = []
        for _ in range(100):
            field.update(.004)
            angles.append(field.hole_angle(hit))
        peak = angles.index(max(angles))
        self.assertEqual(angles[:peak], sorted(angles[:peak]))
        self.assertEqual(angles[peak:], sorted(angles[peak:], reverse=True))
        self.advance(field, 1)
        self.assertFalse(field.active)

    def test_barrage_keeps_one_field_and_limits_holes(self):
        field = GuardField()
        for _ in range(MAX_HOLES + 4):
            field.absorb((-1, 0), 75)
            self.advance(field, .08)
            self.assertGreater(field.visibility(), .99)
        self.assertLessEqual(len(field.hits), MAX_HOLES)

    def test_shatter_swallows_the_sphere_then_ends(self):
        field = GuardField()
        hit = field.shatter((-1, 0), 200)
        self.advance(field, .45)
        self.assertGreater(field.hole_angle(hit), 3.1)
        self.advance(field, .6)
        self.assertFalse(field.active)


class GuardFieldApplicationTests(unittest.TestCase):
    def setUp(self):
        self.app = MovementApplication(ROOT / "samples/sword_movement/movement_config.json", demo=True, mute=True)
        self.app.hud = MovementHud(ROOT / "samples/ui_unit_test_v2/ui_config.json",
                                   ROOT / "samples/ui_unit_test_v2/hud_sample.json",
                                   overdrive_settings=self.app.overdrive_settings,
                                   energy_settings=self.app.energy_settings)
        self.app.bind_hud_world()

    def charge(self, amount):
        self.app.hud.set_energy_amount(EnergyAmount(amount, 0, self.app.energy_settings))

    def hit(self, damage):
        self.app.guard_player_damage(damage, (-1, 0))
        return self.app.guard_field.hits

    def test_only_a_working_guard_raises_the_field(self):
        self.charge(500)
        self.app.toggle_guard()
        self.assertEqual(self.hit(75), [])
        self.app.toggle_guard()
        self.charge(0)
        self.assertEqual(self.hit(75), [])
        self.charge(500)
        self.assertFalse(self.hit(75)[0].broken)

    def test_break_shatters_once_and_stays_down_until_restore(self):
        self.charge(500)
        self.assertTrue(self.hit(151)[-1].broken)
        count = self.app.guard_field.sequence
        self.hit(75)
        self.hit(151)
        self.assertEqual(self.app.guard_field.sequence, count)

    def record_sounds(self):
        played = []
        self.app.sound_player = type("Player", (), {"play": lambda _, name: played.append(name)})()
        return played

    def test_sounds_follow_damage_break_and_restore(self):
        played = self.record_sounds()
        self.charge(600)
        self.hit(30)
        self.hit(90)
        self.hit(151)
        self.hit(75)
        restore = self.app.guard_settings.restore_seconds
        self.app.advance_guard(restore / 2)
        self.app.advance_guard(restore)
        self.app.advance_guard(restore)
        self.assertEqual(played, ["guard_light", "guard_heavy", "guard_break", "guard_restore"])

    def test_restore_is_silent_while_the_guard_cannot_return(self):
        played = self.record_sounds()
        self.charge(500)
        self.hit(151)
        self.app.toggle_guard()
        self.app.advance_guard(self.app.guard_settings.restore_seconds)
        self.assertEqual(played, ["guard_break"])


if __name__ == "__main__":
    unittest.main()
