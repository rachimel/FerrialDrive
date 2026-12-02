"""조밀 격자의 후보 비트셋·셀 이동·64비트 경계·크기 보호를 전수 밀어내기와 해시 격자 후보에 대조한다."""

import unittest

try:
    import numpy as np
    from numba import njit
    from ferrial_drive.combat.enemy_movement_batch import (
        MAX_GRID_CELLS_PER_BODY, MIN_GRID_CELLS, _build_spacing, _cell, _gather_candidates, _move,
        EnemyMovementBatch, grid_cell_count, grid_layout,
    )
    from ferrial_drive.combat.enemy_steering import movement_length
    from ferrial_drive.combat.enemy_storage import EnemyRecord
except ImportError:
    np = None


BOUNDS = (0., 0., 100., 100.)


if np is not None:
    move = njit(_move)

    @njit
    def gather(heads, links, candidates, layout, x, y):
        """한 지점 주변 3x3 칸의 모든 후보를 비트셋에 모은다."""
        cx, cy = _cell(x, y, layout)
        _gather_candidates(heads, links, candidates, cx, cy, -1, layout[3] + 2)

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


def make_bodies(count, seed=815, low=1, high=30):
    rng = np.random.default_rng(seed)
    bodies = np.ctypeslib.as_array((EnemyRecord * count)())
    bodies["x"] = rng.uniform(low, high, count)
    bodies["y"] = rng.uniform(low, high, count)
    bodies["radius"] = rng.choice([.2, 1.5, 2.5, 2.8, 5.], count)
    bodies["health"] = rng.choice([0, 180], count)
    return bodies


