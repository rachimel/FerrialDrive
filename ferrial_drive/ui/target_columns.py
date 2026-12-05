"""교전 표적의 좌표·화면 경계·활성 여부를 HUD dict 순서의 연속 배열로 보관한다.

시야·레이더 접촉, 거리 교체 판정, 커서 최근접 선택과 HUD의 표적 좌표 접근이 이 배열을 읽는다.

교전 표적의 좌표는 이 배열이 원본이며 HUD dict 항목에는 쓰지 않는다. 좌표는 교전 동기화 때만
적 저장소에서 복사하므로 다음 동기화까지 같은 값이다. 사망 연출 중인 표적은 마지막 값을 유지하고,
배열에서 내보내는 표적은 마지막 값을 `retired`에 보관해 ID 조회가 계속 읽게 한다.
이름·체력·처치 보류는 dict가 원본이며 활성 여부는 HUD의 쓰기 지점에서 갱신한다.
"""

from math import hypot

import numpy as np

from .state import RadarContact


# NumPy hypot과 math.hypot은 마지막 자리가 다를 수 있다. 이 상대 폭 안의 값은 math.hypot으로 다시 계산한다.
HYPOT_MARGIN = 1e-9
# 한 표적의 좌표 열. position은 (x, y), 본체 좌표는 (x, anchor_y), 지면 미터 좌표는 (mx, my)다.
COORDINATES = ("x", "y", "left", "top", "width", "height", "anchor_y", "mx", "my")
COORDINATE_ORDER = {name: order for order, name in enumerate(COORDINATES)}


