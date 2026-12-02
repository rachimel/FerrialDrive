"""훈련 코스 마커의 화면 밖 방향 화살표 위치와 패널 탐사 경로를 확인한다."""

import unittest
from types import SimpleNamespace

from ferrial_drive.ui.course_marker import draw_course_markers, draw_reach_flash, offscreen_arrow
from ferrial_drive.ui.panel_probe import PanelProbeRenderer


class PanelProbeTests(unittest.TestCase):
    def test_course_markers_draw_through_the_panel_probe(self):
        # 일시정지 중에는 같은 UI 경로를 패널 탐사 렌더러로 한 번 더 지난다.
        source = SimpleNamespace(draw_transform=lambda: ((1, 1), (0, 0, 1920, 1080), (1920, 1080), None),
                                 text_size=lambda *args: (40, 20))
        view = SimpleNamespace(renderer=PanelProbeRenderer(source), ui_accent="#10BDF5",
                               polygon=lambda *args, **kwargs: None,
                               config=SimpleNamespace(window={"width": 1920, "height": 1080}))
        draw_course_markers(view, [(5000, 540), (900, 500)], 0, (120, 60), 1.0, 1.0, distance_m=42)
        draw_reach_flash(view, (960, 540), (120, 60), .1, 1.0)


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
