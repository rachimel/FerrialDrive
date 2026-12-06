"""압축형 무장 표시의 행 배치와 탄창 칸을 확인한다."""

import unittest

from ferrial_drive.ui.state import WeaponInfo
from ferrial_drive.ui.weapon_card import MAGAZINE_CELLS, compact_rows, compact_stack_height, magazine_cells


class CompactRowTests(unittest.TestCase):
    def test_rows_keep_order_and_total_height_while_the_active_row_grows(self):
        rect = (1500, 760, 380, 130)
        for weight in (0, 0.5, 1):
            rows = compact_rows(rect, 8, weight)
            melee, ranged = rows["melee"], rows["ranged"]
            self.assertLess(melee[1] + melee[3], ranged[1])
            self.assertAlmostEqual(ranged[1] + ranged[3] - melee[1], compact_stack_height())
        active, idle = compact_rows(rect, 8, 1)["ranged"], compact_rows(rect, 8, 0)["ranged"]
        self.assertGreater(active[3], idle[3])
        self.assertLess(active[0], idle[0])

    def test_magazine_cells_follow_the_remaining_ratio(self):
        self.assertEqual(magazine_cells(0, 45), 0)
        self.assertEqual(magazine_cells(1, 45), 1)
        self.assertEqual(magazine_cells(45, 45), MAGAZINE_CELLS)
        self.assertEqual(magazine_cells(30, 60), MAGAZINE_CELLS // 2)

    def test_capacity_must_be_a_positive_integer(self):
        self.assertEqual(WeaponInfo("총", 3, capacity_rounds=6).capacity_rounds, 6)
        with self.assertRaises(ValueError):
            WeaponInfo("총", 3, capacity_rounds=0)


if __name__ == "__main__":
    unittest.main()
