"""군집의 한 서브스텝을 CPU에서 출현 순서대로 계산한다."""

from math import floor, frexp, isfinite, ldexp, sqrt

from .numeric_runtime import configure_combat_blas

configure_combat_blas()

import numpy as np
from numba import get_num_threads, njit, set_num_threads, types
from numba.extending import intrinsic, overload, register_jitable

from .candidate_bits import (
    add_candidate, allocate_candidates, consume_candidate, first_set_bit as _first_set_bit, first_word,
)

from .enemy_bvh import BVH_LEAF_SIZE, build_bvh, build_bvh_parallel, overlap_bounds, refit_bvh
from .enemy_quadtree import allocate_quadtree, build_quadtree, move_quadtree
from .enemy_steering import MELEE_ATTACK, NO_ATTACK, movement_length, pursuit, ranged_recovery
from .enemy_storage import EnemyRecord, ACTIVE, BREAK, MELEE, MOVE, RANGED, RECOVERY
from .projectile_storage import ProjectileRecord
from .geometry import _segment_circle_fraction


register_jitable(pursuit)
register_jitable(ranged_recovery)
register_jitable(_segment_circle_fraction)


# 장애물이 없는 교전장에서는 플레이어를 원점으로 한 방향장을 평행 이동해 재사용한다.
FLOW_CELL_M = 8.
BVH_PARALLEL_MIN_BODIES = 16384
BVH_MAX_THREADS = 4
# 먼 셀이 같은 버킷에 섞이는 방문을 줄인다. 원래 Grid 비교 경로는 2배를 유지한다.
GRID_INCREMENTAL_BUCKETS_PER_BODY = 16


def open_ground_flow(map_size):
    cells = int(np.ceil(map_size / FLOW_CELL_M)) + 1
    # 매우 큰 사용자 맵은 기존 추적으로 처리한다.
    if cells > 256:
        return np.empty((0, 0, 2))
    offsets = np.arange(cells + 1, dtype=float)
    distance = np.hypot(offsets[:, None], offsets[None, :])
    distance[0, 0] = 1.
    directions = np.empty((*distance.shape, 2))
    directions[:, :, 0] = offsets[:, None] / distance
    directions[:, :, 1] = offsets[None, :] / distance
    return directions


@njit(cache=True)
def _projectile_step(records, indices, expired, seconds, sx, sy, mx, my, radius, map_size):
    count = 0
    for index in indices:
        row = records[index]
        step = row.speed * seconds
        distance = min(row.remaining, step)
        x, y = row.x, row.y
        end_x, end_y = x + row.dx * distance, y + row.dy * distance
        fraction = distance / step
        ox, oy = x - sx, y - sy
        rx = end_x - (sx + mx * fraction) - ox
        ry = end_y - (sy + my * fraction) - oy
        hit = _segment_circle_fraction(rx, ry, rx * rx + ry * ry, ox, oy, radius) >= 0
        if not hit:
            row.previous_x, row.previous_y, row.x, row.y = x, y, end_x, end_y
            row.remaining -= distance
            if row.remaining > 1e-9 and 0 <= end_x <= map_size and 0 <= end_y <= map_size:
                continue
        expired[count] = index + 1 if hit else -(index + 1)
        count += 1
    return count

@intrinsic
def _square_error(typing_context, x, square):
    def emit(context, builder, signature, args):
        value, rounded = args
        return builder.fma(value, value, builder.fneg(rounded))
    return types.float64(types.float64, types.float64), emit


@overload(movement_length)
def _native_movement_length(x, y):
    # 제곱과 합에서 버려진 비트를 복원해 밀집한 몸체의 거리 판정이 누적해서 갈라지지 않게 한다.
    def length(x, y):
        a, b = max(abs(x), abs(y)), min(abs(x), abs(y))
        if b <= a * 2.0 ** -27 or not isfinite(a):
            return a
        exponent = 0
        if a < 1e-140 or a > 1e140:
            a, exponent = frexp(a)
            b = ldexp(b, -exponent)
        aa, bb = a * a, b * b
        total = aa + bb
        residual = (aa - total) + bb + (_square_error(a, aa) + _square_error(b, bb))
        root = sqrt(total)
        square = root * root
        root += ((total - square) + (residual - _square_error(root, square))) / (2 * root)
        return ldexp(root, exponent) if exponent else root
    return length


