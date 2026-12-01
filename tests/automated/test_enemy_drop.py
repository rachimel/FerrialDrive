"""적 낙하 등장의 높이·시차·착지 순서를 확인한다."""

import unittest

from ferrial_drive.combat.enemy_drop import EnemyDrops


class EnemyDropTests(unittest.TestCase):
    def test_enemies_fall_faster_over_time_and_land_in_order(self):
        drops = EnemyDrops(height_pixels=1000, fall_seconds=.5)
        drops.start(["a", "b"], stagger_seconds=.2)
        self.assertEqual(drops.lifts(), {"a": 1000, "b": 1000})
        drops.update(.25)
        self.assertAlmostEqual(drops.lift("a"), 750)  # 절반 시간에 높이의 1/4만 내려온다.
        self.assertAlmostEqual(drops.lift("b"), 1000 * (1 - .1 ** 2))
        self.assertEqual(drops.update(.25), ["a"])
        self.assertEqual(drops.lift("a"), 0)
        self.assertTrue(drops.active)
        self.assertEqual(drops.update(.2), ["b"])
        self.assertFalse(drops.active)

    def test_invalid_input_is_rejected(self):
        with self.assertRaises(ValueError):
            EnemyDrops(height_pixels=0)
        drops = EnemyDrops()
        for call in (lambda: drops.update(-1), lambda: drops.start(["a"], stagger_seconds=-1)):
            with self.assertRaises(ValueError):
                call()


if __name__ == "__main__":
    unittest.main()
