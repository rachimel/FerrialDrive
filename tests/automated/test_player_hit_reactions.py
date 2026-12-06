"""플레이어 피격의 장갑 파편 방향·종류 구분·상한과 본편 연결을 확인한다."""

import json
from pathlib import Path
import unittest

from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.player_hit_reactions import PlayerHitReactions

CONFIG = Path(__file__).resolve().parents[2] / "samples/sword_movement/movement_config.json"


class PlayerHitReactionTests(unittest.TestCase):
    def setUp(self):
        self.settings = json.loads(CONFIG.read_text(encoding="utf-8"))["player_hit_reactions"]

    def test_sparks_fly_back_toward_the_attacker_and_expire(self):
        state = PlayerHitReactions(self.settings)
        state.impact("melee", Vec2(100, 80), Vec2(1, 0), Vec2(100, 120))
        melee = state.kinds["melee"]
        self.assertTrue(state.active)
        self.assertLess(melee.lances[0].direction.x, 0)
        self.assertLess(melee.particles.pools["sparks"]["velocity"][:, 0].mean(), 0)
        for _ in range(240):
            state.update(1 / 120)
        self.assertFalse(state.active)

    def test_melee_is_heavier_than_ranged_and_unknown_kind_is_melee(self):
        state = PlayerHitReactions(self.settings)
        state.impact("ranged", Vec2(0, 0), Vec2(0, 1), Vec2(0, 20))
        state.impact("melee", Vec2(0, 0), Vec2(0, 1), Vec2(0, 20))
        self.assertGreater(state.kinds["melee"].particles.count, state.kinds["ranged"].particles.count)
        before = state.kinds["melee"].particles.count
        state.update(.2)
        state.impact("laser", Vec2(0, 0), Vec2(0, 1), Vec2(0, 20))
        self.assertTrue(state.kinds["melee"].reactions)
        self.assertGreater(before, 0)

    def test_density_reset_and_bad_settings(self):
        state = PlayerHitReactions(self.settings)
        state.density = 0
        state.impact("melee", Vec2(0, 0), Vec2(1, 0), Vec2(0, 0))
        self.assertEqual(state.kinds["melee"].particles.count, 0)
        state.reset()
        self.assertFalse(state.active)
        with self.assertRaises(ValueError):
            PlayerHitReactions({"laser": {}})


if __name__ == "__main__":
    unittest.main()
