"""속도선의 상태별 생성, 시작 몰림, 스타일별(flow·world·radial) 생성 위치와 움직임, 꼭짓점 구성을 검사한다."""

from math import cos, hypot, radians
import unittest

from ferrial_drive.rendering.speed_lines import SEGMENTS, SpeedLines

WINDOW = (1920, 1080)
CENTER = (WINDOW[0] / 2, WINDOW[1] / 2)


def dash(lines, seconds=.1, direction=(1, 0), center=None, **options):
    lines.update(seconds, "dash", direction, WINDOW, center, **options)


class SpeedLineTests(unittest.TestCase):
    def test_spawns_by_state_and_clears_when_idle(self):
        lines = SpeedLines()
        lines.update(.5, "run", (1, 0), WINDOW)
        self.assertEqual(lines.lines, [])
        lines.update(.5, "boost", (1, 0), WINDOW)
        self.assertEqual(lines.lines, [])
        lines.update(.1, "dash", (1, 0), WINDOW)
        self.assertGreater(len(lines.lines), 0)
        lines.update(1.0, "idle", (0, 0), WINDOW)
        self.assertEqual(lines.lines, [])

    def test_spawn_rate_bursts_at_state_start_then_settles(self):
        lines = SpeedLines()
        dash(lines, 0)
        self.assertEqual(lines.burst_scale(), 1.0)
        dash(lines, lines.burst / 2)
        self.assertLess(lines.sustain, lines.burst_scale())
        self.assertLess(lines.burst_scale(), 1.0)
        dash(lines, lines.burst)
        self.assertEqual(lines.burst_scale(), lines.sustain)
        lines.update(.01, "run", (1, 0), WINDOW)
        lines.update(.01, "dash", (1, 0), WINDOW)
        self.assertEqual(lines.burst_scale(), 1.0)  # 상태가 바뀌면 다시 몰린다.
        constant = SpeedLines({"burst_seconds": 0})
        dash(constant, 1)
        self.assertEqual(constant.burst_scale(), 1.0)

    def test_flow_lines_avoid_player_and_flow_opposite_to_motion_with_depth(self):
        lines = SpeedLines(seed=3)
        dash(lines, .3, (0, -1), (1700, 540))
        self.assertGreater(len(lines.lines), 4)
        for line in lines.lines:
            self.assertGreater(hypot((line.x - 1700) / 960, (line.y - 540) / 540), lines.clear_radius - 1e-6)
            self.assertGreater(line.dy, cos(radians(3)))  # 위로 진행하면 아래로 흐른다. 각도 흔들림은 작다.
        self.assertGreater(len({round(line.speed) for line in lines.lines}), 1)  # 깊이마다 속도가 다르다.
        first = lines.lines[0]
        y = first.y
        lines.update(.01, "dash", (0, -1), WINDOW, (1700, 540))
        self.assertGreater(first.y, y)

    def test_length_prefers_short_lines(self):
        lines = SpeedLines({"max_lines": 5000, "spawn_per_second": {"dash": 20000}}, seed=2)
        dash(lines, .2)
        low, high = lines.length_range
        short = sum(line.length < (low + high) / 2 for line in lines.lines)
        self.assertGreater(short, len(lines.lines) * .6)

    def test_world_lines_stay_on_ground_and_follow_camera_scroll(self):
        lines = SpeedLines({"style": "world"}, seed=6)
        dash(lines, .2, center=CENTER)
        self.assertTrue(lines.lines)
        for line in lines.lines:
            self.assertTrue(line.anchored)
            self.assertEqual(line.speed, 0.0)
            self.assertLessEqual(hypot(line.x - CENTER[0], (line.y - CENTER[1]) / lines.squash),
                                 lines.ground_range[1] + 1e-6)
        first = lines.lines[0]
        x, y = first.x, first.y
        dash(lines, .01, center=CENTER, scroll_pixels=(-30.0, 5.0))
        self.assertAlmostEqual(first.x, x - 30.0)
        self.assertAlmostEqual(first.y, y + 5.0)

    def test_flow_lines_ignore_camera_scroll(self):
        lines = SpeedLines(seed=7)
        dash(lines, .1)
        first = lines.lines[0]
        x = first.x
        dash(lines, 0, scroll_pixels=(-500.0, 0.0))
        self.assertEqual(first.x, x)

    def test_radial_lines_start_in_ring_and_move_outward(self):
        lines = SpeedLines({"style": "radial"}, seed=8)
        dash(lines, .2, center=CENTER)
        self.assertTrue(lines.lines)
        for line in lines.lines:
            offset = (line.x - CENTER[0], line.y - CENTER[1])
            self.assertGreater(offset[0] * line.dx + offset[1] * line.dy, 0)
            self.assertAlmostEqual(hypot(line.dx, line.dy), 1.0)
        first = lines.lines[0]
        before = hypot(first.x - CENTER[0], first.y - CENTER[1])
        dash(lines, .01, center=CENTER)
        self.assertGreater(hypot(first.x - CENTER[0], first.y - CENTER[1]), before)

    def test_vertices_form_soft_spindle_with_faded_edges_and_ends(self):
        lines = SpeedLines(seed=5)
        dash(lines, .05)
        dash(lines, .03)
        rows = lines.vertices()
        self.assertTrue(rows)
        self.assertEqual(len(rows) % 12, 0)  # 구간마다 삼각형 4개
        self.assertEqual(len(rows) / 12 % SEGMENTS, 0)
        self.assertTrue(all(row[2] == lines.color for row in rows))
        self.assertTrue(all(0 <= row[3] <= 1 for row in rows))
        self.assertEqual(min(row[3] for row in rows), 0.0)  # 가장자리와 양 끝은 투명하다.
        peak = max(line.peak for line in lines.lines)
        self.assertGreater(max(row[3] for row in rows), 0)
        self.assertLessEqual(max(row[3] for row in rows), peak + 1e-9)
        # 첫 구간(꼬리)의 중심 밝기는 0에서 시작하고 가운데 구간이 더 밝다.
        first, middle = rows[1][3], rows[SEGMENTS // 2 * 12 + 1][3]
        self.assertEqual(first, 0.0)
        self.assertGreater(middle, first)
        lines.reset()
        self.assertEqual(lines.vertices(), [])

    def test_length_grows_with_speed(self):
        slow, fast = SpeedLines(seed=9), SpeedLines(seed=9)
        dash(slow, .1, speed_mps=130)
        dash(fast, .1, speed_mps=455)
        ratio = fast.lines[0].length / slow.lines[0].length
        self.assertAlmostEqual(ratio, 3.5 ** fast.length_exponent, places=6)
        with self.assertRaises(ValueError):
            SpeedLines({"reference_speed_mps": 0})

    def test_rejects_invalid_settings_and_caps_count(self):
        for settings in ({"opacity": {"dash": 1.5}}, {"lifetime_seconds": 0}, {"style": "manga"},
                         {"sustain_ratio": 1.5}, {"length_power": 0}, {"ring_pixels": [400, 100]}):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                SpeedLines(settings)
        capped = SpeedLines({"max_lines": 4})
        dash(capped, 1.0)
        self.assertLessEqual(len(capped.lines), 4)


if __name__ == "__main__":
    unittest.main()
