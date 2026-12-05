"""군집의 한 서브스텝을 CPU에서 출현 순서대로 계산한다."""

from math import floor, frexp, isfinite, ldexp, sqrt

from .numeric_runtime import configure_combat_blas

configure_combat_blas()

import numpy as np
from numba import njit, types
from numba.extending import intrinsic, overload, register_jitable

from .candidate_bits import first_set_bit as _first_set_bit
from .enemy_steering import MELEE_ATTACK, NO_ATTACK, lunge_step, movement_length, pursuit, ranged_recovery
from .enemy_storage import EnemyRecord, ACTIVE, BREAK, MELEE, MOVE, RANGED, RECOVERY, WINDUP
from .projectile_storage import ProjectileRecord
from .geometry import _segment_circle_fraction


register_jitable(pursuit)
register_jitable(lunge_step)
register_jitable(ranged_recovery)
register_jitable(_segment_circle_fraction)


# 장애물이 없는 교전장에서는 플레이어를 원점으로 한 방향장을 평행 이동해 재사용한다.
FLOW_CELL_M = 8.
# 지원 역할이 목표 지점에 도착했다고 보는 반경. 도착 뒤 제자리 떨림을 막는다.
GOAL_ARRIVE_M = .75
GOAL_SUPPORT, GOAL_SURROUND = 1, 2
# 목표 이동이 막혔을 때 비켜 가는 방향(진행 방향에서 70°).
DETOUR_COS, DETOUR_SIN = 0.3420201433256687, 0.9396926207859084
# 분리 격자 셀 수의 상한. 셀은 교전 구역 전체를 덮으므로 구역이 넓고 적이 적으면 셀이 적 수에 비해 많아진다.
# 셀 하나는 8바이트라 기본 상한 65536칸은 512KiB이고, 한 갱신마다 전체를 비우므로 이 비용을 작게 묶는다.
# 적이 많으면 적 수에 비례해 늘려 셀당 적 수가 1 아래로 유지되게 한다.
MIN_GRID_CELLS = 1 << 16
MAX_GRID_CELLS_PER_BODY = 64


