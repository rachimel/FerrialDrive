"""교전 표적의 좌표·화면 경계·활성 여부를 HUD dict 순서의 연속 배열로 보관한다.

시야·레이더 접촉, 거리 교체 판정, 커서 최근접 선택이 이 배열을 읽는다.

dict가 원본이다. 좌표는 교전 동기화 직후 적 저장소에서 갱신하고,
활성 여부는 HUD의 체력·처치 보류 쓰기 지점에서 갱신한다.
"""

from math import hypot
import os

import numpy as np

from .state import RadarContact


DEFAULT_BACKEND = "columns"
# NumPy hypot과 math.hypot은 마지막 자리가 다를 수 있다. 이 상대 폭 안의 값은 math.hypot으로 다시 계산한다.
HYPOT_MARGIN = 1e-9


def create_target_columns():
    backend = os.environ.get("FDRIVE_TARGET_BACKEND", DEFAULT_BACKEND)
    if backend not in ("dict", "columns"):
        raise ValueError("FDRIVE_TARGET_BACKEND는 dict 또는 columns다.")
    return TargetColumns() if backend == "columns" else None


class TargetColumns:
    def __init__(self):
        self.invalidate()

    def invalidate(self):
        self.entries = self._key = None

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
        x = bodies["x"][rows] * pixels_per_meter
        foot = bodies["y"][rows] * pixels_per_meter * y_scale
        self.x[columns], self.y[columns] = x, foot - height
        self.left[columns], self.top[columns] = x + left, foot + top
        self.width[columns], self.height[columns] = width, box_height

    def _rebuild(self, entries, storage, targets, is_active):
        self.entries = entries
        self.keys = list(entries)
        self.index = {key: column for column, key in enumerate(self.keys)}
        count = len(self.keys)
        geometry = np.empty((count, 6))
        self.active = np.empty(count, bool)
        for column, (key, entry) in enumerate(entries.items()):
            bounds = entry.get("world_bounds")
            if bounds is None:
                bounds = (*entry["position"], 1, 1)
            geometry[column] = (*entry["position"], *bounds)
            self.active[column] = is_active(entry)
        self.x, self.y, self.left, self.top, self.width, self.height = geometry.T.copy()
        self._row_column = np.full(len(storage.views), -1, np.intp)
        self._row_geometry = np.zeros((len(storage.views), 5))
        for row, view in enumerate(storage.views):
            target = targets.get(view._key)
            column = self.index.get(view._key)
            if target is not None and column is not None:
                _, height_pixels, left, top, width, height, _ = target.geometry
                self._row_column[row] = column
                self._row_geometry[row] = height_pixels, left, top, width, height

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

    def radar_contacts(self, px, py, cx, cy, half_width, half_height, zoom, limit, extent, offset_x, offset_y):
        x, y = self.x, self.y
        rows = np.flatnonzero(self.active & (np.abs(x - px) <= extent) & (np.abs(y - py) <= extent))
        x, y = x[rows], y[rows]
        return tuple(map(RadarContact, ((x - px) / limit).tolist(), ((py - y) / limit).tolist(),
                         ((x - cx) * zoom + half_width + offset_x).tolist(),
                         ((y - cy) * zoom + half_height + offset_y).tolist()))