class TargetColumns:
    def __init__(self):
        self.index, self.refs, self.keys = {}, [], []
        # 배열에서 내보낸 표적의 마지막 좌표. ID → (항목, COORDINATES 순서의 값)
        self.retired = {}
        self.invalidate()

    def invalidate(self):
        """순서·구성이 낡았음을 표시한다. 표적별 좌표는 다시 만들 때까지 읽을 수 있다."""
        self.entries = self._key = None

    def column_of(self, target_id, entry):
        """같은 항목의 좌표를 보관한 열 번호. 없으면 None이다."""
        column = self.index.get(target_id)
        return column if column is not None and self.refs[column] is entry else None

    def read(self, target_id, entry, names):
        """같은 항목의 좌표 열 값(names 순서). 내보낸 표적은 마지막 좌표를 읽는다. 배열에 없으면 None이다."""
        column = self.column_of(target_id, entry)
        if column is not None:
            return [getattr(self, name).item(column) for name in names]
        held = self.retired.get(target_id)
        if held is not None and held[0] is entry:
            return [held[1][COORDINATE_ORDER[name]] for name in names]
        return None

    def retire(self, keys):
        """배열에서 내보낼 표적의 마지막 좌표를 `retired`에 보관한다. HUD 항목은 건드리지 않는다."""
        for key in keys:
            column = self.index.pop(key, None)
            if column is None:
                continue
            entry = self.refs[column]
            self.refs[column] = None
            self.retired[key] = entry, tuple(getattr(self, name).item(column) for name in COORDINATES)

    def drop(self, target_id):
        """표적의 열과 보관 좌표를 모두 버린다. 항목이 좌표를 직접 갖게 되는 표적에 쓴다."""
        column = self.index.pop(target_id, None)
        if column is not None:
            self.refs[column] = None
        self.retired.pop(target_id, None)

    def matches(self, entries):
        return self.entries is entries and len(entries) == len(self.keys)

    def set_active(self, target_id, active):
        if self.entries is not None:
            column = self.index.get(target_id)
            if column is None:
                self.invalidate()
            else:
                self.active[column] = active

    def sync(self, entries, storage, bodies, targets, is_active, pixels_per_meter, y_scale, *, rebuild):
        """표적 동기화가 끝난 뒤 호출한다. rebuild는 표적 교체·형상 변경을 뜻한다."""
        key = storage.revision, len(entries)
        if rebuild or self.entries is not entries or self._key != key:
            self._rebuild(entries, storage, targets, is_active)
            self._key = key
        living = (bodies["health"] > 0) | bodies["defeat_deferred"]
        rows = np.flatnonzero(living & (self._row_column >= 0))
        columns = self._row_column[rows]
        height, left, top, width, box_height = self._row_geometry[rows].T
        # 기존 경로와 같은 곱셈·덧셈 순서를 지켜 부동소수점 결과를 맞춘다.
        mx, my = bodies["x"][rows], bodies["y"][rows]
        x = mx * pixels_per_meter
        foot = my * pixels_per_meter * y_scale
        center = foot - height
        self.x[columns], self.y[columns] = x, center
        self.left[columns], self.top[columns] = x + left, foot + top
        self.width[columns], self.height[columns] = width, box_height
        has_body = self._row_has_body[rows]
        self.has_body[columns] = has_body
        self.anchor_y[columns] = np.where(has_body, foot + self._row_body_offset[rows], center)
        self.mx[columns], self.my[columns] = mx, my

    def _rebuild(self, entries, storage, targets, is_active):
        # 항목 목록에서 사라졌거나 다른 항목으로 바뀐 보관 좌표를 버린다.
        for key in [key for key, (entry, _) in self.retired.items() if entries.get(key) is not entry]:
            del self.retired[key]
        old_index, old_refs = self.index, self.refs
        old = [getattr(self, name) for name in COORDINATES] if old_index else None
        old_has_body = self.has_body if old_index else None
        self.entries = entries
        self.keys = list(entries)
        self.refs = list(entries.values())
        self.index = {key: column for column, key in enumerate(self.keys)}
        count = len(self.keys)
        # 새 교전 표적은 이어지는 sync가 채운다. 채우지 못한 좌표는 NaN으로 남아 어느 판정에도 들지 않는다.
        values = np.full((len(COORDINATES), count), np.nan)
        has_body = np.zeros(count, bool)
        self.active = np.empty(count, bool)
        kept_columns, kept_sources = [], []
        for column, (key, entry) in enumerate(zip(self.keys, self.refs)):
            self.active[column] = is_active(entry)
            source = old_index.get(key)
            if source is not None and old_refs[source] is entry:
                kept_columns.append(column)
                kept_sources.append(source)
            elif "position" in entry:
                position = entry["position"]
                bounds = entry.get("world_bounds")
                if bounds is None:
                    bounds = (*position, 1, 1)
                body = entry.get("body_position")
                position_m = entry.get("position_m", (np.nan, np.nan))
                values[:, column] = (*position, *bounds, position[1] if body is None else body[1], *position_m)
                has_body[column] = body is not None
        if kept_columns:
            for row, source_values in enumerate(old):
                values[row, kept_columns] = source_values[kept_sources]
            has_body[kept_columns] = old_has_body[kept_sources]
        for name, column_values in zip(COORDINATES, values):
            setattr(self, name, column_values)
        self.has_body = has_body
        self._row_column = np.full(len(storage.views), -1, np.intp)
        self._row_geometry = np.zeros((len(storage.views), 5))
        self._row_body_offset = np.zeros(len(storage.views))
        self._row_has_body = np.zeros(len(storage.views), bool)
        for row, view in enumerate(storage.views):
            target = targets.get(view._key)
            column = self.index.get(view._key)
            if target is not None and column is not None:
                _, height_pixels, left, top, width, height, body_offset = target.geometry
                self._row_column[row] = column
                self._row_geometry[row] = height_pixels, left, top, width, height
                if body_offset is not None:
                    self._row_body_offset[row] = body_offset
                    self._row_has_body[row] = True

    def _offsets(self, keys, origin_x, origin_y, zoom, half_width, half_height):
        columns = np.fromiter(map(self.index.__getitem__, keys), np.intp, len(keys))
        dx = (self.x[columns] - origin_x) * zoom / half_width
        dy = (self.y[columns] - origin_y) * zoom / half_height
        return columns, dx, dy

    def nearest(self, keys, origin_x, origin_y, zoom=1.0, half_width=1.0, half_height=1.0):
        """keys 중 (거리, ID)가 가장 작은 값. 비어 있으면 None이다. 거리는 math.hypot 결과와 같다."""
        if not keys:
            return None
        columns, dx, dy = self._offsets(keys, origin_x, origin_y, zoom, half_width, half_height)
        distances = np.hypot(dx, dy)
        smallest = distances.min()
        close = np.flatnonzero(distances <= smallest + smallest * HYPOT_MARGIN)
        return min((hypot(dx.item(row), dy.item(row)), self.keys[columns.item(row)]) for row in close.tolist())

    def ids_closer_than(self, keys, limit, origin_x, origin_y, zoom=1.0, half_width=1.0, half_height=1.0):
        """keys 중 거리가 limit보다 작은 ID 집합."""
        if not keys:
            return set()
        columns, dx, dy = self._offsets(keys, origin_x, origin_y, zoom, half_width, half_height)
        distances = np.hypot(dx, dy)
        margin = abs(limit) * HYPOT_MARGIN
        found = set(map(self.keys.__getitem__, columns[distances < limit - margin].tolist()))
        for row in np.flatnonzero(np.abs(distances - limit) <= margin).tolist():
            if hypot(dx.item(row), dy.item(row)) < limit:
                found.add(self.keys[columns.item(row)])
        return found

    def visible_ids(self, near_x, near_y, far_x, far_y, half_width, half_height, zoom):
        """near·far는 카메라와 플레이어 중 각 변에서 더 엄격한 기준 좌표다."""
        mask = (self.active
                & ((self.left - near_x) * zoom + half_width < half_width * 2)
                & ((self.top - near_y) * zoom + half_height < half_height * 2)
                & ((self.left - far_x) * zoom + half_width + self.width * zoom > 0)
                & ((self.top - far_y) * zoom + half_height + self.height * zoom > 0))
        return set(map(self.keys.__getitem__, np.flatnonzero(mask).tolist()))

    def radar_contacts(self, px, py, cx, cy, half_width, half_height, zoom, limit, offset_x, offset_y):
        """거리 한도 없이 활성 표적 전체를 준다. 좌표를 아직 채우지 못한 표적은 뺀다."""
        x, y = self.x, self.y
        rows = np.flatnonzero(self.active & np.isfinite(x) & np.isfinite(y))
        x, y = x[rows], y[rows]
        return tuple(map(RadarContact, ((x - px) / limit).tolist(), ((py - y) / limit).tolist(),
                         ((x - cx) * zoom + half_width + offset_x).tolist(),
                         ((y - cy) * zoom + half_height + offset_y).tolist()))
