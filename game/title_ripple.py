"""타이틀 메뉴의 호버 위치에서 퍼지는 스캔 파문.

좌표와 길이는 1920×1080 기준 px, 시간은 초다. 지도는 `levels()`로 밝기를 더하고, 빈 곳에서도 파문이
보이도록 옅은 고리 하나를 따로 그린다.
"""

from math import cos, sin, tau

import numpy as np


RIPPLE_SPEED = 1750
RIPPLE_SECONDS = 1.25
# 앞머리의 부드러운 폭과, 지나간 자리의 잔광이 줄어드는 거리.
RIPPLE_FRONT, RIPPLE_TRAIL = 95, 330
# 수명 중 이 비율부터 전체 세기가 줄어든다.
RIPPLE_FADE_FROM = .45
MAX_RIPPLES = 3
# 옅은 고리의 반 폭과 불투명도.
RING_HALF_WIDTH, RING_OPACITY = 70, .085
RING_SEGMENTS = 72


def _strength(age):
    """수명 후반에 0까지 줄어드는 세기."""
    value = min(1.0, max(0.0, (age / RIPPLE_SECONDS - RIPPLE_FADE_FROM) / (1 - RIPPLE_FADE_FROM)))
    return 1 - value * value * (3 - 2 * value)


class ScanRipples:
    def __init__(self):
        # [원점 x, 원점 y, 나이(초)]
        self.active = []

    def spawn(self, x, y):
        self.active.append([x, y, 0.0])
        del self.active[:-MAX_RIPPLES]

    def update(self, dt):
        for ripple in self.active:
            ripple[2] += dt
        self.active[:] = [ripple for ripple in self.active if ripple[2] < RIPPLE_SECONDS]

    def clear(self):
        self.active.clear()

    def levels(self, points):
        """(N, 2) 화면 좌표마다 0~1의 추가 밝기. 겹치면 가장 밝은 값을 쓴다."""
        result = np.zeros(len(points))
        for x, y, age in self.active:
            distance = np.hypot(points[:, 0] - x, points[:, 1] - y)
            behind = age * RIPPLE_SPEED - distance
            value = np.where(behind >= 0, np.exp(-behind / RIPPLE_TRAIL), np.exp(-(behind / RIPPLE_FRONT) ** 2))
            np.maximum(result, value * _strength(age), out=result)
        return result

    def draw_rings(self, r, width, height, color):
        sx, sy = width / 1920, height / 1080
        directions = [(cos(tau * i / RING_SEGMENTS), sin(tau * i / RING_SEGMENTS)) for i in range(RING_SEGMENTS + 1)]
        for x, y, age in self.active:
            radius = age * RIPPLE_SPEED
            # 시작 직후에는 서서히 나타난다.
            opacity = RING_OPACITY * _strength(age) * min(1.0, age / .08)
            if opacity <= 0:
                continue
            peak = r.rgba(color, opacity)
            clear = (*peak[:3], 0)
            inner, outer = max(0.0, radius - RING_HALF_WIDTH), radius + RING_HALF_WIDTH * .45
            for first, second in zip(directions, directions[1:]):
                for near, far, near_color, far_color in ((inner, radius, clear, peak), (radius, outer, peak, clear)):
                    points = tuple(((x + dx * length) * sx, (y + dy * length) * sy)
                                   for (dx, dy), length in ((first, near), (first, far), (second, far),
                                                            (second, near)))
                    r._geometry_polygon(points, peak, colors=(near_color, far_color, far_color, near_color))
