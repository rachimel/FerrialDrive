"""속도선의 상태별 생성, 중앙 비움, 진행 반대 흐름과 꼭짓점 구성을 검사한다."""

from math import hypot
import unittest

from ferrial_drive.rendering.speed_lines import SpeedLines

WINDOW = (1920, 1080)


class SpeedLineTests(unittest.TestCase):
    def test_spawns_by_state_and_clears_when_idle(self):
        lines = SpeedLines()
        lines.update(.5, "run", (1, 0), WINDOW)
        self.assertEqual(lines.lines, [])
        lines.update(.5, "dash", (1, 0), WINDOW)
        dash_count = len(lines.lines)
        self.assertGreater(dash_count, 0)
        boost = SpeedLines()
        boost.update(.1, "boost", (1, 0), WINDOW)
        self.assertGreater(len(boost.lines), 5)
        boost.update(1.0, "idle", (0, 0), WINDOW)
        self.assertEqual(boost.lines, [])

    def test_lines_avoid_center_and_flow_opposite_to_motion(self):
        lines = SpeedLines(seed=3)
        lines.update(.1, "boost", (0, -1), WINDOW)
        for line in lines.lines:
            nx, ny = (line.x / WINDOW[0] - .5) * 2, (line.y / WINDOW[1] - .5) * 2
            self.assertGreater(hypot(nx, ny), lines.clear_radius * 2)
            self.assertEqual((line.dx, line.dy), (0.0, 1.0))
        offset = SpeedLines(seed=4)
        offset.update(.1, "boost", (1, 0), WINDOW, (1700, 540))
        for line in offset.lines:
            self.assertGreater(hypot((line.x - 1700) / 960, (line.y - 540) / 540), offset.clear_radius * 2)
        first = lines.lines[0]
        y = first.y
        lines.update(.01, "boost", (0, -1), WINDOW)
        self.assertGreater(first.y, y)

    def test_vertices_form_triangles_with_bright_middle_and_faded_tail(self):
        lines = SpeedLines(seed=5)
        lines.update(.05, "boost", (1, 0), WINDOW)
        lines.update(.03, "boost", (1, 0), WINDOW)
        rows = lines.vertices()
        self.assertTrue(rows)
        self.assertEqual(len(rows) % 6, 0)
        self.assertTrue(all(row[2] == lines.color for row in rows))
        self.assertTrue(all(row[3] <= 1 for row in rows))
        self.assertEqual(rows[4][3], 0.0)
        lines.reset()
        self.assertEqual(lines.vertices(), [])

    def test_length_grows_with_speed(self):
        slow, fast = SpeedLines(seed=9), SpeedLines(seed=9)
        slow.update(.1, "boost", (1, 0), WINDOW, speed_mps=100)
        fast.update(.1, "boost", (1, 0), WINDOW, speed_mps=350)
        ratio = fast.lines[0].length / slow.lines[0].length
        self.assertAlmostEqual(ratio, 3.5 ** fast.length_exponent, places=6)
        with self.assertRaises(ValueError):
            SpeedLines({"reference_speed_mps": 0})

    def test_rejects_invalid_settings_and_caps_count(self):
        with self.assertRaises(ValueError):
            SpeedLines({"opacity": {"boost": 1.5}})
        with self.assertRaises(ValueError):
            SpeedLines({"lifetime_seconds": 0})
        capped = SpeedLines({"max_lines": 4})
        capped.update(1.0, "boost", (1, 0), WINDOW)
        self.assertLessEqual(len(capped.lines), 4)


if __name__ == "__main__":
    unittest.main()
