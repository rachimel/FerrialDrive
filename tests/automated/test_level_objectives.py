"""튜토리얼 맵의 순차 목표 데이터와 진행."""

from pathlib import Path
import unittest

from ferrial_drive.level.collision import MapCollision
from ferrial_drive.level.layout import load_layout
from ferrial_drive.level.objectives import Objective, ObjectiveTracker, load_objectives
from ferrial_drive.ui.objective_panel import panel_rect

ROOT = Path(__file__).resolve().parents[2]
MAP_PATH = ROOT / "game/tutorial_map.json"
OBJECTIVE_PATH = ROOT / "game/tutorial_map_objectives.json"


class ObjectiveTest(unittest.TestCase):
    def setUp(self):
        self.tracker = load_objectives(OBJECTIVE_PATH, MAP_PATH)
        self.layout = load_layout(MAP_PATH)

    @staticmethod
    def center(objective):
        left, top, right, bottom = objective.area
        return (left + right) / 2, (top + bottom) / 2

    def test_distance_is_to_nearest_point_of_area(self):
        objective = Objective("a", "a", (10, 10, 20, 20))
        self.assertEqual(objective.distance_m((15, 15)), 0)
        self.assertAlmostEqual(objective.distance_m((7, 6)), 5)

    def test_areas_are_on_the_floor(self):
        for objective in self.tracker.objectives:
            self.assertIsNotNone(self.layout.zone_at(self.center(objective)), objective.objective_id)

    def test_advances_in_order_and_resets(self):
        last = self.center(self.tracker.objectives[-1])
        self.assertFalse(self.tracker.update(last))
        for objective in self.tracker.objectives:
            self.assertIs(self.tracker.current, objective)
            self.assertTrue(self.tracker.update(self.center(objective)))
        self.assertIsNone(self.tracker.current)
        self.assertFalse(self.tracker.update(last))
        self.tracker.reset()
        self.assertIs(self.tracker.current, self.tracker.objectives[0])

    def test_first_objective_requires_passing_the_start_gate(self):
        # 닫힌 문 앞에서는 첫 목표가 끝나지 않는다.
        collision = MapCollision(self.layout)
        y = self.center(self.tracker.objectives[0])[1]
        stopped = collision.move(self.layout.player_start, (self.layout.player_start[0] + 500, y), 2.5)
        self.assertGreater(self.tracker.objectives[0].distance_m(stopped), 0)

    def test_empty_objectives_stay_complete(self):
        self.assertIsNone(ObjectiveTracker((), "완료").current)

    def test_panel_sits_below_the_scaled_minimap(self):
        rect = panel_rect((20, 20, 300, 200), 0.9)
        self.assertEqual(rect.x, 20)
        self.assertGreater(rect.y, 20 + 200 * 0.9)


if __name__ == "__main__":
    unittest.main()
