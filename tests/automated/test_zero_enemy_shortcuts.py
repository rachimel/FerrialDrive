"""적이 사라진 교전에서도 HUD 경계와 잔여 갱신을 보존한다."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from ferrial_drive.combat.movement_application import MovementApplication


class ZeroEnemyShortcutTests(unittest.TestCase):
    def test_player_bounds_follow_position_and_new_clip(self):
        app = MovementApplication.__new__(MovementApplication)
        app.controller = SimpleNamespace(position_m=(10, 20), state="idle")
        app.projection = SimpleNamespace(project=lambda position: position)
        app.mesh_data = object()
        app.current_weapon_motion = lambda: None
        app.playback = SimpleNamespace(clip_name="idle")
        app.combat = None
        app.break_assault = None
        app.attack_resources = {}
        app.style = {"sprite_scale": 2, "atlas_pixel_scale": 1}
        app._clip_bounds_cache = None
        frames = (SimpleNamespace(pivot=(3, 7), rect=(0, 0, 12, 20)),)
        resource = SimpleNamespace(clips={"idle": SimpleNamespace(frames=frames)})
        app.clip_resources = {"idle": resource}

        self.assertEqual(app.player_world_bounds(), (4, -6, 24, 40))
        app.controller.position_m = (30, 40)
        self.assertEqual(app.player_world_bounds(), (24, 14, 24, 40))
        resource.clips["idle"].frames = (SimpleNamespace(pivot=(5, 10), rect=(0, 0, 20, 30)),)
        self.assertEqual(app.player_world_bounds(), (20, 0, 40, 60))

    def test_inactive_ground_effect_skips_pose_but_advances_state(self):
        app = MovementApplication.__new__(MovementApplication)
        app.combat = None
        app.current_weapon_motion = lambda: None
        app.playback = SimpleNamespace(clip_name="idle")
        app.controller = SimpleNamespace(state="idle", boost_remaining_seconds=0)
        app.keys = set()
        app.ground_effects = SimpleNamespace(particles=[], update=Mock())
        app.config = {"ground_effects": {"material": "metal"}}
        app.projection = SimpleNamespace(project=Mock(side_effect=AssertionError("불필요한 투영")))
        app.update_ground_effects(.02, (0, 0))
        self.assertIsNone(app.effect_mode)
        self.assertEqual(app.ground_effects.update.call_args.kwargs["active"], False)
        self.assertEqual(app.ground_effects.update.call_args.args, (.02,))


if __name__ == "__main__":
    unittest.main()
