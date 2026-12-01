"""훈련 코스 마커의 화면 밖 방향 화살표 위치를 확인한다."""

import unittest

from ferrial_drive.ui.course_marker import offscreen_arrow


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