@register_jitable
def _bucket(cx, cy, mask):
    return ((cx * 73856093) ^ (cy * 19349663)) & mask


@register_jitable
def _separate(bodies, heads, links, index, x, y, cell_size):
    # 버킷 충돌은 후보만 늘린다. 실제 겹친 적 중 출현 순서가 가장 빠른 적부터 적용한다.
    last = -1
    radius = bodies[index].radius
    mask = len(heads) - 1
    while True:
        cx, cy = floor(x / cell_size), floor(y / cell_size)
        first = len(bodies)
        distance = 0.
        for gx in range(cx - 1, cx + 2):
            for gy in range(cy - 1, cy + 2):
                other = heads[_bucket(gx, gy, mask)]
                while other >= 0:
                    if last < other < first and other != index:
                        target = bodies[other]
                        minimum = radius + target.radius
                        dx, dy = x - target.x, y - target.y
                        if abs(dx) < minimum and abs(dy) < minimum:
                            separation = movement_length(dx, dy)
                            if separation < minimum:
                                first, distance = other, separation
                    other = links[other]
        if first == len(bodies):
            return x, y
        target = bodies[first]
        dx, dy = x - target.x, y - target.y
        if distance > 1e-9:
            inverse = 1 / distance
            dx, dy = dx * inverse, dy * inverse
        else:
            dx, dy = 1., 0.
        minimum = radius + target.radius
        x, y = target.x + dx * minimum, target.y + dy * minimum
        last = first


@register_jitable
def _gather_candidates(heads, links, candidates, cx, cy, last, old_cx=0, old_cy=0, reset=True,
                       levels=None, active=np.uint64(0)):
    if reset and levels is None:
        candidates.fill(0)
    mask = len(heads) - 1
    for gx in range(cx - 1, cx + 2):
        for gy in range(cy - 1, cy + 2):
            key = _bucket(gx, gy, mask)
            if not reset and old_cx - 1 <= gx <= old_cx + 1 and old_cy - 1 <= gy <= old_cy + 1:
                continue
            other = heads[key]
            while other >= 0:
                if other > last:
                    if levels is None:
                        candidates[other >> 6] |= np.uint64(1) << np.uint64(other & 63)
                    elif len(levels) <= 2:
                        slot = other >> 6
                        body_bit = np.uint64(1) << np.uint64(other & 63)
                        previous = candidates[slot]
                        candidates[slot] = previous | body_bit
                        if previous == 0:
                            active |= np.uint64(1) << np.uint64(slot)
                    else:
                        add_candidate(candidates, levels, other)
                other = links[other]
    return active


