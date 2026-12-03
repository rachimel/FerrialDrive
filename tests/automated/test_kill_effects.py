import unittest

from ferrial_drive.combat.kill_effects import KillEffects, choose_style


def identity(point):
    return point


class KillEffectsTest(unittest.TestCase):
    def test_style_follows_cause_and_kind(self):
        large = ("humanoid",)
        self.assertEqual(choose_style("sword", "small", large_kinds=large), "cut")
        self.assertEqual(choose_style("sword", "small", finishing=True, large_kinds=large), "delayed")
        self.assertEqual(choose_style("gun", "medium", large_kinds=large), "blast")
        self.assertEqual(choose_style(None, "small", large_kinds=large), "blast")
        self.assertEqual(choose_style("finisher", "small", large_kinds=large), "heavy")
        self.assertEqual(choose_style("sword", "humanoid", large_kinds=large), "heavy")

    def test_delayed_explosion_fires_once_after_delay(self):
        effects = KillEffects({"delay_seconds": .3})
        events = effects.spawn("delayed", (0, 0), (0, 40), (1, 0), None, 30)
        self.assertEqual([name for name, _ in events], ["crack"])
        self.assertEqual(effects.update(.2), [])
        self.assertEqual([name for name, _ in effects.update(.11)], ["explode"])
        self.assertEqual(effects.update(.1), [])

    def test_heavy_bounces_in_order_and_expires(self):
        effects = KillEffects({"bounce_seconds": [.2, .4], "smoke_seconds": 1., "scorch_seconds": .5})
        names = [name for name, _ in effects.spawn("heavy", (0, 0), (0, 40), (0, 1), None, 30)]
        self.assertEqual(names, ["launch"])
        names += [name for name, _ in effects.update(.25)]
        names += [name for name, _ in effects.update(.25)]
        self.assertEqual(names, ["launch", "bounce_0", "bounce_1"])
        effects.update(.6)
        self.assertEqual(effects.items, [])

    def test_overlay_draws_and_follows_body(self):
        effects = KillEffects()
        for style in ("cut", "delayed", "blast", "heavy"):
            effects.spawn(style, (100, 100), (100, 140), (1, 0), (0, 1), 30, key=style)
        effects.update(.5)
        triangles = effects.triangles(identity)
        self.assertTrue(triangles)
        for first, second, third, color, opacity in triangles:
            self.assertTrue(color.startswith("#"))
            self.assertGreaterEqual(opacity, 0)
        effects.follow("heavy", (300, 300), (300, 340))
        heavy = next(effect for effect in effects.items if effect.key == "heavy")
        self.assertEqual(heavy.ground, (300, 340))

    def test_cut_sparks_stay_on_path_between_frames(self):
        """같은 연출의 불꽃은 시간만 바뀌면 같은 궤적에서 이어진다."""
        effects = KillEffects()
        effects.spawn("cut", (0, 0), (0, 40), (1, 0), (1, 0), 30)
        effects.update(.05)
        first = effects.triangles(identity)
        effects.update(0)
        self.assertEqual(first, effects.triangles(identity))

    def test_disabled_spawns_nothing(self):
        effects = KillEffects({"enabled": False})
        self.assertEqual(effects.spawn("blast", (0, 0), (0, 1), (1, 0), None, 10), [])
        self.assertEqual(effects.items, [])

    def test_invalid_settings_rejected(self):
        with self.assertRaises(ValueError):
            KillEffects({"delay_seconds": 0})
        with self.assertRaises(ValueError):
            KillEffects().spawn("melt", (0, 0), (0, 1), (1, 0), None, 10)


if __name__ == "__main__":
    unittest.main()
