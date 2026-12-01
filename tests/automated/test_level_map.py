from math import hypot
from pathlib import Path
import unittest

from ferrial_drive.json_io import read_json
from ferrial_drive.level.border import border_tiles, boundary_loops, fitted_tiles, screen_offset, threshold_tiles
from ferrial_drive.level.layout import contains, load_layout, offset_polygon, signed_area, tile_polygon
from ferrial_drive.level.minimap import MinimapFit, boundary_segments, map_walls

ROOT = Path(__file__).resolve().parents[2]
SQUARE = ((0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0))


def total_length(segments):
    return sum(hypot(b[0] - a[0], b[1] - a[1]) for a, b in segments)


class GeometryTest(unittest.TestCase):
    def test_tiles_keep_area_and_uv_range(self):
        polygon = ((3.0, 4.0), (47.0, 4.0), (60.0, 30.0), (3.0, 30.0))
        pieces = tile_polygon(polygon, (20, 62.325))
        self.assertAlmostEqual(sum(abs(signed_area(list(points))) for _, _, points, _ in pieces),
                               abs(signed_area(polygon)), places=6)
        self.assertTrue(all(0 <= value <= 1 for *_, uv in pieces for texel in uv for value in texel))

    def test_offset_moves_every_edge_without_corner_spikes(self):
        for polygon in (SQUARE, SQUARE[::-1]):
            self.assertEqual(sorted(offset_polygon(polygon, 2)),
                             [(-2.0, -2.0), (-2.0, 12.0), (12.0, -2.0), (12.0, 12.0)])

    def test_boundary_removes_shared_doorway(self):
        neighbor = ((10.0, 2.0), (20.0, 2.0), (20.0, 6.0), (10.0, 6.0))
        segments = boundary_segments([SQUARE, neighbor])
        self.assertAlmostEqual(total_length(segments), 40 + 28 - 8)

    def test_boundary_handles_overlap(self):
        overlapped = ((5.0, 0.0), (15.0, 0.0), (15.0, 10.0), (5.0, 10.0))
        self.assertAlmostEqual(total_length(boundary_segments([SQUARE, overlapped])), 50)


class BorderTest(unittest.TestCase):
    def test_border_has_same_screen_width_on_both_axes(self):
        outer = screen_offset(SQUARE, 16, 25.6, 0.3209)
        left = min(x for x, _ in SQUARE) - min(x for x, _ in outer)
        top = min(y for _, y in SQUARE) - min(y for _, y in outer)
        self.assertAlmostEqual(left * 25.6, 16)
        self.assertAlmostEqual(top * 25.6 * 0.3209, 16)

    def test_border_tiles_cover_inner_band(self):
        square = tuple((x * 10, y * 30) for x, y in SQUARE)
        inner = screen_offset(square, -28, 25.6, 0.3209)
        pieces = border_tiles(square, 28, 64, 25.6, 0.3209)
        self.assertAlmostEqual(sum(abs(signed_area(list(points))) for points, _ in pieces),
                               signed_area(square) - signed_area(inner), places=4)
        self.assertTrue(all(0 <= value <= 1 for _, uv in pieces for texel in uv for value in texel))


class FittedTileTest(unittest.TestCase):
    def test_segments_are_equal_and_reach_both_ends(self):
        for polygon, axis in ((((0, 0), (2.5, 0), (2.5, 50), (0, 50)), 1), (((0, 0), (85, 0), (85, 7.5), (0, 7.5)), 0)):
            pieces = fitted_tiles(polygon, 128, 25.6, 0.3209)
            spans = [(min(p[axis] for p in points), max(p[axis] for p in points)) for points, _ in pieces]
            self.assertEqual((spans[0][0], spans[-1][1]), (0, max(p[axis] for p in polygon)))
            lengths = [high - low for low, high in spans]
            self.assertAlmostEqual(min(lengths), max(lengths))


class TutorialMapTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.layout = load_layout(ROOT / "game/tutorial_map.json")

    def test_every_training_point_is_on_a_floor(self):
        layout = self.layout
        points = (layout.player_start, layout.guard_drone, *layout.move_markers, *layout.gun_targets,
                  *layout.melee_targets, *layout.arena_spawn_area)
        for point in points:
            self.assertIsNotNone(layout.zone_at(point), point)

    def test_zones_form_one_connected_route(self):
        zones = self.layout.zones
        for previous, current in zip(zones, zones[1:]):
            separate = (total_length(boundary_segments([previous.polygon]))
                        + total_length(boundary_segments([current.polygon])))
            self.assertLess(total_length(boundary_segments([previous.polygon, current.polygon])), separate - 1,
                            (previous.surface_id, current.surface_id))

    def test_training_room_sides_are_straight_and_symmetric(self):
        room = next(zone for zone in self.layout.zones if zone.surface_id == "training_room").polygon
        center = (min(x for x, _ in room) + max(x for x, _ in room)) / 2
        for x, y in room:
            self.assertTrue(contains(room, (2 * center - x, y)))

    def test_union_boundary_is_one_closed_loop(self):
        self.assertEqual(len(boundary_loops([zone.polygon for zone in self.layout.zones])), 1)

    def test_gates_fill_their_doorway_exactly(self):
        walls = boundary_segments([zone.polygon for zone in self.layout.zones])

        def on_wall(point):
            return any(abs(hypot(point[0] - a[0], point[1] - a[1]) + hypot(point[0] - b[0], point[1] - b[1])
                           - hypot(b[0] - a[0], b[1] - a[1])) < 1e-6 for a, b in walls)

        for gate in self.layout.gates:
            for point in gate.line:
                self.assertTrue(on_wall(point), (gate.gate_id, point))

    def test_border_projection_matches_game(self):
        presentation = read_json(ROOT / "samples/sword_movement/movement_config.json")["presentation"]
        self.assertEqual((self.layout.border["pixels_per_meter"], self.layout.border["y_scale"]),
                         (presentation["pixels_per_meter"], presentation["projection_y_scale"]))

    def test_diagonal_walls_are_45_degrees_on_screen(self):
        y_scale = self.layout.border["y_scale"]
        diagonals = [(b[0] - a[0], (b[1] - a[1]) * y_scale)
                     for a, b in boundary_segments([zone.polygon for zone in self.layout.zones])
                     if abs(b[0] - a[0]) > 1e-6 and abs(b[1] - a[1]) > 1e-6]
        self.assertEqual(len(diagonals), 4)
        for across, down in diagonals:
            self.assertAlmostEqual(abs(down / across), 1, places=3)

    def test_thresholds_continue_the_room_border_on_the_panel_grid(self):
        border = self.layout.border
        scale = border["pixels_per_meter"], border["y_scale"]
        loops = boundary_loops([zone.polygon for zone in self.layout.zones])
        existing = [points for loop in loops
                    for points, _ in border_tiles(loop, border["width_pixels"], border["length_pixels"], *scale)]
        tile = self.layout.materials["deck_end"].tile_m
        self.assertEqual(len(self.layout.thresholds), 2)
        for start, end in self.layout.thresholds:
            axis = 0 if abs(start[0] - end[0]) < 1e-9 else 1
            pitch = tile[axis] / 4
            self.assertAlmostEqual(start[axis] / pitch, round(start[axis] / pitch), places=3)
            for points, _ in threshold_tiles(start, end, border["width_pixels"], border["length_pixels"], *scale):
                center = tuple(sum(values) / len(points) for values in zip(*points))
                self.assertFalse(any(contains(other, center) for other in existing), center)

    def test_exit_gate_meets_the_threshold_and_walls_sit_on_the_grid(self):
        gate = next(gate for gate in self.layout.gates if gate.gate_id == "gate_exit")
        start, end = self.layout.thresholds[1]
        self.assertAlmostEqual(max(y for _, y in gate.polygon), start[1])
        pitch = self.layout.materials["deck_end"].tile_m[0] / 4
        for x in (start[0], end[0]):
            self.assertAlmostEqual(x / pitch, round(x / pitch), places=3)

    def test_floor_panels_are_square_on_screen(self):
        y_scale = read_json(ROOT / "samples/sword_movement/movement_config.json")["presentation"]["projection_y_scale"]
        for name in ("deck", "deck_dark", "deck_end"):
            width, height = self.layout.materials[name].tile_m
            self.assertAlmostEqual(height * y_scale, width, delta=0.05)

    def test_minimap_walls_fit_panel_and_keep_aspect(self):
        fit = MinimapFit(self.layout.size_m, (240, 160))
        walls = map_walls(self.layout, fit)
        self.assertTrue(walls)
        self.assertTrue(all(0 <= value <= 1 for line in walls for value in line))
        origin, far = fit.point((0, 0)), fit.point((100, 100))
        self.assertAlmostEqual((far[0] - origin[0]) * 240, (far[1] - origin[1]) * 160)


class MinimapContactTests(unittest.TestCase):
    def test_enemy_contacts_land_on_the_floor_plan_position(self):
        from ferrial_drive.combat.training_ground import GroundProjection
        from ferrial_drive.level.minimap import MinimapFit, contact_scale

        fit = MinimapFit((900, 600), (300, 220))
        projection = GroundProjection(25.6, 0.32)
        limit = 1200
        player_m, enemy_m = (200.0, 150.0), (340.0, 95.0)
        player_px, enemy_px = projection.project(player_m), projection.project(enemy_m)
        contact = ((enemy_px[0] - player_px[0]) / limit, (player_px[1] - enemy_px[1]) / limit)
        sx, sy = contact_scale(fit, projection, limit)
        # 미니맵 위치 = 플레이어 위치 + 접촉 좌표 × 배율(세로는 화면 아래가 +)
        px, py = (value * size for value, size in zip(fit.point(player_m), fit.panel_size))
        ex, ey = (value * size for value, size in zip(fit.point(enemy_m), fit.panel_size))
        self.assertAlmostEqual(px + contact[0] * sx, ex)
        self.assertAlmostEqual(py - contact[1] * sy, ey)


if __name__ == "__main__":
    unittest.main()
