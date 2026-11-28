"""피해 숫자의 고정 크기 셀과 축별 점유 범위. 좌표는 이동 폭을 포함한 화면 픽셀이다."""

from math import floor


CELL = 64
MAX_SPAN = 16


class PopupSpace:
    def __init__(self):
        self.cells = {}
        self.columns = {}
        self.rows = {}
        self.bounds = None
        self.large = None

    @staticmethod
    def _union(a, b):
        if a is None:
            return b
        return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])

    @staticmethod
    def _extend(bands, start, end, low, high):
        for key in range(start, end + 1):
            old = bands.get(key)
            bands[key] = (min(low, old[0]), max(high, old[1])) if old else (low, high)

    def add(self, rect):
        left, top = rect.x, rect.y
        right, bottom = left + rect.width, top + rect.height
        box = left, top, right, bottom
        self.bounds = self._union(self.bounds, box)
        x0, x1 = floor(left / CELL), floor(right / CELL)
        y0, y1 = floor(top / CELL), floor(bottom / CELL)
        if x1 - x0 >= MAX_SPAN or y1 - y0 >= MAX_SPAN:
            self.large = self._union(self.large, box)
            return
        self._extend(self.columns, x0, x1, top, bottom)
        self._extend(self.rows, y0, y1, left, right)
        for col in range(x0, x1 + 1):
            for row in range(y0, y1 + 1):
                bucket = self.cells.setdefault((col, row), [])
                if len(bucket) < 12:
                    bucket.append(box)
                else:
                    bucket[-1] = self._union(bucket[-1], box)

    def blocked(self, cx, top, width, height, gap):
        if self.bounds is None:
            return False
        left, right = cx - width / 2 - gap, cx + width / 2 + gap
        upper, lower = top - gap, top + height + gap
        x0, x1 = floor(left / CELL), floor(right / CELL)
        y0, y1 = floor(upper / CELL), floor(lower / CELL)
        huge = x1 - x0 >= MAX_SPAN or y1 - y0 >= MAX_SPAN
        special = self.bounds if huge else self.large
        if special and left < special[2] and right > special[0] and upper < special[3] and lower > special[1]:
            return True
        if not huge:
            for x in range(x0, x1 + 1):
                for y in range(y0, y1 + 1):
                    for l, t, r, b in self.cells.get((x, y), ()):
                        if left < r and right > l and upper < b and lower > t:
                            return True
        return False

    def limits(self, cx, top, width, height, gap):
        """빈 위치면 None, 아니면 위·아래·왼쪽·오른쪽으로 바로 빠져나갈 경계를 반환한다."""
        if self.bounds is None:
            return None
        half = width * .5
        left, right = cx - half - gap, cx + half + gap
        upper, lower = top - gap, top + height + gap
        x0, x1 = floor(left / CELL), floor(right / CELL)
        y0, y1 = floor(upper / CELL), floor(lower / CELL)
        huge = x1 - x0 >= MAX_SPAN or y1 - y0 >= MAX_SPAN
        special = self.bounds if huge else self.large
        large_hit = special and left < special[2] and right > special[0] and upper < special[3] and lower > special[1]
        horizontal = []
        vertical = []
        if not huge and any((x, y) in self.cells for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)):
            horizontal = [self.rows[y] for y in range(y0, y1 + 1) if y in self.rows]
            vertical = [self.columns[x] for x in range(x0, x1 + 1) if x in self.columns]
            if (all(upper >= b or lower <= a for a, b in vertical)
                    or all(left >= b or right <= a for a, b in horizontal)):
                horizontal.clear()
                vertical.clear()
        if large_hit:
            horizontal.append((self.bounds[0], self.bounds[2]))
            vertical.append((self.bounds[1], self.bounds[3]))
        if not vertical:
            return None
        # 큰 사각형이 근처에 없어도 점프 목적지에 걸칠 수 있어서 경계에 포함한다.
        if self.large and not large_hit:
            horizontal.append((self.large[0], self.large[2]))
            vertical.append((self.large[1], self.large[3]))
        pad = gap + 0.000001
        return (min(a for a, b in vertical) - height - pad, max(b for a, b in vertical) + pad,
                min(a for a, b in horizontal) - half - pad, max(b for a, b in horizontal) + half + pad)
