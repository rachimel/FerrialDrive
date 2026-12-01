"""대시 코스 문의 시간차 주기 여닫기를 확인한다."""

import unittest

from ferrial_drive.level.gate_cycle import GateCycle


class GateCycleTests(unittest.TestCase):
    def make(self):
        return GateCycle(("a", "b"), period_seconds=3.0, open_seconds=1.0, offsets_seconds=(0.0, 0.5))

    def test_first_update_reports_every_gate_then_only_changes(self):
        cycle = self.make()
        self.assertEqual(cycle.update(0), [("a", True), ("b", False)])
        self.assertEqual(cycle.update(.4), [])
        self.assertEqual(cycle.update(.2), [("b", True)])
        self.assertEqual(cycle.update(.5), [("a", False)])
        self.assertEqual(cycle.update(.5), [("b", False)])
        # 다음 주기에 다시 연다.
        self.assertEqual(cycle.update(1.4), [("a", True)])

    def test_invalid_settings_are_rejected(self):
        for options in ({"period_seconds": 1.0, "open_seconds": 1.0, "offsets_seconds": (0, 0)},
                        {"period_seconds": 3.0, "open_seconds": 1.0, "offsets_seconds": (0,)},
                        {"period_seconds": 3.0, "open_seconds": 1.0, "offsets_seconds": (0, -1)}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                GateCycle(("a", "b"), **options)
        with self.assertRaises(ValueError):
            self.make().update(-1)


if __name__ == "__main__":
    unittest.main()