def make_grid(bodies, bounds=BOUNDS):
    """(heads, links, layout, candidates)를 런타임과 같은 규칙으로 만든다."""
    count = len(bodies)
    layout = grid_layout(bounds, 2 * float(bodies["radius"].max()), count)
    heads = np.empty(grid_cell_count(layout), dtype=np.intp)
    links = np.empty(count, dtype=np.intp)
    _build_spacing(bodies, heads, links, layout)
    return heads, links, layout, np.empty((count + 63) // 64, dtype=np.uint64)


def candidate_ids(candidates):
    return {word_index * 64 + bit for word_index, word in enumerate(candidates.tolist())
            for bit in range(64) if word >> bit & 1}


def hash_candidates(bodies, x, y, cell_size, bucket_count):
    """변경 전 해시 버킷 격자가 (x, y) 주변 3x3 버킷에서 모으던 후보."""
    mask = bucket_count - 1

    def bucket(cx, cy):
        return ((cx * 73856093) ^ (cy * 19349663)) & mask

    wanted = {bucket(gx, gy) for gx in range(int(np.floor(x / cell_size)) - 1, int(np.floor(x / cell_size)) + 2)
              for gy in range(int(np.floor(y / cell_size)) - 1, int(np.floor(y / cell_size)) + 2)}
    return {i for i in range(len(bodies)) if bodies["health"][i] > 0 and bucket(
        int(np.floor(bodies["x"][i] / cell_size)), int(np.floor(bodies["y"][i] / cell_size))) in wanted}


def run_moves(count, bounds, turns=3, seed=None, low=1, high=30):
    """기준 밀어내기와 격자 이동을 같은 입력으로 돌려 매 이동의 좌표를 대조한다."""
    bodies = make_bodies(count, low=low, high=high)
    heads, links, layout, candidates = make_grid(bodies, bounds)
    rng = np.random.default_rng(count if seed is None else seed)
    span = max(40., (bounds[2] - bounds[0]) / 2)
    for turn in range(turns):
        for index in range(count):
            row = bodies[index]
            if row["health"] <= 0:
                continue
            mx, my = rng.uniform(-span, span, 2)
            radius = row["radius"]
            x = max(bounds[0] + radius, min(bounds[2] - radius, row["x"] + mx))
            y = max(bounds[1] + radius, min(bounds[3] - radius, row["y"] + my))
            x, y = reference(bodies, index, x, y)
            expected = (max(bounds[0] + radius, min(bounds[2] - radius, x)),
                        max(bounds[1] + radius, min(bounds[3] - radius, y)))
            move(bodies, heads, links, index, mx, my, bounds, layout, candidates)
            yield (row["x"], row["y"]), expected, (count, turn, index)


@unittest.skipIf(np is None, "NumPy·Numba가 필요하다.")
class GridCandidatesTests(unittest.TestCase):
    def test_movement_matches_order_across_cells_and_bit_words(self):
        for count in (1, 63, 64, 65, 127, 128, 129, 1000):
            for actual, expected, label in run_moves(count, BOUNDS):
                self.assertEqual(actual, expected, label)

    def test_movement_matches_with_offset_bounds(self):
        # 교전 구역이 원점에서 떨어져 있어도 셀 기준점만 옮겨질 뿐 결과는 같다.
        bounds = (600., 600., 700., 700.)
        for count in (8, 65, 300):
            for actual, expected, label in run_moves(count, bounds, low=601, high=630):
                self.assertEqual(actual, expected, label)

    def test_bodies_outside_the_bounds_keep_neighbor_relations(self):
        # 직접 옮겨진 적이 구역 밖에 있어도 가장자리 칸으로 모여 이웃 후보를 잃지 않는다.
        bodies = make_bodies(200, low=-20, high=120)
        bodies["health"] = 180
        heads, links, layout, candidates = make_grid(bodies)
        for index in range(len(bodies)):
            x, y = bodies["x"][index], bodies["y"][index]
            gather(heads, links, candidates, layout, x, y)
            found = candidate_ids(candidates)
            for other in range(len(bodies)):
                minimum = bodies["radius"][index] + bodies["radius"][other]
                if abs(bodies["x"][other] - x) < minimum and abs(bodies["y"][other] - y) < minimum:
                    self.assertIn(other, found, (index, other))

    def test_candidates_cover_the_same_colliders_as_the_old_hash_grid(self):
        bodies = make_bodies(400, low=1, high=99)
        base = 2 * float(bodies["radius"].max())
        heads, links, layout, candidates = make_grid(bodies)
        self.assertEqual(layout[2], base)
        rng = np.random.default_rng(20261202)
        for x, y in rng.uniform(0, 100, (300, 2)):
            gather(heads, links, candidates, layout, x, y)
            dense = candidate_ids(candidates)
            old = hash_candidates(bodies, x, y, base, 1 << (400 * 16 - 1).bit_length())
            # 충돌할 수 있는 몸체는 어느 쪽 후보에도 모두 있다. 나머지는 거리 판정에서 걸러진다.
            near = {i for i in range(len(bodies)) if bodies["health"][i] > 0
                    and abs(bodies["x"][i] - x) < base and abs(bodies["y"][i] - y) < base}
            self.assertEqual(near & dense, near)
            self.assertEqual(near & old, near)
            alive = {i for i in range(len(bodies)) if bodies["health"][i] > 0}
            self.assertLessEqual(dense, alive)

    def test_dense_candidates_are_exactly_the_three_by_three_cells(self):
        bodies = make_bodies(300)
        heads, links, layout, candidates = make_grid(bodies)
        x0, y0, cell_size, columns, rows = layout
        cells = [(min(max(int((bodies["x"][i] - x0) // cell_size), 0), columns - 1),
                  min(max(int((bodies["y"][i] - y0) // cell_size), 0), rows - 1)) for i in range(len(bodies))]
        for x, y in np.random.default_rng(7).uniform(0, 100, (100, 2)):
            gather(heads, links, candidates, layout, x, y)
            cx = min(max(int((x - x0) // cell_size), 0), columns - 1)
            cy = min(max(int((y - y0) // cell_size), 0), rows - 1)
            expected = {i for i in range(len(bodies)) if bodies["health"][i] > 0
                        and abs(cells[i][0] - cx) <= 1 and abs(cells[i][1] - cy) <= 1}
            self.assertEqual(candidate_ids(candidates), expected)

    def test_initial_grid_does_not_depend_on_the_reserved_body_count(self):
        # 칸 수는 교전 구역과 몸체 크기가 정하고 예약한 적 수로 커지지 않는다.
        batch = EnemyMovementBatch(1000)
        self.assertEqual(len(batch.heads), grid_cell_count(grid_layout((0., 0., 1., 1.), 1., 0)))


@unittest.skipIf(np is None, "NumPy·Numba가 필요하다.")
class GridSizeGuardTests(unittest.TestCase):
    def test_layout_covers_the_zone_with_a_padding_ring(self):
        x0, y0, cell_size, columns, rows = grid_layout((10., 20., 110., 70.), 5., 100)
        self.assertEqual((x0, y0, cell_size), (10., 20., 5.))
        # 구역 끝 좌표도 마지막 칸 안에 들어간다.
        self.assertEqual((columns, rows), (21, 11))
        self.assertEqual(grid_cell_count((x0, y0, cell_size, columns, rows)), 23 * 13)

    def test_huge_zone_enlarges_the_cell_instead_of_the_grid(self):
        count = 50
        layout = grid_layout((0., 0., 100000., 100000.), 5., count)
        self.assertGreater(layout[2], 5.)
        self.assertEqual(layout[2] / 5., 2. ** round(np.log2(layout[2] / 5.)))
        self.assertLessEqual(grid_cell_count(layout), max(MIN_GRID_CELLS, count * MAX_GRID_CELLS_PER_BODY))
        # 한 단계 작은 셀이면 상한을 넘는다.
        smaller = (layout[0], layout[1], layout[2] / 2, int(100000. // (layout[2] / 2)) + 1,
                   int(100000. // (layout[2] / 2)) + 1)
        self.assertGreater(grid_cell_count(smaller), MIN_GRID_CELLS)

    def test_more_bodies_raise_the_cell_limit(self):
        small = grid_layout((0., 0., 4000., 4000.), 5., 10)
        large = grid_layout((0., 0., 4000., 4000.), 5., 100000)
        self.assertGreater(small[2], large[2])
        self.assertEqual(large[2], 5.)

    def test_enlarged_cells_preserve_sequential_movement(self):
        # 셀을 키우면 후보만 늘고 결과는 그대로여야 한다.
        bounds = (0., 0., 200000., 200000.)
        self.assertGreater(grid_layout(bounds, 10., 400)[2], 10.)
        for actual, expected, label in run_moves(400, bounds, low=1000, high=1040, turns=2):
            self.assertEqual(actual, expected, label)

    def test_every_zone_corner_maps_inside_the_padded_grid(self):
        layout = grid_layout((600., 50., 900., 400.), 5.6, 60)
        columns, rows = layout[3], layout[4]
        for x, y in ((600., 50.), (900., 400.), (900., 50.), (600., 400.), (-1e9, 1e9), (1e9, -1e9)):
            cx, cy = _cell(x, y, layout)
            self.assertTrue(1 <= cx <= columns and 1 <= cy <= rows, (x, y, cx, cy))
