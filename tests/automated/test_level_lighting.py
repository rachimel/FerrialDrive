"""튜토리얼 맵의 라이트맵 표본 위치, 문 그림자 형상, 문 끝면 영역."""

from pathlib import Path
import unittest

from ferrial_drive.level.layout import load_layout, signed_area
from ferrial_drive.level.lighting import (clip_convex, gate_shadow_layers, lightmap_pieces, lightmap_size,
                                          subtract_convex)
from ferrial_drive.level.wall_mesh import ATLAS_ROWS, ATLAS_SIZE, gate_quads

MAP_PATH = Path(__file__).resolve().parents[2] / "game/tutorial_map.json"
SQUARE = ((0, 0), (10, 0), (10, 10), (0, 10))


def area(polygon):
    return abs(signed_area(polygon))


class LightingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.layout = load_layout(MAP_PATH)
        cls.gate_ids = [gate.gate_id for gate in cls.layout.gates]

    def layers(self, openness):
        return gate_shadow_layers(self.layout, {gate_id: openness for gate_id in self.gate_ids})

    def test_lightmap_covers_map_with_screen_square_texels(self):
        count, extent = lightmap_size(self.layout)
        border, texel = self.layout.border, self.layout.lighting["texel_pixels"]
        for axis, y_scale in enumerate((1, border["y_scale"])):
            self.assertGreaterEqual(extent[axis], self.layout.size_m[axis])
            self.assertAlmostEqual(extent[axis] / count[axis] * border["pixels_per_meter"] * y_scale, texel)

    def test_lightmap_is_clipped_to_zones(self):
        for (polygon, uv), zone in zip(lightmap_pieces(self.layout), self.layout.zones):
            self.assertEqual(polygon, zone.polygon)
            self.assertTrue(all(0 <= value <= 1 for pair in uv for value in pair))

    def test_zones_do_not_overlap(self):
        # 겹치면 라이트맵이 두 번 합성돼 그 자리만 더 어두워진다.
        zones = self.layout.zones
        for index, first in enumerate(zones):
            for second in zones[index + 1:]:
                common = clip_convex(first.polygon, second.polygon)
                self.assertLess(area(common) if common else 0, 1e-6, (first.surface_id, second.surface_id))

    def test_clip_convex(self):
        self.assertAlmostEqual(area(clip_convex(((5, 5), (15, 5), (15, 15), (5, 15)), SQUARE)), 25)
        self.assertEqual(clip_convex(((20, 0), (30, 0), (30, 10)), SQUARE), [])

    def test_subtract_convex(self):
        parts = subtract_convex(SQUARE, ((5, 5), (15, 5), (15, 15), (5, 15)))
        self.assertAlmostEqual(sum(area(part) for part in parts), 75)
        self.assertAlmostEqual(sum(area(part) for part in subtract_convex(SQUARE, ((20, 0), (30, 0), (30, 9)))), 100)
        self.assertEqual(subtract_convex(SQUARE, ((-1, -1), (11, -1), (11, 11), (-1, 11))), [])

    def test_gate_shadow_pieces_do_not_overlap(self):
        for openness in (0.0, 0.2, 0.5, 0.9):
            for pieces, _ in self.layers(openness):
                for index, first in enumerate(pieces):
                    for second in pieces[index + 1:]:
                        common = clip_convex(first, second)
                        self.assertLess(area(common) if common else 0, 1e-4, openness)

    def test_gate_shadows_follow_leaves(self):
        total = [sum(area(piece) for piece in self.layers(openness)[1][0]) for openness in (0.0, 0.5)]
        self.assertGreater(total[0], total[1])

    def test_open_gate_keeps_shadow_of_remaining_stubs_only(self):
        areas = [sum(area(piece) for piece in self.layers(openness)[1][0]) for openness in (0.9, 1.0)]
        self.assertGreater(areas[0], areas[1])
        self.assertEqual(areas[1] > 0, self.layout.walls["gate_open_stub_m"] > 0)

    def test_gate_shadow_layers_reach_configured_strength(self):
        light = 1.0
        for _, alpha in self.layers(0.0):
            light *= 1 - alpha / 255
        self.assertAlmostEqual(1 - light, self.layout.lighting["gate_shadow_strength"], delta=0.01)

    def test_gate_shadow_settings_do_not_follow_the_baked_wall_light(self):
        """문 그림자 값을 바꿔도 벽 라이트맵 설정은 그대로이고, 벽 값을 바꿔도 문 그림자는 그대로다."""
        before = self.layers(0.0)
        original = dict(self.layout.lighting)
        try:
            self.layout.lighting.update(cast_m=[30, -30], shadow_strength=0.1)
            self.assertEqual(self.layers(0.0), before)
            self.layout.lighting.update(gate_cast_m=[12, -12])
            self.assertNotEqual(self.layers(0.0), before)
        finally:
            self.layout.lighting.clear()
            self.layout.lighting.update(original)

    def test_gate_shadow_stays_on_floor(self):
        for pieces, _ in self.layers(0.0):
            for piece in pieces:
                center = tuple(sum(values) / len(piece) for values in zip(*piece))
                self.assertIsNotNone(self.layout.zone_at(center))

    def test_only_vertical_gates_use_shaded_end_face(self):
        for gate in self.layout.gates:
            xs, ys = zip(*gate.polygon)
            vertical = (max(ys) - min(ys)) * self.layout.border["y_scale"] > max(xs) - min(xs)
            regions = {quad.region for quad in gate_quads(gate, self.layout)}
            self.assertEqual("gate_end" in regions, vertical, gate.gate_id)

    def test_atlas_rows_fill_without_overlap(self):
        rows = sorted(ATLAS_ROWS.values())
        self.assertEqual(rows[0][0], 0)
        self.assertEqual(rows[-1][1], ATLAS_SIZE[1])
        self.assertTrue(all(first[1] == second[0] for first, second in zip(rows, rows[1:])))


if __name__ == "__main__":
    unittest.main()
