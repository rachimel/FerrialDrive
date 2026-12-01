"""검 판정의 numpy AABB 사전 필터가 기존 표적 순회와 같은 결과를 내는지 검사한다."""

import random
import unittest
from unittest.mock import patch

from ferrial_drive.combat import sword_effects
from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.sword_effects import BladeTrajectory, SwordEffects, SwordTarget
from tests.automated.test_sword_effects import settings, step


def run_effects(hitbox_type, body_wind, targets, min_targets):
    """min_targets가 표적 수보다 크면 기존 루프, 작으면 벡터 필터 경로를 쓴다."""
    config = settings()
    config["body_wind"].update(enabled=body_wind, radius_pixels=90)
    trajectory = BladeTrajectory({"combo_01/e": [(0, Vec2(), Vec2(100, 0)), (1, Vec2(), Vec2(100, 100))]})
    effects = SwordEffects(trajectory, config, scale=1, project=lambda point: point, easing="linear",
                           hitbox_type=hitbox_type)
    log = []
    with patch.object(sword_effects, "VECTOR_FILTER_MIN_TARGETS", min_targets):
        for strike_id, (start, end) in enumerate(((0, .4), (.4, 1), (0, 1)), 1):
            effects.update(end - start, [step(start, end, strike_id)], 1, targets)
            log.append((list(effects.hits), dict(effects.hit_contacts), effects.last_collision_checks))
    return log


def random_targets(count, seed, spread=260):
    rng = random.Random(seed)
    return [SwordTarget(f"t{i}", Vec2(rng.uniform(-spread, spread), rng.uniform(-spread, spread)),
                        rng.uniform(2, 25)) for i in range(count)]


class VectorFilterTests(unittest.TestCase):
    def test_vector_path_matches_loop_for_all_hitboxes(self):
        for hitbox in ("capsule", "polygon"):
            for body_wind in (False, True):
                for seed, count in ((1, 300), (2, 700), (3, 40)):
                    targets = random_targets(count, seed)
                    with self.subTest(hitbox=hitbox, body_wind=body_wind, seed=seed):
                        reference = run_effects(hitbox, body_wind, targets, 10 ** 9)
                        vector = run_effects(hitbox, body_wind, targets, 1)
                        self.assertEqual(reference, vector)
                        self.assertTrue(any(entry[0] for entry in reference), "명중 없는 배치는 검사 의미가 없다")

    def test_small_target_list_uses_loop(self):
        self.assertFalse(sword_effects.TargetBoundsFilter(random_targets(5, 4)).vectorized)
        self.assertTrue(sword_effects.TargetBoundsFilter(random_targets(
            sword_effects.VECTOR_FILTER_MIN_TARGETS, 4)).vectorized)

    def test_non_sequence_targets_fall_back_to_loop(self):
        self.assertFalse(sword_effects.TargetBoundsFilter(iter(())).vectorized)

    def test_candidates_keep_original_order(self):
        targets = random_targets(200, 5)
        candidates = sword_effects.TargetBoundsFilter(targets).candidates(((-50, -50, 80, 80),))
        indices = [targets.index(t) for t in candidates]
        self.assertEqual(indices, sorted(indices))
        for target in targets:
            x, y = target.center_xy
            inside = not (x + target.radius_pixels < -50 or y + target.radius_pixels < -50
                          or x - target.radius_pixels > 80 or y - target.radius_pixels > 80)
            self.assertEqual(inside, target in candidates)


if __name__ == "__main__":
    unittest.main()
