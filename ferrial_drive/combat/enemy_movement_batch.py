"""군집의 한 서브스텝을 CPU에서 출현 순서대로 계산한다."""

from math import floor, frexp, isfinite, ldexp, sqrt

from .numeric_runtime import configure_combat_blas

configure_combat_blas()

import numpy as np
from numba import njit, types
from numba.extending import intrinsic, overload, register_jitable

from .candidate_bits import first_set_bit as _first_set_bit
from .enemy_steering import MELEE_ATTACK, NO_ATTACK, movement_length, pursuit, ranged_recovery
from .enemy_storage import EnemyRecord, ACTIVE, BREAK, MELEE, MOVE, RANGED, RECOVERY, WINDUP
from .projectile_storage import ProjectileRecord
from .geometry import _segment_circle_fraction


register_jitable(pursuit)
register_jitable(ranged_recovery)
register_jitable(_segment_circle_fraction)


# 장애물이 없는 교전장에서는 플레이어를 원점으로 한 방향장을 평행 이동해 재사용한다.
FLOW_CELL_M = 8.
# 먼 셀이 같은 버킷에 섞이는 방문을 줄인다.
GRID_BUCKETS_PER_BODY = 16


def _float_bounds(bounds):
    # 컴파일된 커널이 한 서명만 쓰도록 실수 네 개의 튜플로 맞춘다.
    return tuple(float(value) for value in bounds)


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
def _projectile_step(records, indices, expired, seconds, sx, sy, mx, my, radius, bounds):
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
            if row.remaining > 1e-9 and bounds[0] <= end_x <= bounds[2] and bounds[1] <= end_y <= bounds[3]:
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
def _gather_candidates(heads, links, candidates, cx, cy, last, old_cx=0, old_cy=0, reset=True):
    if reset:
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
                    candidates[other >> 6] |= np.uint64(1) << np.uint64(other & 63)
                other = links[other]


@register_jitable
def _separate(bodies, heads, links, candidates, index, x, y, cell_size):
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
    _gather_candidates(heads, links, candidates, cx, cy, first)
    word_index = first >> 6
    while word_index < len(candidates):
        word = candidates[word_index]
        if word == 0:
            word_index += 1
            continue
        other = word_index * 64 + _first_set_bit(word)
        candidates[word_index] = word & (word - np.uint64(1))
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
            _gather_candidates(heads, links, candidates, new_cx, new_cy, other, cx, cy, False)
            cx, cy = new_cx, new_cy
            word_index = other >> 6
    return x, y


@register_jitable
def _move(bodies, heads, links, index, mx, my, bounds, cell_size, candidates):
    body = bodies[index]
    radius = body.radius
    low_x, low_y = bounds[0] + radius, bounds[1] + radius
    high_x, high_y = bounds[2] - radius, bounds[3] - radius
    x = max(low_x, min(high_x, body.x + mx))
    y = max(low_y, min(high_y, body.y + my))
    if body.health > 0:
        x, y = _separate(bodies, heads, links, candidates, index, x, y, cell_size)
        x, y = max(low_x, min(high_x, x)), max(low_y, min(high_y, y))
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
def _move_grid(bodies, data, index, mx, my, bounds):
    heads, links, cell_size, candidates = data
    return _move(bodies, heads, links, index, mx, my, bounds, cell_size, candidates)


def _make_step(move):
    """공간 탐색 함수를 컴파일 시 고정하고 이동·공격 상태 갱신은 공유한다."""
    @njit(cache=True)
    def step(bodies, pending, spatial_data, seconds, player_x, player_y, player_radius, bounds, reactions_only, flow):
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
                move(bodies, spatial_data, i, body.push_x * amount, body.push_y * amount, bounds)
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
                    ) and max(abs(dx), abs(dy)) <= (len(flow) - 2) * FLOW_CELL_M:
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
                    dx, dy, distance = move(bodies, spatial_data, i, mx, my, bounds)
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


def _step(kernel, *args):
    # 상세 계측은 이 공통 진입점에서 네이티브 서브스텝 전체를 감싼다.
    return kernel(*args)