@register_jitable
def _separate_cached(bodies, heads, links, candidates, index, x, y, cell_size, incremental=False, levels=None):
    # 후보 비트는 출현 순서대로 소비한다. 셀이 바뀔 때만 새 주변 버킷을 수집한다.
    # 밀어낸 위치와 정밀 거리 판정은 매 후보마다 갱신하므로 기존 순서를 보존한다.
    radius = bodies[index].radius
    cx, cy = floor(x / cell_size), floor(y / cell_size)
    # 충돌이 없는 보통 이동에서는 비트셋 초기화·작성 비용을 들이지 않는다.
    first = len(bodies)
    distance = 0.
    mask = len(heads) - 1
    for gx in range(cx - 1, cx + 2):
        for gy in range(cy - 1, cy + 2):
            other = heads[_bucket(gx, gy, mask)]
            while other >= 0:
                if other < first and other != index:
                    target = bodies[other]
                    minimum = radius + target.radius
                    dx, dy = x - target.x, y - target.y
                    if abs(dx) < minimum and abs(dy) < minimum:
                        separation = movement_length(dx, dy)
                        if separation < minimum:
                            first, distance = other, separation
                other = links[other]
    if first == len(bodies):
        return x, y
    target = bodies[first]
    dx, dy = x - target.x, y - target.y
    if distance > 1e-9:
        inverse = 1 / distance
        dx, dy = dx * inverse, dy * inverse
    else:
        dx, dy = 1., 0.
    minimum = radius + target.radius
    x, y = target.x + dx * minimum, target.y + dy * minimum
    cx, cy = floor(x / cell_size), floor(y / cell_size)
    active = _gather_candidates(heads, links, candidates, cx, cy, first, levels=levels)
    word_index = first >> 6
    while True:
        if levels is None:
            if word_index >= len(candidates):
                break
        elif len(levels) <= 2:
            # 4,096기까지는 사용 중인 워드가 64개 이하이므로 표시를 지역 정수로 유지한다.
            if active == 0:
                break
            if candidates[word_index] == 0:
                word_index = _first_set_bit(active)
        elif candidates[word_index] == 0:
            if candidates[levels[-1]] == 0:
                break
            word_index = first_word(candidates, levels)
        word = candidates[word_index]
        if word == 0:
            word_index += 1
            continue
        other = word_index * 64 + _first_set_bit(word)
        if levels is None:
            candidates[word_index] = word & (word - np.uint64(1))
        elif len(levels) <= 2:
            remaining = word & (word - np.uint64(1))
            candidates[word_index] = remaining
            if remaining == 0:
                active &= ~(np.uint64(1) << np.uint64(word_index))
        else:
            consume_candidate(candidates, levels, word_index, word)
        if other == index:
            continue
        target = bodies[other]
        minimum = radius + target.radius
        dx, dy = x - target.x, y - target.y
        if abs(dx) >= minimum or abs(dy) >= minimum:
            continue
        distance = movement_length(dx, dy)
        if distance >= minimum:
            continue
        if distance > 1e-9:
            inverse = 1 / distance
            dx, dy = dx * inverse, dy * inverse
        else:
            dx, dy = 1., 0.
        x, y = target.x + dx * minimum, target.y + dy * minimum
        new_cx, new_cy = floor(x / cell_size), floor(y / cell_size)
        if new_cx != cx or new_cy != cy:
            # 새로 들어온 셀만 읽고 이전 후보 비트는 유지한다.
            active = _gather_candidates(heads, links, candidates, new_cx, new_cy, other,
                                        cx, cy, not incremental, levels, active)
            cx, cy = new_cx, new_cy
            word_index = other >> 6
    return x, y


@register_jitable
def _move(bodies, heads, links, index, mx, my, map_size, cell_size, candidates=None, incremental=False, levels=None):
    body = bodies[index]
    radius = body.radius
    maximum = map_size - radius
    x = max(radius, min(maximum, body.x + mx))
    y = max(radius, min(maximum, body.y + my))
    if body.health > 0:
        if candidates is None:
            x, y = _separate(bodies, heads, links, index, x, y, cell_size)
        else:
            x, y = _separate_cached(bodies, heads, links, candidates, index, x, y, cell_size, incremental, levels)
        x, y = max(radius, min(maximum, x)), max(radius, min(maximum, y))
        mask = len(heads) - 1
        old = _bucket(floor(body.x / cell_size), floor(body.y / cell_size), mask)
        new = _bucket(floor(x / cell_size), floor(y / cell_size), mask)
        if old != new:
            current = heads[old]
            if current == index:
                heads[old] = links[index]
            else:
                while links[current] != index:
                    current = links[current]
                links[current] = links[index]
            links[index] = heads[new]
            heads[new] = index
    dx, dy = x - body.x, y - body.y
    body.x, body.y = x, y
    distance = movement_length(dx, dy)
    body.travel += distance
    return dx, dy, distance


@njit(cache=True)
def _build_spacing(bodies, heads, links):
    if not len(bodies):
        return 1.0
    cell_size = 2 * np.max(bodies.radius)
    heads.fill(-1)
    for i in range(len(bodies)):
        body = bodies[i]
        if body.health > 0:
            key = _bucket(floor(body.x / cell_size), floor(body.y / cell_size), len(heads) - 1)
            links[i], heads[key] = heads[key], i

    return cell_size