def grid_layout(bounds, base_cell_size, count):
    """교전 구역 `bounds`를 덮는 조밀 격자 배치 (x0, y0, 셀 크기 m, 가로 칸 수, 세로 칸 수).

    셀 크기는 몸체 최대 지름(`base_cell_size`)이다. 충돌 가능한 두 몸체는 축마다 이 거리보다 가깝기 때문에
    3x3 칸 조회에 항상 들어온다. 칸 수가 상한을 넘으면 셀 크기를 두 배씩 키운다. 큰 셀은 후보만 늘릴 뿐
    정밀 거리 판정이 그대로라 결과가 같다. 가장자리에는 빈 칸 한 줄씩 덧대므로 실제 칸은 (가로+2)*(세로+2)다.
    """
    x0, y0, x1, y1 = bounds
    limit = max(MIN_GRID_CELLS, count * MAX_GRID_CELLS_PER_BODY)
    cell_size = float(base_cell_size)
    while True:
        columns, rows = int((x1 - x0) // cell_size) + 1, int((y1 - y0) // cell_size) + 1
        if (columns + 2) * (rows + 2) <= limit:
            return float(x0), float(y0), cell_size, columns, rows
        cell_size *= 2


def grid_cell_count(layout):
    return (layout[3] + 2) * (layout[4] + 2)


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
def _cell(x, y, layout):
    """덧댄 격자의 칸 좌표. 구역 밖 좌표는 가장자리 칸으로 모아 3x3 이웃 관계를 유지한다."""
    x0, y0, cell_size, columns, rows = layout
    return (min(max(floor((x - x0) / cell_size), 0), columns - 1) + 1,
            min(max(floor((y - y0) / cell_size), 0), rows - 1) + 1)


@register_jitable
def _gather_candidates(heads, links, candidates, cx, cy, last, stride, old_cx=0, old_cy=0, reset=True):
    if reset:
        candidates.fill(0)
    for gx in range(cx - 1, cx + 2):
        for gy in range(cy - 1, cy + 2):
            if not reset and old_cx - 1 <= gx <= old_cx + 1 and old_cy - 1 <= gy <= old_cy + 1:
                continue
            other = heads[gx + gy * stride]
            while other >= 0:
                if other > last:
                    candidates[other >> 6] |= np.uint64(1) << np.uint64(other & 63)
                other = links[other]


@register_jitable
def _spacing(body):
    """간격 반경. 기록에 값이 없으면(0) 몸체 반경을 쓴다."""
    return body.spacing if body.spacing > 0 else body.radius


@register_jitable
def _separate(bodies, heads, links, candidates, index, x, y, layout):
    # 후보 비트는 출현 순서대로 소비한다. 셀이 바뀔 때만 새 주변 칸을 수집한다.
    # 밀어낸 위치와 정밀 거리 판정은 매 후보마다 갱신하므로 기존 순서를 보존한다.
    radius = _spacing(bodies[index])
    stride = layout[3] + 2
    cx, cy = _cell(x, y, layout)
    # 충돌이 없는 보통 이동에서는 비트셋 초기화·작성 비용을 들이지 않는다.
    first = len(bodies)
    distance = 0.
    for gx in range(cx - 1, cx + 2):
        for gy in range(cy - 1, cy + 2):
            other = heads[gx + gy * stride]
            while other >= 0:
                if other < first and other != index:
                    target = bodies[other]
                    minimum = radius + _spacing(target)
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
    minimum = radius + _spacing(target)
    x, y = target.x + dx * minimum, target.y + dy * minimum
    cx, cy = _cell(x, y, layout)
    _gather_candidates(heads, links, candidates, cx, cy, first, stride)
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
        minimum = radius + _spacing(target)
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
        new_cx, new_cy = _cell(x, y, layout)
        if new_cx != cx or new_cy != cy:
            # 새로 들어온 칸만 읽고 이전 후보 비트는 유지한다.
            _gather_candidates(heads, links, candidates, new_cx, new_cy, other, stride, cx, cy, False)
            cx, cy = new_cx, new_cy
            word_index = other >> 6
    return x, y


@register_jitable
def _move(bodies, heads, links, index, mx, my, bounds, layout, candidates):
    body = bodies[index]
    radius = body.radius
    low_x, low_y = bounds[0] + radius, bounds[1] + radius
    high_x, high_y = bounds[2] - radius, bounds[3] - radius
    x = max(low_x, min(high_x, body.x + mx))
    y = max(low_y, min(high_y, body.y + my))
    if body.health > 0:
        x, y = _separate(bodies, heads, links, candidates, index, x, y, layout)
        x, y = max(low_x, min(high_x, x)), max(low_y, min(high_y, y))
        stride = layout[3] + 2
        old_x, old_y = _cell(body.x, body.y, layout)
        new_x, new_y = _cell(x, y, layout)
        old, new = old_x + old_y * stride, new_x + new_y * stride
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
def _build_spacing(bodies, heads, links, layout):
    """생존 몸체를 칸마다 연결 리스트로 등록한다. 칸 밖 덧댄 줄은 비어 있다."""
    heads.fill(-1)
    stride = layout[3] + 2
    for i in range(len(bodies)):
        body = bodies[i]
        if body.health > 0:
            cx, cy = _cell(body.x, body.y, layout)
            key = cx + cy * stride
            links[i], heads[key] = heads[key], i


@register_jitable
def _move_grid(bodies, data, index, mx, my, bounds):
    heads, links, layout, candidates = data
    return _move(bodies, heads, links, index, mx, my, bounds, layout, candidates)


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
            if (body.lunge_speed > 0 and body.phase == ACTIVE and body.attack_kind == MELEE
                    and not body.hit_player):
                # 돌진: 근접 타격 구간에 플레이어 쪽으로 빠르게 다가간다. 명중 판정은 Python 공격 갱신이 한다.
                fx, fy, mx, my = lunge_step(player_x - body.x, player_y - body.y, body.lunge_speed * seconds,
                                            body.radius, player_radius)
                if fx != 0. or fy != 0.:
                    body.fx, body.fy = fx, fy
                if mx != 0. or my != 0.:
                    move(bodies, spatial_data, i, mx, my, bounds)
            pursues = body.phase == MOVE
            heads_to_goal = pursues and body.goal_mode == GOAL_SUPPORT
            if pursues and body.goal_mode == GOAL_SURROUND:
                # 포위: 공격 거리 밖에서는 배정받은 자리로 돌아 들어가고, 거리 안이나 자리에 닿으면 바로 쫓는다.
                reach = body.melee_reach + player_radius if body.melee_reach >= 0 else -1.
                heads_to_goal = (movement_length(player_x - body.x, player_y - body.y) > reach and movement_length(
                    body.goal_x - body.x, body.goal_y - body.y) > GOAL_ARRIVE_M)
            if heads_to_goal:
                # 지원 역할: 정해진 지점까지 걷기만 한다. 도착 반경 안에서는 멈추고 플레이어를 바라본다.
                gx, gy = body.goal_x - body.x, body.goal_y - body.y
                distance = movement_length(gx, gy)
                step = min(body.speed * seconds, max(0., distance - GOAL_ARRIVE_M))
                if step > 1e-9:
                    inverse = 1 / distance
                    body.fx, body.fy = gx * inverse, gy * inverse
                    dx, dy, moved = move(bodies, spatial_data, i, gx * inverse * step, gy * inverse * step, bounds)
                    if moved < .5 * step:
                        # 아군에 막히면 남은 거리를 옆으로 꺾어 비켜 간다. 꺾는 쪽은 적마다 고정한다.
                        side = 1. if i & 1 else -1.
                        ux, uy = gx * inverse, gy * inverse
                        rx = ux * DETOUR_COS - uy * DETOUR_SIN * side
                        ry = ux * DETOUR_SIN * side + uy * DETOUR_COS
                        rest = step - moved
                        sx, sy, slid = move(bodies, spatial_data, i, rx * rest, ry * rest, bounds)
                        dx, dy, moved = dx + sx, dy + sy, moved + slid
                    if moved:
                        body.walk += moved
                        body.walk_x += dx
                        body.walk_y += dy
                else:
                    px, py = player_x - body.x, player_y - body.y
                    length = movement_length(px, py)
                    if length > 1e-9:
                        body.fx, body.fy = px / length, py / length
                continue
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
        self._heads_buffer = None
        self._reserve(count)
        # 실제 전투와 동일한 배열 서명을 로딩 중에 컴파일한다.
        empty = np.ctypeslib.as_array((EnemyRecord * 1)())[:0]
        self._build_spatial(empty, (0., 0., 1., 1.))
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
        self.links = np.empty(count, dtype=np.intp)
        self.candidates = np.empty((count + 63) // 64, dtype=np.uint64)

    def _build_spatial(self, bodies, bounds):
        """교전 구역과 현재 적 수에 맞춘 조밀 격자를 다시 만든다. 갱신 한 번마다 부른다.

        칸 수가 지금 확보한 버퍼보다 클 때만 다시 할당하고 이후에는 앞부분만 쓴다.
        """
        spacing = np.where(bodies["spacing"] > 0, bodies["spacing"], bodies["radius"])
        base = 2 * float(spacing.max()) if len(bodies) else 1.0
        layout = grid_layout(bounds, base, len(bodies))
        cells = grid_cell_count(layout)
        if self._heads_buffer is None or len(self._heads_buffer) < cells:
            self._heads_buffer = np.empty(cells, dtype=np.intp)
        self.heads = self._heads_buffer[:cells]
        _build_spacing(bodies, self.heads, self.links, layout)
        self.spatial_data = (self.heads, self.links, layout, self.candidates)
        return self.spatial_data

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

    def advance(self, world, seconds, start, end, *, reactions_only=False, spatial=None):
        """한 서브스텝을 계산한다. 반환값(공간 자료)을 같은 갱신의 다음 서브스텝에 넘기면 격자를 다시 만들지 않는다."""
        storage = world.enemies.storage
        bodies = self._bodies(storage)
        bounds = _float_bounds(world.bounds_m)
        if len(bodies) > len(self.pending):
            self._reserve(len(storage.records))
            spatial = None
        if spatial is None:
            spatial = self._build_spatial(bodies, bounds)
        count = _step(self.kernel, bodies, self.pending, spatial, float(seconds),
                      float(end.x), float(end.y), float(world.player_radius_m),
                      bounds, reactions_only, self.flow)
        if not count:
            return spatial
        for index, attack in self.pending[:count].tolist():
            enemy = storage.views[index]
            if attack:
                world._begin_attack(enemy, "melee" if attack == MELEE_ATTACK else "ranged")
            world._advance_attack(enemy, seconds, start, end)
        return spatial