class EnemyMovementBatch:
    def __init__(self, count):
        self.kernel = GRID_STEP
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
        _step(self.kernel, empty, self.pending, self.spatial_data, 0., 0., 0., 1., (0., 0., 1., 1.), False, self.flow)
        records = np.ctypeslib.as_array((ProjectileRecord * 1)())
        indices = np.empty(0, dtype=np.intp)
        _projectile_step(records, indices, indices, 1., 0., 0., 0., 0., 1., (0., 0., 1., 1.))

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

    def advance_projectiles(self, group, seconds, start, end, radius, bounds):
        """`bounds`는 적 탄환이 사라지는 (최소 x, 최소 y, 최대 x, 최대 y) 미터 경계다."""
        self._sync_projectile_rows(group)
        storage = group.storage
        count = _projectile_step(self._projectile_array, self._projectile_indices, self._expired,
                                 float(seconds), float(start.x), float(start.y), float(end.x - start.x),
                                 float(end.y - start.y), float(radius), _float_bounds(bounds))
        # 삭제 시 밀집 행이 바뀌므로 발사 순서대로 공개 뷰를 먼저 잡는다.
        return [(storage.views[abs(index) - 1], index > 0) for index in self._expired[:count].tolist()]

    def _reserve(self, count):
        self.pending = np.empty((count, 2), dtype=np.intp)
        self.heads = np.empty(1 << (max(1, count * GRID_BUCKETS_PER_BODY) - 1).bit_length(), dtype=np.intp)
        self.links = np.empty(count, dtype=np.intp)
        self.candidates = np.empty((count + 63) // 64, dtype=np.uint64)

    def _build_spatial(self, bodies):
        cell_size = _build_spacing(bodies, self.heads, self.links)
        self.spatial_data = (self.heads, self.links, cell_size, self.candidates)
        return cell_size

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

    def bodies(self, storage):
        """저장소 행 순서의 적 레코드 배열. 복사하지 않는다."""
        return self._bodies(storage)

    def finished_rows(self, storage):
        """사망했고 사망 연출·넉백·처치 보류가 모두 끝난 행."""
        bodies = self._bodies(storage)
        return np.flatnonzero((bodies["health"] <= 0) & ~bodies["defeat_deferred"].astype(bool)
                              & (bodies["death_remaining"] <= 0) & (bodies["push_remaining"] <= 0))

    def advance_limit_m(self, storage, origin_m, direction, *, lane_margin_m, stop_distance_m):
        """EnemyEncounter.advance_limit_m의 배열 계산."""
        bodies = self._bodies(storage)
        dx, dy = bodies["x"] - origin_m.x, bodies["y"] - origin_m.y
        along = dx * direction.x + dy * direction.y
        radius = bodies["radius"]
        ahead = (((bodies["health"] > 0) | bodies["defeat_deferred"].astype(bool)) & (along > 0)
                 & (np.abs(dx * direction.y - dy * direction.x) <= radius + lane_margin_m))
        if not ahead.any():
            return float("inf")
        return max(0.0, float((along[ahead] - radius[ahead]).min()) - stop_distance_m)

    def melee_windup_rows(self, storage):
        """근접 준비 중인 생존 적의 행."""
        bodies = self._bodies(storage)
        return np.flatnonzero((bodies["phase"] == WINDUP) & (bodies["attack_kind"] == MELEE)
                              & (bodies["health"] > 0))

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
        xs, ys = self.project_arrays(storage, rows, projection, camera)
        return zip(rows.tolist(), xs.tolist(), ys.tolist())

    def project_arrays(self, storage, rows, projection, camera):
        """적 행의 화면 x와 접지점 y 배열."""
        bodies = self._bodies(storage)
        ppm, zoom = projection.pixels_per_meter, camera.zoom
        cx, cy = camera.position
        hw, hh = camera.screen_center
        ox, oy = camera.feedback_offset_pixels
        xs = (bodies["x"][rows] * ppm - cx) * zoom + hw + ox
        ys = (bodies["y"][rows] * ppm * projection.y_scale - cy) * zoom + hh + oy
        return xs, ys

    def advance(self, world, seconds, start, end, *, reactions_only=False, cell_size=None):
        storage = world.enemies.storage
        bodies = self._bodies(storage)
        if len(bodies) > len(self.pending):
            self._reserve(len(storage.records))
        if cell_size is None:
            cell_size = self._build_spatial(bodies)
        count = _step(self.kernel, bodies, self.pending, self.spatial_data, float(seconds),
                      float(end.x), float(end.y), float(world.player_radius_m),
                      _float_bounds(world.bounds_m), reactions_only, self.flow)
        if not count:
            return cell_size
        for index, attack in self.pending[:count].tolist():
            enemy = storage.views[index]
            if attack:
                world._begin_attack(enemy, "melee" if attack == MELEE_ATTACK else "ranged")
            world._advance_attack(enemy, seconds, start, end)
        return cell_size