@register_jitable
def _separate_bvh(bodies, bounds, leaf_base, index, x, y):
    # 출현 순서로 진행하며 밀려난 위치에서 아직 방문하지 않은 부분 트리를 검사한다.
    radius = bodies[index].radius
    node = 1
    while True:
        reach = radius + bounds[4, node]
        intersects = bounds[4, node] >= 0 and overlap_bounds(
            bounds[0, node], bounds[1, node], bounds[2, node], bounds[3, node], x, y, reach)
        if intersects:
            if node < leaf_base:
                node *= 2
                continue
            start = (node - leaf_base) * BVH_LEAF_SIZE
            for other in range(start, min(len(bodies), start + BVH_LEAF_SIZE)):
                offset = leaf_base * 2 + other
                target_radius = bounds[4, offset]
                if other != index and target_radius >= 0:
                    target_x, target_y = bounds[0, offset], bounds[2, offset]
                    minimum = radius + target_radius
                    dx, dy = x - target_x, y - target_y
                    if abs(dx) < minimum and abs(dy) < minimum:
                        distance = movement_length(dx, dy)
                        if distance < minimum:
                            if distance > 1e-9:
                                inverse = 1 / distance
                                dx, dy = dx * inverse, dy * inverse
                            else:
                                dx, dy = 1., 0.
                            x, y = target_x + dx * minimum, target_y + dy * minimum
        while node > 1 and node & 1:
            node //= 2
        if node == 1:
            return x, y
        node += 1


@register_jitable
def _move_bvh(bodies, data, index, mx, my, map_size):
    bounds, leaf_base = data
    body = bodies[index]
    radius = body.radius
    maximum = map_size - radius
    x = max(radius, min(maximum, body.x + mx))
    y = max(radius, min(maximum, body.y + my))
    if body.health > 0:
        x, y = _separate_bvh(bodies, bounds, leaf_base, index, x, y)
        x, y = max(radius, min(maximum, x)), max(radius, min(maximum, y))
    dx, dy = x - body.x, y - body.y
    body.x, body.y = x, y
    if body.health > 0:
        refit_bvh(bodies, bounds, leaf_base, index)
    distance = movement_length(dx, dy)
    body.travel += distance
    return dx, dy, distance


@register_jitable
def _move_grid(bodies, data, index, mx, my, map_size):
    heads, links, cell_size = data
    return _move(bodies, heads, links, index, mx, my, map_size, cell_size)


@register_jitable
def _move_grid_cached(bodies, data, index, mx, my, map_size):
    heads, links, cell_size, candidates = data
    return _move(bodies, heads, links, index, mx, my, map_size, cell_size, candidates)


@register_jitable
def _move_grid_incremental(bodies, data, index, mx, my, map_size):
    heads, links, cell_size, candidates = data
    return _move(bodies, heads, links, index, mx, my, map_size, cell_size, candidates, True)


@register_jitable
def _move_grid_sparse(bodies, data, index, mx, my, map_size):
    heads, links, cell_size, candidates, levels = data
    return _move(bodies, heads, links, index, mx, my, map_size, cell_size, candidates, True, levels)


