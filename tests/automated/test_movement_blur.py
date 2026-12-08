"""대시·부스트 속도에 비례하는 플레이어 방향 블러의 켜짐 조건, 방향과 길이를 검사한다."""

from dataclasses import replace
from math import hypot
from pathlib import Path
import unittest
from unittest.mock import Mock

from ferrial_drive.combat.movement_application import MovementApplication

CONFIG = Path(__file__).resolve().parents[2] / "samples/sword_movement/movement_config.json"


def make_program():
    program = MovementApplication(CONFIG, demo=True)
    program.renderer = Mock()
    program.renderer.directional_blur.return_value = "filter"
    program.player_world_bounds = lambda: (0, 0, 100, 200)
    program.paused = False
    set_motion_blur(program, True)
    return program


def set_motion_blur(program, enabled):
    program.game_settings = replace(program.game_settings,
                                    effects=replace(program.game_settings.effects, motion_blur=enabled))


class MovementBlurTests(unittest.TestCase):
    def blur(self, program, speed_mps, direction=(1.0, 0.0)):
        program.controller.speed_mps = speed_mps
        program.movement_blur_direction = direction
        return program.movement_stretch_filter()

    def test_off_below_threshold_and_when_idle_or_disabled(self):
        program = make_program()
        settings = program.config["upper_lower"]["movement_motion_blur"]
        self.assertIsNone(self.blur(program, settings["min_speed_mps"]))
        self.assertIsNone(self.blur(program, 300, (0.0, 0.0)))
        set_motion_blur(program, False)
        self.assertIsNone(self.blur(program, 300))
        set_motion_blur(program, True)
        program.paused = True
        self.assertIsNone(self.blur(program, 300))

    def test_dash_is_weaker_than_boost_and_smear_trails_behind_motion(self):
        program = make_program()
        settings = program.config["upper_lower"]["movement_motion_blur"]
        dash_speed = program.controller.settings.dash_speed_mps
        boost_speed = program.controller.settings.boost_start_speed_mps
        lengths = []
        for speed in (dash_speed, boost_speed):
            program.renderer.directional_blur.reset_mock()
            self.assertEqual(self.blur(program, speed), "filter")
            _, displacement, strength, samples = program.renderer.directional_blur.call_args.args
            self.assertLess(displacement[0], 0)  # 오른쪽으로 진행하면 왼쪽(뒤)으로 끌린다.
            self.assertEqual(displacement[1], 0)
            self.assertEqual((strength, samples), (settings["strength"], settings["samples"]))
            lengths.append(hypot(*displacement))
        self.assertGreater(lengths[0], 0)
        self.assertLess(lengths[0], lengths[1])
        self.assertAlmostEqual(lengths[1], settings["max_length_pixels"] * program.camera.zoom)

    def test_blur_area_grows_by_smear_length_so_tail_is_not_clipped(self):
        program = make_program()
        self.blur(program, 300)
        bounds, displacement = program.renderer.directional_blur.call_args.args[:2]
        length = hypot(*displacement)
        self.assertAlmostEqual(bounds.width - 100 * program.camera.zoom, 2 * length)
        self.assertAlmostEqual(bounds.height - 200 * program.camera.zoom, 2 * length)


if __name__ == "__main__":
    unittest.main()
