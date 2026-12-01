"""Grid 후보 비트셋의 출현 순서·셀 이동·64비트 경계를 전수 밀어내기와 대조한다."""

import unittest

try:
    import numpy as np
    from numba import njit
    from ferrial_drive.combat.enemy_movement_batch import (
        GRID_BUCKETS_PER_BODY, _build_spacing, _move, EnemyMovementBatch,
    )
    from ferrial_drive.combat.enemy_steering import movement_length
    from ferrial_drive.combat.enemy_storage import EnemyRecord
except ImportError:
    np = None


if np is not None:
    move = njit(_move)

    @njit
    def reference(bodies, index, x, y):
        """출현 순서대로 모든 생존 적과 겹침을 검사하는 기준 밀어내기."""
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


def make_bodies(count, seed=815):
    rng = np.random.default_rng(seed)
    bodies = np.ctypeslib.as_array((EnemyRecord * count)())
    bodies["x"] = rng.uniform(1, 30, count)
    bodies["y"] = rng.uniform(1, 30, count)
    bodies["radius"] = rng.choice([.2, 1.5, 2.5, 2.8, 5.], count)
    bodies["health"] = rng.choice([0, 180], count)
    return bodies


def grid(count, buckets_per_body):
    heads = np.empty(1 << (max(1, count * buckets_per_body) - 1).bit_length(), dtype=np.intp)
    return heads, np.empty(count, dtype=np.intp), np.empty((count + 63) // 64, dtype=np.uint64)


@unittest.skipIf(np is None, "NumPy·Numba가 필요하다.")
class GridCandidatesTests(unittest.TestCase):
    def test_movement_matches_order_across_cells_and_bit_words(self):
        for count in (1, 63, 64, 65, 127, 128, 129, 1000):
            bodies = make_bodies(count)
            heads, links, candidates = grid(count, GRID_BUCKETS_PER_BODY)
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
                    x, y = reference(bodies, index, x, y)
                    expected = (max(radius, min(100. - radius, x)), max(radius, min(100. - radius, y)))
                    move(bodies, heads, links, index, mx, my, (0., 0., 100., 100.), cell_size, candidates)
                    self.assertEqual((row["x"], row["y"]), expected, (count, turn, index))

    def test_batch_reserves_sixteen_buckets_per_body(self):
        batch = EnemyMovementBatch(1000)
        self.assertGreaterEqual(len(batch.heads), 1000 * GRID_BUCKETS_PER_BODY)
        self.assertEqual(len(batch.heads) & (len(batch.heads) - 1), 0)


@unittest.skipIf(np is None, "NumPy·Numba가 필요하다.")
class GridHashCapacityTests(unittest.TestCase):
    def test_different_hash_collisions_preserve_sequential_movement(self):
        # 동일 순서의 적이 서로 다른 해시 충돌·버킷 이동을 거쳐도 모든 필드를 보존한다.
        original = make_bodies(1000)
        states = [original.copy(), original.copy()]
        grids = [grid(1000, 2), grid(1000, GRID_BUCKETS_PER_BODY)]
        self.assertGreater(len(grids[1][0]), len(grids[0][0]))
        cell_sizes = [_build_spacing(state, heads, links) for state, (heads, links, _) in zip(states, grids)]
        rng = np.random.default_rng(20261127)
        for turn in range(3):
            for index in range(len(original)):
                if original[index]["health"] <= 0:
                    continue
                mx, my = rng.uniform(-40, 40, 2)
                for state, (heads, links, candidates), cell_size in zip(states, grids, cell_sizes):
                    move(state, heads, links, index, mx, my, (0., 0., 100., 100.), cell_size, candidates)
            self.assertTrue(np.array_equal(states[0], states[1]), turn)
