from math import hypot
from pathlib import Path
from random import Random
import unittest

from ferrial_drive.level.collision import MapCollision, closest_on_rect, closest_on_segment
from ferrial_drive.level.gates import GateMotion, leaf_rects
from ferrial_drive.level.layout import load_layout
from ferrial_drive.level.wall_mesh import COVER_MARGIN_M, gate_quads, in_front, wall_quads

ROOT = Path(__file__).resolve().parents[2]
RADIUS = 2.5


class CollisionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.layout = load_layout(ROOT / "game/tutorial_map.json")
        cls.gate_ids = tuple(gate.gate_id for gate in cls.layout.gates)
        cls.zones = {zone.surface_id: zone for zone in cls.layout.zones}

    def center(self, zone_id):
        xs, ys = zip(*self.zones[zone_id].polygon)
        return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2

    def assert_safe(self, collision, point):
        self.assertIsNotNone(self.layout.zone_at(point), point)
        for start, end in collision.walls:
            near = closest_on_segment(point, start, end)
            self.assertGreaterEqual(hypot(point[0] - near[0], point[1] - near[1]), RADIUS - 1e-6, point)

    def test_stops_at_wall_even_with_a_huge_step(self):
        collision = MapCollision(self.layout)
        start = self.layout.player_start
        top = min(y for _, y in self.zones["start"].polygon)
        for distance in (5, 200, 5000):
            end = collision.move(start, (start[0], start[1] - distance), RADIUS)
            self.assertAlmostEqual(end[1], max(start[1] - distance, top + RADIUS), places=6)

    def test_slides_along_wall(self):
        collision = MapCollision(self.layout)
        top = min(y for _, y in self.zones["start"].polygon)
        start = self.layout.player_start[0], top + RADIUS
        end = collision.move(start, (start[0] + 20, start[1] - 20), RADIUS)
        self.assertAlmostEqual(end[0], start[0] + 20, places=6)
        self.assertAlmostEqual(end[1], top + RADIUS, places=6)

    def test_closed_gate_blocks_and_open_gate_passes(self):
        collision = MapCollision(self.layout)
        gate = collision.gate_rects["gate_start"]
        start = gate[0] - 10, (gate[1] + gate[3]) / 2
        target = gate[2] + 10, start[1]
        self.assertAlmostEqual(collision.move(start, target, RADIUS)[0], gate[0] - RADIUS, places=6)
        collision.set_gate("gate_start", True)
        self.assertAlmostEqual(collision.move(start, target, RADIUS)[0], target[0], places=6)

    def test_gate_does_not_close_on_the_body(self):
        collision = MapCollision(self.layout, open_gates=("gate_start",))
        left, top, right, bottom = collision.gate_rects["gate_start"]
        inside = (left + right) / 2, (top + bottom) / 2
        self.assertFalse(collision.set_gate("gate_start", False, position=inside, radius=RADIUS))
        self.assertTrue(collision.is_open("gate_start"))
        self.assertTrue(collision.set_gate("gate_start", False, position=(left - 10, inside[1]), radius=RADIUS))

    def route(self):
        corridor_y = self.center("move_corridor")[1]
        training_x = self.center("training_room")[0]
        exit_x = self.center("exit_link")[0]
        arena_y = self.center("arena")[1]
        return [self.layout.player_start, (self.center("move_corridor")[0], corridor_y), (training_x, corridor_y),
                (self.center("arena_corridor")[0], corridor_y), (exit_x, corridor_y), (exit_x, arena_y),
                (exit_x, self.center("end")[1])]

    def walk(self, collision):
        points = self.route()
        position = points[0]
        for target in points[1:]:
            for _ in range(2000):
                dx, dy = target[0] - position[0], target[1] - position[1]
                length = hypot(dx, dy)
                if length < 0.01:
                    break
                step = min(length, 250 / 60)
                moved = collision.move(position, (position[0] + dx / length * step, position[1] + dy / length * step),
                                       RADIUS)
                if hypot(moved[0] - position[0], moved[1] - position[1]) < 1e-6:
                    return position, False
                position = moved
        return position, hypot(position[0] - points[-1][0], position[1] - points[-1][1]) < 0.1

    def test_whole_route_is_walkable_only_with_gates_open(self):
        self.assertTrue(self.walk(MapCollision(self.layout, open_gates=self.gate_ids))[1])
        for blocked in self.gate_ids:
            opened = tuple(gate_id for gate_id in self.gate_ids if gate_id != blocked)
            self.assertFalse(self.walk(MapCollision(self.layout, open_gates=opened))[1], blocked)

    def test_random_boost_moves_never_leave_the_floor(self):
        for opened in ((), self.gate_ids):
            collision = MapCollision(self.layout, open_gates=opened)
            random = Random(20261130)
            for zone in self.layout.zones:
                position = self.center(zone.surface_id)
                if any(hypot(position[0] - closest_on_rect(position, rect)[0],
                             position[1] - closest_on_rect(position, rect)[1]) < RADIUS
                       for rect in collision.gate_rects.values()):
                    continue
                direction = 1.0, 0.0
                for step in range(600):
                    if step % 25 == 0:
                        direction = random.uniform(-1, 1), random.uniform(-1, 1)
                    length = hypot(*direction) or 1
                    reach = random.choice((0.8, 4.2, 12.5))
                    position = collision.move(position, (position[0] + direction[0] / length * reach,
                                                         position[1] + direction[1] / length * reach), RADIUS)
                    self.assert_safe(collision, position)
                    for gate_id, rect in collision.gate_rects.items():
                        if not collision.is_open(gate_id):
                            near = closest_on_rect(position, rect)
                            self.assertGreaterEqual(hypot(position[0] - near[0], position[1] - near[1]),
                                                    RADIUS - 1e-6, (gate_id, position))


class GateMotionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.layout = load_layout(ROOT / "game/tutorial_map.json")

    def setUp(self):
        self.collision = MapCollision(self.layout)
        self.motion = GateMotion(self.collision, 1.0)
        left, top, right, bottom = self.collision.gate_rects["gate_start"]
        self.middle = (top + bottom) / 2
        self.outside = left - 20, self.middle
        self.inside = (left + right) / 2, self.middle

    def run_for(self, seconds, position):
        for _ in range(round(seconds * 60)):
            self.motion.update(1 / 60, position=position, radius=RADIUS)

    def test_leaves_split_from_the_center_toward_both_ends(self):
        self.assertEqual(leaf_rects((0, 0, 100, 5), 0, 0), ((0, 0, 50, 5), (50, 0, 100, 5)))
        self.assertEqual(leaf_rects((0, 0, 100, 5), 0, 0.5), ((0, 0, 25, 5), (75, 0, 100, 5)))
        self.assertEqual(leaf_rects((0, 0, 100, 5), 0, 1), ())
        # 남기는 길이가 있으면 다 열려도 양 끝에 문짝이 보인다.
        self.assertEqual(leaf_rects((0, 0, 100, 5), 0, 1, 4), ((0, 0, 4, 5), (96, 0, 100, 5)))
        self.assertEqual(leaf_rects((0, 0, 100, 5), 0, 0, 4), ((0, 0, 50, 5), (50, 0, 100, 5)))

    def test_opening_takes_time_and_passes_once_the_gap_is_wide_enough(self):
        self.motion.command("gate_start", True, position=self.outside, radius=RADIUS)
        target = self.inside[0] + 20, self.middle

        def reaches():
            return abs(self.collision.move(self.outside, target, RADIUS)[0] - target[0]) < 1e-6

        self.assertFalse(reaches())
        self.run_for(0.2, self.outside)
        # easeOutQuint: 시간의 20%에서 거리의 약 67%를 연다.
        self.assertAlmostEqual(self.collision.openness["gate_start"], 1 - 0.8 ** 5, delta=0.02)
        self.assertTrue(reaches())
        self.run_for(0.9, self.outside)
        self.assertTrue(self.collision.is_open("gate_start"))

    def test_pushing_an_opening_door_does_not_drift_sideways(self):
        self.motion.command("gate_start", True, position=self.outside, radius=RADIUS)
        position = self.outside
        for _ in range(90):
            self.motion.update(1 / 60, position=position, radius=RADIUS)
            position = self.collision.move(position, (position[0] + 250 / 60, position[1]), RADIUS)
        self.assertGreater(position[0], self.inside[0] + 20)
        self.assertAlmostEqual(position[1], self.middle, places=6)

    def test_closing_reopens_when_the_body_enters_the_doorway(self):
        self.motion.command("gate_start", True, position=self.outside, radius=RADIUS, instant=True)
        self.assertFalse(self.motion.command("gate_start", False, position=self.inside, radius=RADIUS))
        self.motion.command("gate_start", False, position=self.outside, radius=RADIUS)
        self.run_for(0.3, self.outside)
        partial = self.collision.openness["gate_start"]
        self.assertTrue(0 < partial < 1)
        self.motion.update(1 / 60, position=self.inside, radius=RADIUS)
        self.assertTrue(self.motion.is_opening("gate_start"))
        self.run_for(1.0, self.inside)
        self.assertTrue(self.collision.is_open("gate_start"))

    def test_seam_art_moves_with_each_leaf_and_appears_once(self):
        gate = next(gate for gate in self.layout.gates if gate.gate_id == "gate_exit")
        xs = [x for x, _ in gate.polygon]
        center = (min(xs) + max(xs)) / 2
        shift = ((max(xs) - min(xs)) / 2 - self.layout.walls["gate_open_stub_m"]) * 0.4
        leads = sorted((quad for quad in gate_quads(gate, self.layout, 0.4) if quad.region == "door_lead"),
                       key=lambda quad: quad.points[0][0])
        self.assertEqual(len(leads), 2)
        self.assertAlmostEqual(leads[0].points[1][0], center - shift)
        self.assertAlmostEqual(leads[1].points[0][0], center + shift)
        tops = sorted((quad for quad in gate_quads(gate, self.layout, 0.4) if quad.region == "door_top_lead"),
                      key=lambda quad: quad.points[0][0])
        self.assertEqual(len(tops), 2)
        self.assertAlmostEqual(tops[0].points[1][0], center - shift)
        self.assertAlmostEqual(tops[1].points[0][0], center + shift)
        # 두 문짝 모두 이음새 쪽이 u=0이라 그림이 좌우 대칭이다.
        self.assertAlmostEqual(leads[0].uv[1][0], 0)
        self.assertAlmostEqual(leads[1].uv[0][0], 0)

    def test_fully_open_doors_stay_visible_and_solid_at_both_ends(self):
        stub = self.layout.walls["gate_open_stub_m"]
        self.assertGreater(stub, 0)
        for gate in self.layout.gates:
            self.collision.set_gate(gate.gate_id, True)
            self.assertTrue(self.collision.is_open(gate.gate_id))
            leaves, axis = self.collision.leaves[gate.gate_id], self.collision.gate_axes[gate.gate_id]
            self.assertEqual(len(leaves), 2)
            for leaf in leaves:
                self.assertAlmostEqual(leaf[axis + 2] - leaf[axis], stub)
            self.assertTrue(any(quad.region == "door_top_lead" for quad in gate_quads(gate, self.layout, 1.0)))
        left, top, right, bottom = self.collision.gate_rects["gate_start"]
        end = self.collision.move((left - 20, top + stub / 2), (right + 20, top + stub / 2), RADIUS)
        self.assertLess(end[1] - top, stub + RADIUS + 1e-6 + 10)
        self.assertFalse(any(abs(end[0] - leaf[0]) < RADIUS and leaf[1] < end[1] < leaf[3]
                             for leaf in self.collision.leaves["gate_start"]))

    def test_sliding_quads_stay_inside_the_doorway(self):
        for gate in self.layout.gates:
            xs, ys = zip(*gate.polygon)
            for openness in (0.0, 0.25, 0.7, 0.999, 1.0):
                quads = gate_quads(gate, self.layout, openness)
                self.assertTrue(quads, (gate.gate_id, openness))
                self.assertLessEqual(len(quads), len(gate_quads(gate, self.layout)) + 2)
                for quad in quads:
                    self.assertTrue(all(0 <= value <= 1 + 1e-9 for texel in quad.uv for value in texel))
                    for x, y, _ in quad.points:
                        self.assertTrue(min(xs) - 1e-6 <= x <= max(xs) + 1e-6
                                        and min(ys) - 1e-6 <= y <= max(ys) + 1e-6)


class DrawOrderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.layout = load_layout(ROOT / "game/tutorial_map.json")
        cls.walls = wall_quads(cls.layout)

    def pushed(self, start, direction, frames=90):
        """대시 속도로 벽에 밀 때의 프레임별 위치."""
        collision = MapCollision(self.layout)
        position = start
        for _ in range(frames):
            position = collision.move(position, (position[0] + direction[0] * 100 / 60,
                                                 position[1] + direction[1] * 100 / 60), RADIUS)
            yield position

    def test_walls_behind_a_body_pushed_into_them_never_come_forward(self):
        """대각선 벽에 대시로 밀며 미끄러져도 벽선이 몸체보다 북쪽인 면은 앞으로 나오지 않는다."""
        zones = {zone.surface_id: zone for zone in self.layout.zones}
        xs, ys = zip(*zones["training_room"].polygon)
        center = (min(xs) + max(xs)) / 2, min(ys) + 80
        for direction in ((-1, 0), (1, 0), (-.7071, -.7071), (.7071, -.7071), (0, -1)):
            for position in self.pushed(center, direction):
                for quad in self.walls:
                    (ax, ay), (bx, by) = quad.line
                    if not min(ax, bx) <= position[0] <= max(ax, bx):
                        continue
                    wall_y = ay + (by - ay) * (position[0] - ax) / (bx - ax)
                    if wall_y < position[1]:
                        self.assertFalse(in_front(quad, position, RADIUS), (direction, position, quad.region))

    def test_vertical_gate_beside_the_body_stays_behind(self):
        gate = next(gate for gate in self.layout.gates if gate.gate_id == "gate_start")
        left = min(x for x, _ in gate.polygon)
        middle = sum(y for _, y in gate.polygon) / len(gate.polygon)
        quads = gate_quads(gate, self.layout)
        for position in self.pushed((left - 30, middle), (1, 0)):
            self.assertFalse(any(in_front(quad, position, RADIUS) for quad in quads), position)
        self.assertAlmostEqual(position[0], left - RADIUS, places=6)
        self.assertGreater(COVER_MARGIN_M, 0)

    def test_open_vertical_gate_puts_only_the_south_leaf_in_front(self):
        gate = next(gate for gate in self.layout.gates if gate.gate_id == "gate_start")
        xs, ys = zip(*gate.polygon)
        position = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        front = [quad for quad in gate_quads(gate, self.layout, 0.8) if in_front(quad, position, RADIUS)]
        self.assertTrue(front)
        self.assertTrue(all(quad.north > position[1] for quad in front))

    def test_horizontal_gate_order_follows_the_side_of_the_body(self):
        gate = next(gate for gate in self.layout.gates if gate.gate_id == "gate_exit")
        xs, ys = zip(*gate.polygon)
        x = (min(xs) + max(xs)) / 2
        quads = gate_quads(gate, self.layout)
        self.assertTrue(all(in_front(quad, (x, min(ys) - RADIUS), RADIUS) for quad in quads))
        self.assertFalse(any(in_front(quad, (x, max(ys) + RADIUS), RADIUS) for quad in quads))


class WallMeshTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.layout = load_layout(ROOT / "game/tutorial_map.json")

    def test_wall_footprints_stay_outside_the_floor(self):
        quads = [quad for quad in wall_quads(self.layout) if quad.region in ("cap", "edge")]
        self.assertTrue(quads)
        for quad in quads:
            xs, ys, _ = zip(*quad.points)
            center = sum(xs) / 4, sum(ys) / 4
            self.assertIsNone(self.layout.zone_at(center), (quad.region, center))

    def test_camera_side_walls_stay_flat(self):
        """카메라 앞쪽(방의 아래) 가로 벽은 높이 0이라 아래 테두리를 가리지 않는다."""
        faces = [quad for quad in wall_quads(self.layout) if quad.region == "face"]
        bottom = max(y for zone in self.layout.zones if zone.surface_id == "start" for _, y in zone.polygon)
        self.assertFalse([quad for quad in faces if abs(quad.points[-1][1] - bottom) < 1e-6])
        self.assertTrue(faces)

    def test_only_walls_with_a_visible_face_are_raised(self):
        height = self.layout.walls["height_m"]
        faces = [quad for quad in wall_quads(self.layout) if quad.region == "face"]
        tops = [quad for quad in wall_quads(self.layout)
                if quad.region in ("cap", "edge") and all(z == height for *_, z in quad.points)]
        self.assertTrue(faces and tops)
        for quad in faces:
            self.assertGreater(abs(quad.points[1][0] - quad.points[0][0]), 0)
        for quad in tops:
            xs, ys, _ = zip(*quad.points)
            # 높이 선 옆쪽 벽의 윗면은 가로 폭이 벽 두께뿐이고 세로로 길다.
            self.assertFalse(max(xs) - min(xs) < 1 and max(ys) - min(ys) > 3.5, quad.points)

    def test_each_raised_wall_has_equal_bays_with_pillars_at_both_ends(self):
        settings, scale = self.layout.walls, self.layout.border["pixels_per_meter"]
        quads = wall_quads(self.layout)

        def span(quad):
            return tuple(sorted((quad.points[0][0], quad.points[1][0])))

        pillars = [quad for quad in quads if quad.region == "pillar"]
        self.assertTrue(pillars)
        for quad in pillars:
            left, right = span(quad)
            self.assertAlmostEqual((right - left) * scale, settings["pillar_pixels"], places=4)
        for quad in quads:
            if quad.region != "face":
                continue
            left, right = span(quad)
            self.assertLess((right - left) * scale, settings["bay_pixels"] * 1.5 + 1e-6)
            for end in (left, right):
                covered = any(span(pillar)[0] - 1e-6 <= end <= span(pillar)[1] + 1e-6 for pillar in pillars)
                self.assertTrue(covered, (left, right, end))

    def test_gates_are_as_tall_as_the_walls_and_faces_fill_the_width(self):
        self.assertGreaterEqual(self.layout.walls["gate_height_m"], self.layout.walls["height_m"])
        for gate in self.layout.gates:
            xs = [x for x, _ in gate.polygon]
            faces = [quad for quad in gate_quads(gate, self.layout) if quad.region in ("gate_face", "door_lead", "gate_end")]
            edges = {}
            for quad in faces:
                edges.setdefault(round(quad.depth, 6), []).append(quad.points[1][0] - quad.points[0][0])
            for widths in edges.values():
                self.assertAlmostEqual(sum(widths), max(xs) - min(xs))
            for quad in faces:
                self.assertEqual([v for _, v in quad.uv], [0, 0, 1, 1])

    def test_gate_quads_stand_on_the_gate_footprint(self):
        for gate in self.layout.gates:
            xs, ys = zip(*gate.polygon)
            quads = gate_quads(gate, self.layout)
            self.assertLessEqual({quad.region for quad in quads}, {"gate_top", "door_top_lead", "gate_face", "door_lead", "gate_end"})
            for quad in quads:
                for x, y, z in quad.points:
                    self.assertTrue(min(xs) - 1e-6 <= x <= max(xs) + 1e-6 and min(ys) - 1e-6 <= y <= max(ys) + 1e-6)
                    self.assertIn(z, (0, self.layout.walls["gate_height_m"]))


if __name__ == "__main__":
    unittest.main()
