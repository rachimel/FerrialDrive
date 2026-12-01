"""띠·리본·불꽃·충격파의 일괄 제출이 기존 삼각형·선분과 같은 정점·색·알파를 만드는지 검사한다."""

from collections import Counter
from types import SimpleNamespace
import unittest

import numpy as np

from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.rendering.combat_action_effects import CombatActionEffects
from ferrial_drive.ui.pico_renderer import GEOMETRY_VERTEX_DTYPE, PicoRenderer

from .legacy_action_effects import LegacyActionEffects

PHASES = (.05, .5, .93)


class Recorder:
    """그리기 호출만 기록하는 렌더러. 새 일괄 호출은 기존 호출 단위로 풀어 둔다."""

    def __init__(self):
        self.triangles_list, self.lines, self.circles, self.shapes = [], [], [], []
        self.batches = 0

    def filled_triangle(self, first, second, third, color, opacity=1):
        self.triangles_list.append((first, second, third, color, opacity))

    def triangles(self, triangles):
        self.batches += 1
        self.triangles_list.extend(tuple(triangle) for triangle in triangles)

    def line(self, x1, y1, x2, y2, color, opacity=1):
        self.lines.append((x1, y1, x2, y2, color, opacity))

    def polyline(self, points, color, opacity=1):
        self.batches += 1
        for (x1, y1), (x2, y2) in zip(points, points[1:]):
            self.lines.append((x1, y1, x2, y2, color, opacity))

    def circle(self, *arguments):
        self.circles.append(arguments)

    def circle_outline(self, *arguments):
        self.circles.append(arguments)

    def effect_shape(self, *arguments, **keywords):
        self.shapes.append((arguments, keywords))


CAMERA = SimpleNamespace(zoom=1.25, world_to_screen=lambda point: (point[0] + 960, point[1] + 540))


def drawn(effects_class, emit, phase):
    effects, renderer = effects_class(), Recorder()
    emit(effects)
    effect = effects.effects[0]
    effect.elapsed_seconds = phase * effect.duration_seconds
    effects.draw(renderer, CAMERA)
    return renderer


class ActionEffectGeometryTests(unittest.TestCase):
    def assert_same_triangles(self, emit):
        for phase in PHASES:
            with self.subTest(phase=phase):
                old, new = drawn(LegacyActionEffects, emit, phase), drawn(CombatActionEffects, emit, phase)
                self.assertTrue(new.triangles_list)
                self.assertEqual(new.triangles_list, old.triangles_list)
                self.assertEqual(new.batches, 1)
                self.assertEqual(new.lines, old.lines)
                self.assertEqual(new.circles, old.circles)

    def test_shotgun_bands_keep_triangle_vertices_colors_alpha_and_order(self):
        self.assert_same_triangles(lambda fx: fx.emit("shotgun", Vec2(10, 20), Vec2(110, 60)))

    def test_rail_bands_keep_triangle_vertices_colors_alpha_and_order(self):
        self.assert_same_triangles(lambda fx: fx.emit("rail_ultimate", Vec2(), Vec2(500, -80)))

    def test_missile_body_and_flame_band_keep_triangles(self):
        for width, color, opacity in ((2.5, "#D4DAD8", 1), (7, "#FF792E", .9)):
            old, new = Recorder(), Recorder()
            args = (Vec2(100, 100), Vec2(131, 118), width, color, opacity)
            LegacyActionEffects.band(old, *args)
            CombatActionEffects.band(new, *args)
            self.assertEqual(new.triangles_list, old.triangles_list)
            self.assertEqual(len(new.triangles_list), 2)
            self.assertEqual(new.batches, 1)

    def test_tonfa_ribbon_keeps_triangles_and_edge_lines(self):
        def hand_at(phase):
            return Vec2(phase * 300, phase ** 2 * 200)

        for phase in (.3, .5, .75):
            with self.subTest(phase=phase):
                old, new = Recorder(), Recorder()
                LegacyActionEffects.draw_tonfa_ribbon(old, hand_at, phase, 1.25, "#50B8F2")
                CombatActionEffects.draw_tonfa_ribbon(new, hand_at, phase, 1.25, "#50B8F2")
                self.assertTrue(new.triangles_list)
                self.assertEqual(new.triangles_list, old.triangles_list)
                self.assertEqual(new.lines, old.lines)
                self.assertEqual(new.batches, 1)

    def test_spark_circle_uses_the_same_center_radius_color_and_alpha(self):
        emitters = (lambda fx: fx.emit_break(Vec2(5, 5), "#FFAA55"),
                    lambda fx: fx.emit("missile_launch", Vec2(5, 5)),
                    lambda fx: fx.emit("counter", Vec2(5, 5), Vec2(6, 5)))
        for emit in emitters:
            for phase in PHASES:
                old, new = drawn(LegacyActionEffects, emit, phase), drawn(CombatActionEffects, emit, phase)
                self.assertEqual(new.circles, old.circles)
                self.assertEqual(Counter(new.lines), Counter(old.lines))

    def test_counter_wave_segments_match_in_color_and_alpha(self):
        emit = lambda fx: fx.emit_counter_wave(Vec2(), Vec2(768, 0), Vec2(0, 180))
        for phase in PHASES:
            old, new = drawn(LegacyActionEffects, emit, phase), drawn(CombatActionEffects, emit, phase)
            self.assertEqual(Counter(new.lines), Counter(old.lines))
            self.assertLessEqual(new.batches, 7)

    def test_triangles_pack_positions_colors_and_alpha_into_one_geometry_submit(self):
        import pico2d.pico2d as pico

        submitted = []

        def geometry(renderer, texture, vertices, count, indices, index_count):
            data = np.frombuffer(vertices, dtype=GEOMETRY_VERTEX_DTYPE, count=count).copy()
            submitted.append((texture, data, list(indices[:index_count]), count, index_count))
            return 0

        stub = SimpleNamespace(SDL_Vertex=pico.SDL_Vertex, renderer=None, SDL_RenderGeometry=geometry)
        renderer = PicoRenderer.__new__(PicoRenderer)
        renderer.pico, renderer.geometry_vertices, renderer.geometry_indices = stub, None, None
        renderer.geometry_capacity = 0
        renderer.triangles([((0, 1), (2.5, 3), (4, 5.25), "#FF8000", .5),
                            ((9, 9), (9, 9), (9, 9), "#000000", 0),
                            ((6, 7), (8, 9), (10, 11), "#0A0B0C", 1)])
        self.assertEqual(len(submitted), 1)
        texture, data, indices, count, index_count = submitted[0]
        self.assertIsNone(texture)
        self.assertEqual((count, index_count, indices), (6, 6, [0, 1, 2, 3, 4, 5]))
        self.assertEqual(data["x"].tolist(), [0, 2.5, 4, 6, 8, 10])
        self.assertEqual(data["y"].tolist(), [1, 3, 5.25, 7, 9, 11])
        self.assertEqual([tuple(row) for row in data[["red", "green", "blue", "alpha"]].tolist()],
                         [(255, 128, 0, 128)] * 3 + [(10, 11, 12, 255)] * 3)
        renderer.triangles([])
        renderer.triangles([((0, 0), (1, 0), (0, 1), "#FFFFFF", 0)])
        self.assertEqual(len(submitted), 1)
        renderer.triangles([((0, 0), (1, 0), (0, 1), "#FFFFFF", 1)] * 300)
        self.assertEqual(submitted[-1][3], 900)


if __name__ == "__main__":
    unittest.main()
