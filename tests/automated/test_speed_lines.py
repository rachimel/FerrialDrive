"""속도선의 상태별 생성, 시작 몰림, 스타일별(flow·world·radial) 생성 위치와 움직임, 꼭짓점 구성을 검사한다."""

from math import cos, hypot, radians, sin
import unittest

from ferrial_drive.rendering.speed_lines import SEGMENTS, TAIL_START, SpeedLines

WINDOW = (1920, 1080)
CENTER = (WINDOW[0] / 2, WINDOW[1] / 2)


def boost(lines, seconds=.1, direction=(1, 0), center=None, **options):
    lines.update(seconds, "boost", direction, WINDOW, center, **options)


class SpeedLineTests(unittest.TestCase):
    def test_spawns_by_state_and_clears_when_idle(self):
        lines = SpeedLines()
        lines.update(.5, "run", (1, 0), WINDOW)
        self.assertEqual(lines.lines, [])
        lines.update(.5, "dash", (1, 0), WINDOW)  # 강조선은 부스트에서만 나온다.
        self.assertEqual(lines.lines, [])
        lines.update(.1, "boost", (1, 0), WINDOW)
        self.assertGreater(len(lines.lines), 0)
        lines.update(1.0, "idle", (0, 0), WINDOW)
        self.assertEqual(lines.lines, [])

    def test_spawn_rate_bursts_at_state_start_then_settles(self):
        lines = SpeedLines()
        boost(lines, 0)
        self.assertEqual(lines.burst_scale(), 1.0)
        boost(lines, lines.burst / 2)
        self.assertLess(lines.sustain, lines.burst_scale())
        self.assertLess(lines.burst_scale(), 1.0)
        boost(lines, lines.burst)
        self.assertEqual(lines.burst_scale(), lines.sustain)
        lines.update(.01, "run", (1, 0), WINDOW)
        lines.update(.01, "boost", (1, 0), WINDOW)
        self.assertEqual(lines.burst_scale(), 1.0)  # 상태가 바뀌면 다시 몰린다.
        constant = SpeedLines({"burst_seconds": 0})
        boost(constant, 1)
        self.assertEqual(constant.burst_scale(), 1.0)

    def test_flow_lines_avoid_player_and_flow_opposite_to_motion_with_depth(self):
        lines = SpeedLines(seed=3)
        boost(lines, .3, (0, -1), (1700, 540))
        self.assertGreater(len(lines.lines), 4)
        for line in lines.lines:
            self.assertGreater(hypot((line.x - 1700) / 960, (line.y - 540) / 540), lines.clear_radius - 1e-6)
            self.assertGreater(line.dy, cos(radians(3)))  # 위로 진행하면 아래로 흐른다. 각도 흔들림은 작다.
        self.assertGreater(len({round(line.speed) for line in lines.lines}), 1)  # 깊이마다 속도가 다르다.
        first = lines.lines[0]
        y = first.y
        lines.update(.01, "boost", (0, -1), WINDOW, (1700, 540))
        self.assertGreater(first.y, y)

    def test_length_prefers_short_lines(self):
        lines = SpeedLines({"max_lines": 5000, "spawn_per_second": {"boost": 20000}}, seed=2)
        boost(lines, .2)
        low, high = lines.length_range
        short = sum(line.length < (low + high) / 2 for line in lines.lines)
        self.assertGreater(short, len(lines.lines) * .6)

    def test_world_lines_stay_on_ground_and_follow_camera_scroll(self):
        lines = SpeedLines({"style": "world"}, seed=6)
        boost(lines, .2, center=CENTER)
        self.assertTrue(lines.lines)
        for line in lines.lines:
            self.assertTrue(line.anchored)
            self.assertEqual(line.speed, 0.0)
            self.assertLessEqual(hypot(line.x - CENTER[0], (line.y - CENTER[1]) / lines.squash),
                                 lines.ground_range[1] + 1e-6)
        first = lines.lines[0]
        x, y = first.x, first.y
        boost(lines, .01, center=CENTER, scroll_pixels=(-30.0, 5.0))
        self.assertAlmostEqual(first.x, x - 30.0)
        self.assertAlmostEqual(first.y, y + 5.0)

    def test_flow_lines_ignore_camera_scroll(self):
        lines = SpeedLines(seed=7)
        boost(lines, .1)
        first = lines.lines[0]
        x = first.x
        boost(lines, 0, scroll_pixels=(-500.0, 0.0))
        self.assertEqual(first.x, x)

    def test_radial_lines_start_in_ring_and_move_outward(self):
        lines = SpeedLines({"style": "radial"}, seed=8)
        boost(lines, .2, center=CENTER)
        self.assertTrue(lines.lines)
        for line in lines.lines:
            offset = (line.x - CENTER[0], line.y - CENTER[1])
            self.assertGreater(offset[0] * line.dx + offset[1] * line.dy, 0)
            self.assertAlmostEqual(hypot(line.dx, line.dy), 1.0)
        first = lines.lines[0]
        before = hypot(first.x - CENTER[0], first.y - CENTER[1])
        boost(lines, .01, center=CENTER)
        self.assertGreater(hypot(first.x - CENTER[0], first.y - CENTER[1]), before)

    def test_vertices_form_soft_spindle_with_faded_edges_and_ends(self):
        lines = SpeedLines(seed=5)
        boost(lines, .05)
        boost(lines, .03)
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

    def test_line_fades_by_head_growing_and_tail_catching_up_not_by_alpha_mask(self):
        self.assertEqual(SpeedLines.visible_span(0.0), (0.0, 0.0))
        self.assertEqual(SpeedLines.visible_span(1.0), (1.0, 1.0))
        previous_head = 0.0
        for step in range(101):
            tail, head = SpeedLines.visible_span(step / 100)
            self.assertLessEqual(tail, head + 1e-12)
            self.assertGreaterEqual(head, previous_head - 1e-12)
            previous_head = head
        self.assertGreater(SpeedLines.visible_span(.1)[1], .5)  # 머리는 초반에 빠르게(ease-out) 뻗는다.
        self.assertEqual(SpeedLines.visible_span(.25)[0], 0.0)  # 꼬리는 늦게 출발한다.
        # 꼬리도 ease-out이라 선형보다 먼저 많이 따라붙고 끝에서 잦아든다.
        for progress in (.4, .5, .65, .8):
            tail, head = SpeedLines.visible_span(progress)
            self.assertGreater(tail, head * (progress - TAIL_START) / (1 - TAIL_START))
        early = SpeedLines.visible_span(.5)[0] - SpeedLines.visible_span(.4)[0]
        late = SpeedLines.visible_span(.95)[0] - SpeedLines.visible_span(.85)[0]
        self.assertGreater(early, late * 3)
        lines = SpeedLines(seed=11)
        boost(lines, .1)
        line = lines.lines[0]
        lines.lines = [line]
        peaks = []
        for progress in (.2, .45, .7):
            line.age = line.life * progress
            peaks.append(max(row[3] for row in lines.vertices()))
        self.assertEqual(len({round(value, 9) for value in peaks}), 1)  # 전체 알파는 줄지 않는다.
        line.age = line.life * .999
        self.assertEqual(lines.vertices(), [])  # 꼬리가 머리를 따라잡으면 사라진다.

    def test_movement_eases_out_with_fixed_total_distance(self):
        lines = SpeedLines(seed=14)
        boost(lines, .05)
        line = lines.lines[0]
        lines.lines = [line]
        line.age, line.x, line.y = 0.0, 0.0, 0.0
        steps = 60
        positions = [0.0]
        for _ in range(steps - 1):
            lines.update(line.life / steps, "idle", (0, 0), WINDOW)
            positions.append(abs(line.x) + abs(line.y))
        first, last = positions[steps // 3] - positions[0], positions[-1] - positions[-1 - steps // 3]
        self.assertGreater(first, last * 4)  # 처음 1/3 동안 훨씬 많이 간다.
        self.assertAlmostEqual(positions[-1], line.speed * line.life, delta=line.speed * line.life * .06)
        self.assertTrue(all(b >= a for a, b in zip(positions, positions[1:])))  # 뒤로 가지 않는다.

    def test_lines_never_rotate_and_misaligned_lines_retire_fast(self):
        lines = SpeedLines(seed=12)
        boost(lines, .05, (1, 0))
        old = list(lines.lines)
        self.assertTrue(old)
        directions = [(line.dx, line.dy) for line in old]
        ages = [line.age for line in old]
        boost(lines, .02, (0, -1))  # 오른쪽 진행에서 위쪽 진행으로 90도 꺾는다.
        for line, direction, age in zip(old, directions, ages):
            self.assertEqual((line.dx, line.dy), direction)  # 줄기는 돌지 않는다.
            self.assertAlmostEqual(line.age - age, .02 * lines.retire_speed)  # 어긋난 줄기는 빨리 늙는다.
        boost(lines, .1, (0, -1))
        self.assertFalse(any(line in lines.lines for line in old))  # 옛 방향 줄기는 곧 사라진다.

    def test_slightly_changed_direction_keeps_existing_lines_unchanged(self):
        lines = SpeedLines(seed=12)
        boost(lines, .05, (1, 0))
        old = list(lines.lines)
        ages = [line.age for line in old]
        boost(lines, .02, (cos(radians(10)), sin(radians(10))))  # 10도 흔들림은 retire_angle보다 작다.
        for line, age in zip(old, ages):
            self.assertAlmostEqual(line.age - age, .02)

    def test_radial_lines_neither_turn_nor_retire_with_direction(self):
        lines = SpeedLines({"style": "radial"}, seed=13)
        boost(lines, .05, (1, 0), center=CENTER)
        before = [(line.dx, line.dy, line.age) for line in lines.lines]
        boost(lines, .02, (0, -1), center=CENTER)
        after = [(line.dx, line.dy, line.age - .02) for line in lines.lines[:len(before)]]
        for expected, actual in zip(before, after):
            self.assertEqual(expected[:2], actual[:2])
            self.assertAlmostEqual(expected[2], actual[2])

    def test_length_grows_with_speed(self):
        slow, fast = SpeedLines(seed=9), SpeedLines(seed=9)
        boost(slow, .1, speed_mps=130)
        boost(fast, .1, speed_mps=455)
        ratio = fast.lines[0].length / slow.lines[0].length
        self.assertAlmostEqual(ratio, 3.5 ** fast.length_exponent, places=6)
        with self.assertRaises(ValueError):
            SpeedLines({"reference_speed_mps": 0})

    def test_rejects_invalid_settings_and_caps_count(self):
        for settings in ({"opacity": {"boost": 1.5}}, {"lifetime_seconds": 0}, {"style": "manga"},
                         {"sustain_ratio": 1.5}, {"length_power": 0}, {"ring_pixels": [400, 100]}):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                SpeedLines(settings)
        capped = SpeedLines({"max_lines": 4})
        boost(capped, 1.0)
        self.assertLessEqual(len(capped.lines), 4)


if __name__ == "__main__":
    unittest.main()
