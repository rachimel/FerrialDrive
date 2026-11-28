"""BVH의 순차 밀어내기를 전수 검사와 대조하고 단일/병렬 경계를 검증한다."""

import unittest

try:
    import numpy as np
    from numba import get_num_threads, njit, set_num_threads
    from ferrial_drive.combat.enemy_bvh import BVH_LEAF_SIZE, build_bvh, build_bvh_parallel
    from ferrial_drive.combat.enemy_movement_batch import _move_bvh, _separate_bvh, EnemyMovementBatch
    from ferrial_drive.combat.enemy_steering import movement_length
    from ferrial_drive.combat.enemy_storage import EnemyRecord
except ImportError:
    np = None


if np is not None:
    separate = njit(_separate_bvh)
    move = njit(_move_bvh)

    @njit
    def reference(bodies, index, x, y):
        radius = bodies[index].radius
        for other in range(len(bodies)):
            target = bodies[other]
            if other == index or target.health <= 0:
                continue
            minimum = radius + target.radius
            dx, dy = x - target.x, y - target.y
            if abs(dx) < minimum and abs(dy) < minimum:
                distance = movement_length(dx, dy)
                if distance < minimum:
                    if distance > 1e-9:
                        inverse = 1 / distance
                        dx, dy = dx * inverse, dy * inverse
                    else:
                        dx, dy = 1., 0.
                    x, y = target.x + dx * minimum, target.y + dy * minimum
        return x, y


@unittest.skipIf(np is None, "NumPy·Numba가 필요하다.")
class EnemyBvhTests(unittest.TestCase):
    def make_bodies(self, count, seed=815):
        rng = np.random.default_rng(seed)
        bodies = np.ctypeslib.as_array((EnemyRecord * count)())
        bodies["x"] = rng.uniform(1, 30, count)
        bodies["y"] = rng.uniform(1, 30, count)
        bodies["radius"] = rng.choice([.2, 1.5, 2.5, 2.8, 5.], count)
        bodies["health"] = rng.choice([0, 180], count)
        base = 1 << (max(1, (count + BVH_LEAF_SIZE - 1) // BVH_LEAF_SIZE) - 1).bit_length()
        bounds = np.zeros((5, base * 2 + count))
        build_bvh(bodies, bounds, base)
        return bodies, bounds, base

    def test_chain_enters_new_subtrees_in_original_order(self):
        bodies, bounds, base = self.make_bodies(24)
        bodies["health"], bodies["radius"], bodies["y"] = 180, 2., 0.
        bodies["x"] = np.arange(24) * 3.
        build_bvh(bodies, bounds, base)
        self.assertEqual(separate(bodies, bounds, base, 0, 3., 0.), reference(bodies, 0, 3., 0.))

    def test_dense_movement_refits_each_body_and_matches_exactly(self):
        for count in (1, 17, 64, 1000):
            bodies, bounds, base = self.make_bodies(count)
            rng = np.random.default_rng(count)
            for turn in range(3):
                for index in range(count):
                    if bodies[index]["health"] <= 0:
                        continue
                    mx, my = rng.uniform(-8, 8, 2)
                    row = bodies[index]
                    radius = row["radius"]
                    x = max(radius, min(100. - radius, row["x"] + mx))
                    y = max(radius, min(100. - radius, row["y"] + my))
                    x, y = reference(bodies, index, x, y)
                    expected = (max(radius, min(100. - radius, x)), max(radius, min(100. - radius, y)))
                    move(bodies, (bounds, base), index, mx, my, 100.)
                    self.assertEqual((row["x"], row["y"]), expected, (count, turn, index))

    def test_touching_adjacent_floats_and_dead_body_rebuild(self):
        bodies, bounds, base = self.make_bodies(17)
        bodies["radius"], bodies["health"], bodies["y"] = 2., 180, 0.
        bodies["x"] = np.arange(17) * 4.
        for x in (0., np.nextafter(0., -np.inf), np.nextafter(0., np.inf),
                  4., np.nextafter(4., -np.inf), np.nextafter(4., np.inf)):
            build_bvh(bodies, bounds, base)
            self.assertEqual(separate(bodies, bounds, base, 0, x, 0.), reference(bodies, 0, x, 0.))
        bodies["health"][1:8] = 0
        bodies["x"][8] = 1.
        bodies["radius"][8] = 7.
        build_bvh(bodies, bounds, base)
        self.assertEqual(separate(bodies, bounds, base, 0, 0., 0.), reference(bodies, 0, 0., 0.))

    def test_parallel_build_matches_serial_for_empty_and_partial_trees(self):
        previous = get_num_threads()
        try:
            for threads in (1, min(4, previous)):
                set_num_threads(threads)
                for count in (0, 1, 17, 1000, 4097):
                    bodies, bounds, base = self.make_bodies(count)
                    other = np.zeros_like(bounds)
                    build_bvh_parallel(bodies, other, base)
                    np.testing.assert_array_equal(bounds[:, 1:], other[:, 1:])
        finally:
            set_num_threads(previous)

    def test_parallel_threshold_preserves_caller_thread_count(self):
        bodies, bounds, base = self.make_bodies(16384)
        batch = EnemyMovementBatch(16384, broadphase="bvh")
        previous = get_num_threads()
        batch._build_spatial(bodies)
        self.assertEqual(get_num_threads(), previous)
        np.testing.assert_array_equal(batch.bounds[[0, 1, 2, 3, 4], 1:base * 2],
                                      bounds[[0, 1, 2, 3, 4], 1:base * 2])