def _make_step(move):
    """공간 탐색 함수를 컴파일 시 고정하고 이동·공격 상태 갱신은 공유한다."""
    @njit(cache=True)
    def step(bodies, pending, spatial_data, seconds, player_x, player_y, player_radius, map_size, reactions_only, flow):
        count = 0
        for i in range(len(bodies)):
            body = bodies[i]
            if body.defeat_deferred:
                continue
            remaining = body.push_remaining
            elapsed = min(seconds, remaining)
            if elapsed > 0:
                amount = (remaining * elapsed - elapsed * elapsed / 2) / body.push_duration
                body.push_remaining = max(0., remaining - elapsed)
                if body.push_remaining < 1e-9:
                    body.push_remaining = 0.
                    if body.health > 0 and body.interrupts and body.phase != BREAK:
                        body.phase = MOVE
                move(bodies, spatial_data, i, body.push_x * amount, body.push_y * amount, map_size)
            if body.health <= 0:
                body.death_remaining = max(0., body.death_remaining - seconds)
            if reactions_only or body.health <= 0:
                continue
            if body.phase == BREAK:
                body.remaining = max(0., body.remaining - seconds)
                if body.remaining <= 1e-9:
                    body.phase = MOVE
                continue
            if remaining > 0 and body.interrupts:
                continue
            attack = NO_ATTACK
            pursues = body.phase == MOVE
            if pursues or (body.phase == RECOVERY and body.attack_kind == RANGED):
                dx, dy = player_x - body.x, player_y - body.y
                max_step = body.speed * seconds
                if pursues:
                    melee_distance = body.melee_reach + player_radius if body.melee_reach >= 0 else -1.
                    # 전투 거리·한 스텝 내 도달·목표 셀 근처에서는 연속 공간의 기존 판정을 사용한다.
                    if len(flow) and max(abs(dx), abs(dy)) > max(
                            melee_distance, body.fire_distance, body.radius + player_radius + max_step, 4 * FLOW_CELL_M
                    ) and max(abs(dx), abs(dy)) <= map_size:
                        ix = round(abs(dx) / FLOW_CELL_M)
                        iy = round(abs(dy) / FLOW_CELL_M)
                        fx, fy = flow[ix, iy, 0], flow[ix, iy, 1]
                        if dx < 0:
                            fx = -fx
                        if dy < 0:
                            fy = -fy
                        mx, my = fx * max_step, fy * max_step
                    else:
                        fx, fy, mx, my, attack = pursuit(dx, dy, body.fx, body.fy, max_step, body.radius,
                                                         player_radius, melee_distance, body.fire_distance)
                    body.fx, body.fy = fx, fy
                else:
                    mx, my = ranged_recovery(dx, dy, max_step, body.preferred)
                if attack == NO_ATTACK:
                    dx, dy, distance = move(bodies, spatial_data, i, mx, my, map_size)
                    if distance and movement_length(mx, my) > 1e-9:
                        body.walk += distance
                        body.walk_x += dx
                        body.walk_y += dy
            if not pursues or attack != NO_ATTACK:
                # 타이머만 줄어드는 틱은 Python 전투 이벤트 큐로 넘길 필요가 없다.
                if not pursues and not (body.phase == ACTIVE and body.attack_kind == MELEE and not body.hit_player):
                    left = body.remaining - seconds
                    if left > 1e-9:
                        body.remaining = left
                        continue
                pending[count, 0] = i
                pending[count, 1] = attack
                count += 1
        return count
    return step


GRID_STEP = _make_step(_move_grid)
GRID_CACHED_STEP = _make_step(_move_grid_cached)
GRID_INCREMENTAL_STEP = _make_step(_move_grid_incremental)
GRID_SPARSE_STEP = _make_step(_move_grid_sparse)
BVH_STEP = _make_step(_move_bvh)
QUADTREE_STEP = _make_step(move_quadtree)


def _step(kernel, *args):
    # 상세 계측은 이 공통 진입점에서 네이티브 서브스텝 전체를 감싼다.
    return kernel(*args)


