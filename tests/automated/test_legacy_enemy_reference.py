"""테스트 전용 기준 구현이 런타임 Python 경로(삭제 직전)와 같은 동작인지 확인한다."""

from copy import deepcopy
import unittest
from unittest.mock import patch

from ferrial_drive.combat import enemy_encounter
from ferrial_drive.combat.enemy_encounter import EnemyEncounter
from ferrial_drive.combat.geometry import Vec2
from tests.automated.legacy_enemy_encounter import LegacyEnemyEncounter
from tests.automated.test_enemy_movement_batch import assert_same_world, run_mixed_combat, settings


class LegacyReferenceTests(unittest.TestCase):
    def make_pair(self, count):
        config = settings(count)
        with patch.object(enemy_encounter, "_movement_batch", return_value=None):
            runtime = EnemyEncounter(deepcopy(config), map_size_m=1000, player_radius_m=2.5)
        self.assertIsNone(runtime.movement_batch)
        return LegacyEnemyEncounter(deepcopy(config), map_size_m=1000, player_radius_m=2.5), runtime

    def test_mixed_combat_matches_runtime_python_path_every_tick(self):
        for count in (1, 3, 7, 64):
            with self.subTest(count=count):
                run_mixed_combat(self, self.make_pair(count), 100)

    def test_reactions_carry_and_limit_match_runtime_python_path(self):
        worlds = self.make_pair(24)
        for world in worlds:
            world.knock_back("crowd0001", Vec2(1, 0), source="sword")
            world.carry("crowd0003", Vec2(2000, -30))
            world.damage_enemy("crowd0002", 10000)
            world.advance_reactions(.05)
        assert_same_world(self, worlds)
        limits = [world.advance_limit_m(Vec2(480, 500), Vec2(1, 0), lane_margin_m=2.5, stop_gap_m=1)
                  for world in worlds]
        self.assertEqual(limits[0], limits[1])
        self.assertEqual(worlds[0].melee_cues(), worlds[1].melee_cues())
        self.assertEqual(worlds[0].retire_defeated(), worlds[1].retire_defeated())


if __name__ == "__main__":
    unittest.main()
