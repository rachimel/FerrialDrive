"""Quadtree의 경계 이동·겹침 순서와 세 공간 탐색 경로의 전투 결과를 대조한다."""

import unittest
from unittest.mock import patch

import test_enemy_bvh as bvh_tests
import test_enemy_movement_batch as movement_tests

try:
    import numpy as np
    from numba import njit
    from ferrial_drive.combat.enemy_quadtree import (
        allocate_quadtree, build_quadtree, move_quadtree, separate_quadtree,
    )
except ImportError:
    np = None


if np is not None:
    move = njit(move_quadtree)
    separate = njit(separate_quadtree)


@unittest.skipIf(np is None, "NumPy·Numba가 필요하다.")
class EnemyQuadtreeTests(unittest.TestCase):
    def test_dense_movement_crosses_quadrants_and_matches_original_order(self):
        for count in (0, 1, 17, 64, 1000):
            bodies, _, _ = bvh_tests.EnemyBvhTests().make_bodies(count)
            data = allocate_quadtree(count)
            build_quadtree(bodies, data)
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
                    move(bodies, data, index, mx, my, 100.)
                    self.assertEqual((row["x"], row["y"]), expected, (count, turn, index))

    def test_coincident_centers_capacity_touching_and_rebuild(self):
        bodies, _, _ = bvh_tests.EnemyBvhTests().make_bodies(1000)
        bodies["x"], bodies["y"], bodies["health"], bodies["radius"] = 5., 5., 180., 2.
        data = allocate_quadtree(len(bodies))
        used = build_quadtree(bodies, data)
        self.assertLessEqual(used, data[0].shape[1])
        for x in (5., 9., np.nextafter(9., -np.inf), np.nextafter(9., np.inf)):
            self.assertEqual(separate(bodies, data, 0, x, 5.), bvh_tests.reference(bodies, 0, x, 5.))
        bodies["health"][1:900] = 0
        bodies["radius"][950] = 7.
        bodies["x"][950] = 3.
        build_quadtree(bodies, data)
        self.assertEqual(separate(bodies, data, 0, 5., 5.), bvh_tests.reference(bodies, 0, 5., 5.))


class QuadtreeCombatTests(movement_tests.EnemyMovementBatchTests):
    def setUp(self):
        env = patch.dict("os.environ", {"FDRIVE_ENEMY_BROADPHASE": "quadtree"})
        env.start()
        self.addCleanup(env.stop)
        super().setUp()


class BvhCombatTests(movement_tests.EnemyMovementBatchTests):
    def setUp(self):
        env = patch.dict("os.environ", {"FDRIVE_ENEMY_BROADPHASE": "bvh"})
        env.start()
        self.addCleanup(env.stop)
        super().setUp()
