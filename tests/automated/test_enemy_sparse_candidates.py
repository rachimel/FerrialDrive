"""희소 후보 워드의 순서·경계·반복 재사용과 충돌 결과를 확인한다."""

import unittest

import test_enemy_grid_candidates as grid_tests

try:
    import numpy as np
    from numba import njit
    from ferrial_drive.combat.candidate_bits import (
        add_candidate, allocate_candidates, consume_candidate, first_set_bit, first_word,
    )
except ImportError:
    np = None


if np is not None:
    add = njit(add_candidate)

    @njit
    def pop(words, levels):
        slot = first_word(words, levels)
        word = words[slot]
        index = slot * 64 + first_set_bit(word)
        consume_candidate(words, levels, slot, word)
        return index


@unittest.skipIf(np is None, "NumPy·Numba가 필요하다.")
class CandidateBitsTests(unittest.TestCase):
    def test_order_boundaries_duplicates_and_reuse_without_clear(self):
        for count in (0, 1, 63, 64, 65, 1000, 4096, 4097, 262144, 262145):
            words, levels = allocate_candidates(count)
            rng = np.random.default_rng(count)
            for cycle in range(5):
                values = set()
                if count:
                    indices = [0, count - 1, *rng.integers(0, count, 150).tolist()]
                    for index in indices * 2:
                        add(words, levels, index)
                        values.add(index)
                found = []
                while words[levels[-1]]:
                    found.append(pop(words, levels))
                self.assertEqual(found, sorted(values), (count, cycle))
                self.assertFalse(np.any(words))

    def test_insertion_during_consumption_reactivates_parent_levels(self):
        words, levels = allocate_candidates(262145)
        pending = {64, 4096, 262144}
        for index in pending:
            add(words, levels, index)
        for index in (65, 127, 63, 4097, 262143, 0, 262144):
            first = min(pending)
            self.assertEqual(pop(words, levels), first)
            pending.remove(first)
            add(words, levels, index)
            pending.add(index)
        while pending:
            first = min(pending)
            self.assertEqual(pop(words, levels), first)
            pending.remove(first)
        self.assertFalse(np.any(words))


class SparseGridTests(grid_tests.GridCandidatesTests):
    incremental = True
    hierarchical = True

    def test_collision_uses_three_levels_above_4096_bodies(self):
        from ferrial_drive.combat.enemy_movement_batch import EnemyMovementBatch
        bodies, _, _ = grid_tests.bvh_tests.EnemyBvhTests().make_bodies(4097)
        bodies["health"][[0, 4095, 4096]] = 180
        batch = EnemyMovementBatch(len(bodies), broadphase="grid_sparse")
        batch._build_spatial(bodies)
        rng = np.random.default_rng(762)
        for index in [0, 4095, 4096, *rng.integers(0, len(bodies), 40).tolist()]:
            row = bodies[index]
            if row["health"] <= 0:
                continue
            mx, my = rng.uniform(-40, 40, 2)
            radius = row["radius"]
            x = max(radius, min(100. - radius, row["x"] + mx))
            y = max(radius, min(100. - radius, row["y"] + my))
            x, y = grid_tests.bvh_tests.reference(bodies, index, x, y)
            expected = (max(radius, min(100. - radius, x)), max(radius, min(100. - radius, y)))
            grid_tests.move(bodies, batch.heads, batch.links, index, mx, my, 100.,
                            batch.spatial_data[2], batch.candidates, True, batch.candidate_levels)
            self.assertEqual((row["x"], row["y"]), expected)
            self.assertFalse(np.any(batch.candidates))


class SparseGridCombatTests(grid_tests.GridCandidatesCombatTests):
    backend = "grid_sparse"
