"""Grid 후보 비트셋의 출현 순서·셀 이동·64비트 경계와 교전 결과를 확인한다."""

import unittest
from unittest.mock import patch

import test_enemy_bvh as bvh_tests
import test_enemy_movement_batch as movement_tests

try:
    import numpy as np
    from numba import njit
    from ferrial_drive.combat.enemy_movement_batch import _build_spacing, _move, EnemyMovementBatch
    from ferrial_drive.combat.candidate_bits import allocate_candidates
except ImportError:
    np = None


if np is not None:
    move = njit(_move)


@unittest.skipIf(np is None, "NumPy·Numba가 필요하다.")
class GridCandidatesTests(unittest.TestCase):
    incremental = False
    hierarchical = False

    def test_movement_matches_order_across_cells_and_bit_words(self):
        for count in (1, 63, 64, 65, 127, 128, 129, 1000):
            bodies, _, _ = bvh_tests.EnemyBvhTests().make_bodies(count)
            heads = np.empty(1 << (count * 2 - 1).bit_length(), dtype=np.intp)
            links = np.empty(count, dtype=np.intp)
            if self.hierarchical:
                candidates, levels = allocate_candidates(count)
            else:
                candidates, levels = np.empty((count + 63) // 64, dtype=np.uint64), None
            cell_size = _build_spacing(bodies, heads, links)
            rng = np.random.default_rng(count)
            for turn in range(3):
                for index in range(count):
                    row = bodies[index]
                    if row["health"] <= 0:
                        continue
                    mx, my = rng.uniform(-40, 40, 2)
                    radius = row["radius"]
                    x = max(radius, min(100. - radius, row["x"] + mx))
                    y = max(radius, min(100. - radius, row["y"] + my))
                    x, y = bvh_tests.reference(bodies, index, x, y)
                    expected = (max(radius, min(100. - radius, x)), max(radius, min(100. - radius, y)))
                    move(bodies, heads, links, index, mx, my, 100., cell_size, candidates, self.incremental, levels)
                    self.assertEqual((row["x"], row["y"]), expected, (count, turn, index))
                    if self.hierarchical:
                        self.assertFalse(np.any(candidates))


class GridCandidatesCombatTests(movement_tests.EnemyMovementBatchTests):
    backend = "grid_cached"

    def setUp(self):
        env = patch.dict("os.environ", {"FDRIVE_ENEMY_BROADPHASE": self.backend})
        env.start()
        self.addCleanup(env.stop)
        super().setUp()


class GridIncrementalTests(GridCandidatesTests):
    incremental = True


class GridIncrementalCombatTests(GridCandidatesCombatTests):
    backend = "grid_incremental"


@unittest.skipIf(np is None, "NumPy·Numba가 필요하다.")
class GridHashCapacityTests(unittest.TestCase):
    def test_different_hash_collisions_preserve_sequential_movement(self):
        # 동일 순서의 적이 서로 다른 해시 충돌·버킷 이동을 거쳐도 모든 필드를 보존한다.
        original, _, _ = bvh_tests.EnemyBvhTests().make_bodies(1000)
        batches = [EnemyMovementBatch(1000, broadphase=mode) for mode in ("grid_cached", "grid_incremental")]
        states = [original.copy(), original.copy()]
        self.assertGreater(len(batches[1].heads), len(batches[0].heads))
        for batch, state in zip(batches, states):
            batch._build_spatial(state)
        rng = np.random.default_rng(20261127)
        for turn in range(3):
            for index in range(len(original)):
                if original[index]["health"] <= 0:
                    continue
                mx, my = rng.uniform(-40, 40, 2)
                for batch, state in zip(batches, states):
                    move(state, batch.heads, batch.links, index, mx, my, 100., batch.spatial_data[2],
                         batch.candidates, True)
            self.assertTrue(np.array_equal(states[0], states[1]), turn)
