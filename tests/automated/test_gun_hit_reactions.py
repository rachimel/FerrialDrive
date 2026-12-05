"""총 명중 반응의 점멸 간격·튕김 방향·감쇠·상한과 설정 연결을 확인한다."""

import json
from pathlib import Path
import unittest

from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.gun_hit_reactions import DEFAULTS, MAX_LANCES, MAX_REACTIONS, GunHitReactions

CONFIG = Path(__file__).resolve().parents[2] / "samples/sword_movement/movement_config.json"


def shoot(state, target="m1", direction=Vec2(1, 0), **options):
    state.impact(target, Vec2(100, 80), direction, Vec2(100, 120), **options)


class GunHitReactionTests(unittest.TestCase):
    def test_hit_flashes_jolts_along_bullet_and_expires(self):
        state = GunHitReactions()
        shoot(state, direction=Vec2(0, -1))
        reaction = state.reactions["m1"]
        self.assertEqual(state.flash_level(reaction), 1)
        offset = state.offset(reaction)
        self.assertAlmostEqual(offset.x, 0)
        self.assertAlmostEqual(offset.y, -DEFAULTS["jolt_pixels"])
        self.assertTrue(state.lances)
        self.assertGreater(state.particles.count, 0)
        for _ in range(240):
            state.update(1 / 120)
        self.assertFalse(state.active)

    def test_sustained_fire_blinks_and_limits_strength_and_bursts(self):
        state = GunHitReactions()
        levels = []
        for _ in range(30):
            shoot(state)
            reaction = state.reactions["m1"]
            # 맞은 직후가 아니라 다음 탄 직전의 점멸을 본다.
            state.update(1 / 15)
            levels.append(state.flash_level(reaction))
            self.assertLessEqual(reaction.strength, DEFAULTS["max_strength"])
        self.assertTrue(any(level > 0 for level in levels))
        self.assertTrue(any(level == 0 for level in levels))
        before = len(state.lances)
        shoot(state)
        shoot(state)
        # 같은 순간의 산탄은 파편 묶음을 한 번만 낸다.
        self.assertLessEqual(len(state.lances) - before, 1)

    def test_counts_are_bounded_and_zero_density_keeps_body_reaction(self):
        state = GunHitReactions()
        state.density = 0
        for index in range(MAX_REACTIONS + 20):
            shoot(state, target=index)
        self.assertEqual(len(state.reactions), MAX_REACTIONS)
        self.assertNotIn(0, state.reactions)
        self.assertEqual(len(state.lances), MAX_LANCES)
        self.assertEqual(state.particles.count, 0)
        state.reset()
        self.assertFalse(state.active)

    def test_shared_config_matches_defaults_and_rejects_bad_values(self):
        block = json.loads(CONFIG.read_text(encoding="utf-8"))["gun_hit_reactions"]
        self.assertEqual(GunHitReactions(block).style, GunHitReactions().style)
        for settings in ({"unknown": 1}, {"flash_seconds": 0}, {"spray": {"spark_count": -1}}):
            with self.assertRaises(ValueError):
                GunHitReactions(settings)
        with self.assertRaises(ValueError):
            GunHitReactions().update(-1)


if __name__ == "__main__":
    unittest.main()
