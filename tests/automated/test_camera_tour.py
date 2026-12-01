"""훈련 목표를 비추는 카메라 경로의 시간·위치를 확인한다."""

import unittest

from ferrial_drive.level.camera_tour import (CameraTour, TOUR_DWELL_SECONDS, TOUR_PAN_SECONDS,
                                             TOUR_RETURN_SECONDS, tour_seconds)


class CameraTourTests(unittest.TestCase):
    def test_visits_each_point_in_order_and_returns(self):
        tour = CameraTour((0, 0), [(100, 0), (100, 50)])
        self.assertAlmostEqual(tour.duration_seconds, 2 * (TOUR_PAN_SECONDS + TOUR_DWELL_SECONDS) + TOUR_RETURN_SECONDS)
        self.assertEqual(tour.position, (0, 0))
        self.assertEqual(tour.update(TOUR_PAN_SECONDS + TOUR_DWELL_SECONDS / 2), (100, 0))
        middle = tour.update(TOUR_DWELL_SECONDS / 2 + TOUR_PAN_SECONDS / 2)
        self.assertEqual(middle[0], 100)
        self.assertTrue(0 < middle[1] < 50)
        tour.update(TOUR_PAN_SECONDS / 2 + TOUR_DWELL_SECONDS / 2)
        self.assertEqual(tour.position, (100, 50))
        self.assertFalse(tour.finished)
        self.assertEqual(tour.update(10), (0, 0))
        self.assertTrue(tour.finished)

    def test_invalid_input_is_rejected(self):
        self.assertEqual(tour_seconds(0), 0)
        for start, points in (((0, 0), []), ((0, float("nan")), [(1, 1)])):
            with self.subTest(points=points), self.assertRaises(ValueError):
                CameraTour(start, points)
        with self.assertRaises(ValueError):
            CameraTour((0, 0), [(1, 1)]).update(-1)


if __name__ == "__main__":
    unittest.main()
