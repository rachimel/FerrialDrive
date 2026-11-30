from math import hypot
from pathlib import Path
from types import SimpleNamespace
import unittest

from ferrial_drive.combat.locomotion import LocomotionController, LocomotionSettings
from ferrial_drive.combat.movement_application import MovementApplication
from ferrial_drive.combat.training_ground import GroundProjection
from ferrial_drive.level.combat_stage import CombatStage

ROOT = Path(__file__).resolve().parents[2]
MAP = ROOT / "game/tutorial_map.json"
CONFIG = ROOT / "samples/sword_movement/movement_config.json"


class LocomotionWithoutMapTest(unittest.TestCase):
    def test_default_controller_keeps_center_spawn_and_square_bounds(self):
        controller = LocomotionController(LocomotionSettings())
        self.assertEqual(controller.position_m, (500, 500))
        controller.move_action((5000, -5000), 1)
        self.assertEqual(controller.position_m, (997.5, 2.5))

    def test_default_application_has_no_stage(self):
        application = MovementApplication(CONFIG, demo=True, mute=True)
        self.assertIsNone(application.stage)
        self.assertIsNone(application.controller.constraint)
        self.assertEqual(application.controller.position_m, (500, 500))


class MapApplicationTest(unittest.TestCase):
    def setUp(self):
        self.application = MovementApplication(CONFIG, demo=True, mute=True, map_path=MAP)
        self.controller, self.stage = self.application.controller, self.application.stage
        self.stage.controller = self.controller
        self.radius = self.controller.settings.radius_m

    def test_spawn_and_reset_use_the_map_start(self):
        self.assertEqual(self.controller.position_m, self.stage.player_start)
        self.controller.move_action((200, 149), 1)
        self.controller.reset()
        self.assertEqual(self.controller.position_m, self.stage.player_start)

    def test_fixed_path_actions_cannot_cross_walls_or_closed_gates(self):
        """돌진 공격·필살기·Break Assault는 `move_action`으로 절대 위치를 지정한다."""
        start = self.controller.position_m
        self.controller.move_action((start[0] + 900, start[1]), .1)
        gate_left = self.stage.collision.gate_rects["gate_start"][0]
        self.assertAlmostEqual(self.controller.position_m[0], gate_left - self.radius, places=6)
        self.controller.move_action((self.controller.position_m[0], -900), .1)
        self.assertIsNotNone(self.stage.layout.zone_at(self.controller.position_m))

    def test_walking_input_slides_along_the_wall(self):
        top = min(y for zone in self.stage.layout.zones if zone.surface_id == "start" for _, y in zone.polygon)
        self.controller.move_action((self.controller.position_m[0], top), .1)
        before = self.controller.position_m
        for _ in range(60):
            self.controller.update(1 / 60, (.7071, -.7071), (1, 0), dash=True)
        self.assertGreater(self.controller.position_m[0], before[0] + 10)
        self.assertAlmostEqual(self.controller.position_m[1], top + self.radius, places=6)

    def test_gate_toggle_opens_over_time_and_reset_closes_it(self):
        self.assertTrue(self.stage.toggle_gate(0))
        for _ in range(60):
            self.stage.update(1 / 60)
        self.assertTrue(self.stage.collision.is_open("gate_start"))
        self.stage.reset()
        self.assertFalse(self.stage.collision.is_open("gate_start"))
        self.assertFalse(self.stage.gate_motion.is_opening("gate_start"))
        self.assertFalse(self.stage.toggle_gate(9))

    def test_minimap_panel_scales_once_per_hud(self):
        hud = SimpleNamespace(view=SimpleNamespace(layout={"minimap": [20, 20, 240, 160]}),
                              config=SimpleNamespace(data={"v2": {"map_walls": []}}), map_fit=None)
        scale = self.stage.layout.minimap_scale
        for _ in range(2):
            self.stage.bind_minimap(hud)
            self.assertEqual(hud.view.layout["minimap"], [20, 20, 240 * scale, 160 * scale])
        self.assertEqual(hud.map_fit.panel_size, (240 * scale, 160 * scale))

    def test_minimap_uses_the_whole_map_and_drops_opening_gate_lines(self):
        hud = SimpleNamespace(view=SimpleNamespace(layout={"minimap": [20, 20, 240, 160]}),
                              config=SimpleNamespace(data={"v2": {"map_walls": []}}), map_fit=None)
        self.stage.bind_minimap(hud)
        closed = len(hud.config.data["v2"]["map_walls"])
        self.stage.toggle_gate(0)
        self.assertEqual(len(hud.config.data["v2"]["map_walls"]), closed - 1)
        for corner in ((0, 0), self.stage.layout.size_m):
            self.assertTrue(all(0 <= value <= 1 for value in hud.map_fit.point(corner)))

    def test_ground_color_comes_from_the_metal_floor(self):
        projection = GroundProjection(25.6, .3209)
        self.stage.projection = projection
        self.stage.check_projection(projection)
        floor = self.stage.color_at(projection.project(self.stage.player_start), blend=1)
        self.assertEqual(floor, self.stage.layout.materials["deck_end"].fallback_color.upper())
        self.assertEqual(self.stage.color_at(projection.project(self.stage.player_start), blend=0), "#FFFFFF")
        with self.assertRaises(ValueError):
            self.stage.check_projection(GroundProjection(25.6, .5))


if __name__ == "__main__":
    unittest.main()
