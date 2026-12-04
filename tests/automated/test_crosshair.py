"""크로스헤어 도형과 무기 상태 연결 검사."""

from math import hypot
import unittest

from ferrial_drive.ui import crosshair as c

COLORS = {"color": "#FFFFFF", "outline_color": "#000000", "low_color": "#FF0000"}


def vertices(**state):
    return c.crosshair_vertices(100, 200, c.CrosshairState(**state), **COLORS)


def reach(rows):
    return max(abs(x - 100) for x, _, _, opacity in rows if opacity > 0)


class CrosshairTests(unittest.TestCase):
    def test_gap_follows_spread_and_distance_within_limits(self):
        gap = lambda spread, distance: c.spread_gap(c.CrosshairState("smg", spread, distance))
        self.assertAlmostEqual(gap(5, 420), 36.745, places=2)
        self.assertEqual(gap(0.6, 420), c.GAP_MIN)
        self.assertEqual(gap(11, 2000), c.GAP_MAX)

    def test_melee_has_no_ammo_gauge(self):
        rows = vertices(kind="melee")
        self.assertEqual(len(rows) % 3, 0)
        self.assertLess(max(hypot(x - 100, y - 200) for x, y, _, _ in rows), c.GAUGE_RADIUS)

    def test_only_smg_has_side_ticks(self):
        state = dict(spread_degrees=5, distance_pixels=420)
        self.assertGreater(reach(vertices(kind="smg", **state)), reach(vertices(kind="shotgun", **state)) + 6)

    def test_ammo_color_turns_low(self):
        used = lambda ratio: {color for _, _, color, _ in vertices(kind="smg", ammo_ratio=ratio)}
        self.assertNotIn("#FF0000", used(0.26))
        self.assertIn("#FF0000", used(0.25))
        self.assertNotIn("#FF0000", used(0))

    def test_no_arc_above_the_dot(self):
        rows = vertices(kind="smg", spread_degrees=5, distance_pixels=420)
        self.assertFalse([y for x, y, _, _ in rows if abs(x - 100) < 5 and y < 190])


if __name__ == "__main__":
    unittest.main()
