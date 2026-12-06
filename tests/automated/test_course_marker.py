"""훈련 코스 마커의 화면 밖 방향 화살표 위치와 패널 탐사 경로를 확인한다."""

import unittest
from types import SimpleNamespace

from math import pi

from ferrial_drive.rendering.effect_shapes import SHAPES, pad_gap_shape_name
from ferrial_drive.ui.course_marker import (REACH_FLASH_SECONDS, SPIN_SECONDS, draw_course_markers, draw_reach_flash, edge_anchor,
                                            flow_speed_pixels, offscreen_arrow)
from ferrial_drive.ui.panel_probe import PanelProbeRenderer


class PanelProbeTests(unittest.TestCase):
    def test_course_markers_draw_through_the_panel_probe(self):
        # 일시정지 중에는 같은 UI 경로를 패널 탐사 렌더러로 한 번 더 지난다.
        source = SimpleNamespace(draw_transform=lambda: ((1, 1), (0, 0, 1920, 1080), (1920, 1080), None),
                                 text_size=lambda *args: (40, 20))
        view = SimpleNamespace(renderer=PanelProbeRenderer(source), ui_accent="#10BDF5",
                               polygon=lambda *args, **kwargs: None,
                               config=SimpleNamespace(window={"width": 1920, "height": 1080},
                                                      colors={"background": "#000000", "text": "#FFFFFF"}))
        self.assertTrue(draw_course_markers(view, [(5000, 540), (900, 500)], 0, (120, 60), 1.0, distance_m=42))
        draw_reach_flash(view, (960, 540), (120, 60), .1, 1.0)


class RecordingView:
    """그린 도형의 개수와 불투명도를 기록하는 가짜 화면."""

    def __init__(self):
        self.shapes, self.polygons = [], []
        self.renderer = SimpleNamespace(effect_shape=lambda *args: self.shapes.append(args),
                                        filtered_polygons=lambda *args: None, text_size=lambda *args: (40, 20),
                                        text=lambda *args, **kwargs: None)
        self.ui_accent = "#10BDF5"
        self.polygon = lambda *args, **kwargs: self.polygons.append(args)
        self.config = SimpleNamespace(window={"width": 1920, "height": 1080},
                                      colors={"background": "#000000", "text": "#FFFFFF"})


def draw(time_seconds, appear_seconds=None):
    view = RecordingView()
    draw_course_markers(view, [(500, 540), (900, 500)], 0, (120, 60), 1.0, time_seconds=time_seconds,
                        appear_seconds=appear_seconds)
    return view


class MarkerAnimationTests(unittest.TestCase):
    def test_current_ring_pulses_larger_at_the_peak(self):
        low = max(shape[3] for shape in draw(0).shapes if shape[0].startswith("pad_ring"))
        high = max(shape[3] for shape in draw(2.5).shapes if shape[0].startswith("pad_ring"))
        self.assertGreater(high, low * 1.05)

    def test_ring_gap_rotates_through_baked_frames(self):
        names = {next(shape[0] for shape in draw(t).shapes if shape[0].startswith("pad_ring_gap_"))
                 for t in (0, SPIN_SECONDS / 4 / 6, SPIN_SECONDS / 4 / 2)}
        self.assertEqual(len(names), 3)
        # 틈 간격(90도)만큼 돌면 같은 프레임으로 돌아온다.
        self.assertEqual(pad_gap_shape_name(0), pad_gap_shape_name(90))
        self.assertNotEqual(pad_gap_shape_name(0), pad_gap_shape_name(30))
        self.assertTrue(all(name in SHAPES for name in (pad_gap_shape_name(angle) for angle in range(0, 360, 7))))

    def test_current_pad_has_bloom_and_an_orbiting_light_spot(self):
        def glows(time):
            return [shape for shape in draw(time).shapes if shape[0] == "glow"]
        first, later = glows(0), glows(SPIN_SECONDS / 4)
        self.assertEqual(len(first), 2)
        self.assertNotEqual(first[1][1:3], later[1][1:3])
        self.assertEqual(first[0][1:3], later[0][1:3])

    def test_later_marker_pulses(self):
        def later_ring(time):
            return [shape for shape in draw(time).shapes if shape[0] == "ring"][0][3]
        self.assertNotEqual(later_ring(0), later_ring(2.5))

    def test_dash_flow_speed_follows_the_tick_speed(self):
        self.assertAlmostEqual(flow_speed_pixels((120, 60)), 2 * pi * 120 / SPIN_SECONDS)
        self.assertNotEqual(draw(0).polygons, draw(1).polygons)

    def test_appearance_grows_then_settles(self):
        def ring(appear):
            return [shape for shape in draw(0, appear).shapes if shape[0].startswith("pad_ring")]
        self.assertEqual(ring(0), [])
        self.assertTrue(ring(.1))
        self.assertAlmostEqual(ring(10)[0][3], ring(None)[0][3])