class EnemyMovementBatch:
    def __init__(self, count, *, broadphase="grid_incremental"):
        if broadphase not in {"grid", "grid_cached", "grid_incremental", "grid_sparse", "bvh", "quadtree"}:
            raise ValueError(f"알 수 없는 적 공간 탐색: {broadphase}")
        self.broadphase = broadphase
        self.kernel = {"grid": GRID_STEP, "grid_cached": GRID_CACHED_STEP,
                       "grid_incremental": GRID_INCREMENTAL_STEP,
                       "grid_sparse": GRID_SPARSE_STEP,
                       "bvh": BVH_STEP, "quadtree": QUADTREE_STEP}[broadphase]
        self.flow = np.empty((0, 0, 2))
        self._records = None
        self._projectile_group = None
        self._projectile_revision = -1
        self._projectile_records = None
        self._expired = np.empty(0, dtype=np.intp)
        self._reserve(count)
        # 실제 전투와 동일한 배열 서명을 로딩 중에 컴파일한다.
        empty = np.ctypeslib.as_array((EnemyRecord * 1)())[:0]
        self._build_spatial(empty)
        if self.broadphase == "bvh":
            self._build_bvh(empty, parallel=True)
        _step(self.kernel, empty, self.pending, self.spatial_data, 0., 0., 0., 1., 1., False, self.flow)
        records = np.ctypeslib.as_array((ProjectileRecord * 1)())
        indices = np.empty(0, dtype=np.intp)
        _projectile_step(records, indices, indices, 1., 0., 0., 0., 0., 1., 1.)

    def _sync_projectile_rows(self, group):
        storage = group.storage
        if group is not self._projectile_group or storage.revision != self._projectile_revision:
            if self._projectile_records is not storage.records:
                self._projectile_records = storage.records
                self._projectile_array = np.ctypeslib.as_array(storage.records)
            self._projectile_indices = np.fromiter((storage.index(b.eid) for b in group),
                                                   dtype=np.intp, count=len(group))
            if len(self._expired) < len(group):
                self._expired = np.empty(len(storage.records), dtype=np.intp)
            self._projectile_group, self._projectile_revision = group, storage.revision

    def visible_projectiles(self, group, projection, camera, window_size, *, include_owner=False):
        self._sync_projectile_rows(group)
        records, indices = self._projectile_array, self._projectile_indices
        x, y = records["x"][indices], records["y"][indices]
        tx = x - records["dx"][indices] * 4
        ty = y - records["dy"][indices] * 4
        ppm, zoom = projection.pixels_per_meter, camera.zoom
        cx, cy = camera.position
        hw, hh = camera.screen_center
        ox, oy = camera.feedback_offset_pixels
        x = (x * ppm - cx) * zoom + hw + ox
        tx = (tx * ppm - cx) * zoom + hw + ox
        y = (y * ppm * projection.y_scale - 48 - cy) * zoom + hh + oy
        ty = (ty * ppm * projection.y_scale - 48 - cy) * zoom + hh + oy
        w, h = window_size
        visible = ~(((x < -3) & (tx < -3)) | ((x > w + 3) & (tx > w + 3))
                    | ((y < -3) & (ty < -3)) | ((y > h + 3) & (ty > h + 3)))
        points = (value[visible].tolist() for value in (tx, ty, x, y))
        if include_owner:
            views = group.storage.views
            return zip((views[index].owner for index in indices[visible].tolist()), *points)
        return zip(*points)

    def advance_projectiles(self, group, seconds, start, end, radius, map_size):
        self._sync_projectile_rows(group)
        storage = group.storage
        count = _projectile_step(self._projectile_array, self._projectile_indices, self._expired,
                                 float(seconds), float(start.x), float(start.y), float(end.x - start.x),
                                 float(end.y - start.y), float(radius), float(map_size))
        # 삭제 시 밀집 행이 바뀌므로 발사 순서대로 공개 뷰를 먼저 잡는다.
        return [(storage.views[abs(index) - 1], index > 0) for index in self._expired[:count].tolist()]

    def _reserve(self, count):
        self.pending = np.empty((count, 2), dtype=np.intp)
        if self.broadphase in {"grid", "grid_cached", "grid_incremental", "grid_sparse"}:
            buckets_per_body = GRID_INCREMENTAL_BUCKETS_PER_BODY if self.broadphase == "grid_incremental" else 2
            self.heads = np.empty(1 << (max(1, count * buckets_per_body) - 1).bit_length(), dtype=np.intp)
            self.links = np.empty(count, dtype=np.intp)
            if self.broadphase == "grid_sparse":
                self.candidates, self.candidate_levels = allocate_candidates(count)
            elif self.broadphase != "grid":
                self.candidates = np.empty((count + 63) // 64, dtype=np.uint64)
        elif self.broadphase == "bvh":
            leaves = (count + BVH_LEAF_SIZE - 1) // BVH_LEAF_SIZE
            self.leaf_base = 1 << (max(1, leaves) - 1).bit_length()
            self.bounds = np.empty((5, self.leaf_base * 2 + count), dtype=np.float64)
            self.spatial_data = (self.bounds, self.leaf_base)
        else:
            self.spatial_data = allocate_quadtree(count)

    def _build_spatial(self, bodies):
        if self.broadphase in {"grid", "grid_cached", "grid_incremental", "grid_sparse"}:
            cell_size = _build_spacing(bodies, self.heads, self.links)
            self.spatial_data = (self.heads, self.links, cell_size)
            if self.broadphase != "grid":
                self.spatial_data += (self.candidates,)
            if self.broadphase == "grid_sparse":
                self.spatial_data += (self.candidate_levels,)
            return cell_size
        if self.broadphase == "bvh":
            self._build_bvh(bodies)
        else:
            build_quadtree(bodies, self.spatial_data)
        # 기존 호출 규약에서 같은 프레임의 재구축을 생략하는 표식이다.
        return 1.

    def _build_bvh(self, bodies, *, parallel=False):
        if not parallel and len(bodies) < BVH_PARALLEL_MIN_BODIES:
            build_bvh(bodies, self.bounds, self.leaf_base)
            return
        previous = get_num_threads()
        workers = min(previous, BVH_MAX_THREADS)
        if workers == 1:
            build_bvh(bodies, self.bounds, self.leaf_base)
            return
        try:
            set_num_threads(workers)
            build_bvh_parallel(bodies, self.bounds, self.leaf_base)
        finally:
            set_num_threads(previous)

    def _bodies(self, storage):
        if self._records is not storage.records:
            self._records = storage.records
            self._array = np.ctypeslib.as_array(self._records)
        return self._array[:len(storage.views)]

    def reset_locomotion(self, storage):
        bodies = self._bodies(storage)
        bodies["walk_x"].fill(0)
        bodies["walk_y"].fill(0)

    def visible_rows(self, storage, left, top, right, bottom):
        bodies = self._bodies(storage)
        x, y = bodies["x"], bodies["y"]
        drawable = (bodies["health"] > 0) | bodies["defeat_deferred"] | (bodies["death_remaining"] > 0)
        return np.flatnonzero(drawable & (x >= left) & (x <= right) & (y >= top) & (y <= bottom))

    def living_positions(self, storage, pixels_per_meter, y_scale):
        bodies = self._bodies(storage)
        rows = np.flatnonzero((bodies["health"] > 0) | bodies["defeat_deferred"])
        xs, ys = bodies["x"][rows], bodies["y"][rows]
        world_xs, world_ys = xs.tolist(), ys.tolist()
        screen_xs, screen_ys = (xs * pixels_per_meter).tolist(), (ys * pixels_per_meter * y_scale).tolist()
        views = storage.views
        # 좌표 계산 순서와 지연 소비를 유지하면서 적마다 Python 제너레이터에 재진입하지 않는다.
        return zip(map(views.__getitem__, rows.tolist()), zip(world_xs, world_ys), screen_xs, screen_ys)

    def living_count(self, storage):
        bodies = self._bodies(storage)
        return int(np.count_nonzero((bodies["health"] > 0) | bodies["defeat_deferred"]))

    def project_rows(self, storage, rows, projection, camera):
        bodies = self._bodies(storage)
        ppm, zoom = projection.pixels_per_meter, camera.zoom
        cx, cy = camera.position
        hw, hh = camera.screen_center
        ox, oy = camera.feedback_offset_pixels
        xs = (bodies["x"][rows] * ppm - cx) * zoom + hw + ox
        ys = (bodies["y"][rows] * ppm * projection.y_scale - cy) * zoom + hh + oy
        return zip(rows.tolist(), xs.tolist(), ys.tolist())

    def advance(self, world, seconds, start, end, *, reactions_only=False, cell_size=None):
        storage = world.enemies.storage
        bodies = self._bodies(storage)
        if len(bodies) > len(self.pending):
            self._reserve(len(storage.records))
        if cell_size is None:
            cell_size = self._build_spatial(bodies)
        count = _step(self.kernel, bodies, self.pending, self.spatial_data, float(seconds),
                      float(end.x), float(end.y), float(world.player_radius_m),
                      float(world.map_size_m), reactions_only, self.flow)
        if not count:
            return cell_size
        for index, attack in self.pending[:count].tolist():
            enemy = storage.views[index]
            if attack:
                world._begin_attack(enemy, "melee" if attack == MELEE_ATTACK else "ranged")
            world._advance_attack(enemy, seconds, start, end)
        return cell_size