class ReachExitTests(unittest.TestCase):
    def exit_view(self, age, phase=0.0, number="01"):
        view = RecordingView()
        draw_reach_flash(view, (960, 540), (120, 60), age, 1.0, number=number, phase_seconds=phase)
        return view

    def test_arcs_spread_together_and_keep_the_gap_phase(self):
        early = [shape for shape in self.exit_view(.05).shapes if shape[0].startswith("pad_ring")]
        late = [shape for shape in self.exit_view(.5).shapes if shape[0].startswith("pad_ring")]
        self.assertEqual(len(early), 2)
        self.assertGreater(late[0][3], early[0][3])
        # 닿은 순간의 틈 위치를 유지하므로 그 시계의 프레임이다.
        # 바깥 호만 4분할로 돈다. 시작은 닿은 순간의 틈 위치이고, 안쪽 테두리는 끊기지 않은 원이다.
        phase = SPIN_SECONDS / 4 / 3
        start = [shape[0] for shape in self.exit_view(0, phase).shapes if shape[0].startswith("pad_ring")]
        self.assertEqual(start, [pad_gap_shape_name(phase / SPIN_SECONDS * 360), "pad_ring"])
        spun = [shape[0] for shape in self.exit_view(.5, phase).shapes if shape[0].startswith("pad_ring")]
        self.assertNotEqual(spun[0], start[0])
        self.assertEqual(spun[1], "pad_ring")

    def test_flag_lowers_and_ends_with_the_effect(self):
        early, middle = self.exit_view(.05), self.exit_view(.1)
        self.assertTrue(early.polygons)
        # 번호판은 올라가지 않고 지주와 함께 내려간다.
        top = lambda view: min(point[1] for polygon in view.polygons for point in polygon[0])
        self.assertGreater(top(middle), top(early))
        self.assertEqual(self.exit_view(.6).polygons, [])
        self.assertEqual(self.exit_view(REACH_FLASH_SECONDS).shapes, [])
        self.assertEqual(self.exit_view(.05, number="").polygons, [])


class EdgeAnchorTests(unittest.TestCase):
    def test_anchor_is_absent_inside_the_window(self):
        self.assertIsNone(edge_anchor((5, 5), 1920, 1080))

    def test_anchor_points_outward_and_clears_the_top_left_hud(self):
        self.assertEqual(edge_anchor((5000, 540), 1920, 1080), (1902, 540, (1, 0)))
        x, y, normal = edge_anchor((-5000, -300), 1920, 1080, keep_out=(350, 260))
        self.assertEqual(normal, (-1, 0))
        self.assertGreater(y, 260)


class OffscreenArrowTests(unittest.TestCase):
    def test_inside_points_have_no_arrow(self):
        self.assertIsNone(offscreen_arrow((960, 540), 1920, 1080, 72))

    def test_arrow_sits_on_the_margin_toward_the_point(self):
        (x, y), (ux, uy) = offscreen_arrow((5000, 540), 1920, 1080, 72)
        self.assertEqual((x, y), (1920 - 72, 540))
        self.assertEqual((ux, uy), (1, 0))
        (x, y), _ = offscreen_arrow((960, -4000), 1920, 1080, 72)
        self.assertAlmostEqual(x, 960)
        self.assertAlmostEqual(y, 72)
        (x, y), _ = offscreen_arrow((-3000, 3000), 1920, 1080, 72)
        self.assertTrue(abs(x - 72) < 1e-9 or abs(y - (1080 - 72)) < 1e-9)


if __name__ == "__main__":
    unittest.main()
