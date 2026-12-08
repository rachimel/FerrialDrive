"""고속 이동 중 화면 가장자리를 진행 반대로 흐르는 빛줄기. 흑백 집중선이 아니라 가산 합성한 빛으로 속도감을 더한다.

상태 갱신은 창·렌더러와 독립이다. 그리기는 한 프레임의 모든 줄기를 `vertex_triangles` 한 번으로 제출한다.
"""

from ctypes import byref, c_int
from math import atan2, cos, hypot, isfinite, radians, sin
from random import Random

DEFAULTS = {
    # 상태별 초당 생성 수. presentation_state의 run(약출력)·dash(강출력)·boost를 쓴다.
    "spawn_per_second": {"run": 0.0, "dash": 0.0, "boost": 70.0},
    # 상태별 최대 불투명도
    "opacity": {"run": 0.0, "dash": 0.0, "boost": 0.5},
    "length_pixels": [70.0, 190.0],
    # length_pixels는 reference_speed_mps 기준이다. 실제 속도 비율의 length_speed_exponent 제곱만큼 늘이거나 줄인다.
    "reference_speed_mps": 130.0,
    "length_speed_exponent": 0.7,
    "width_pixels": [1.4, 3.0],
    "flow_pixels_per_second": 1900.0,
    "lifetime_seconds": 0.2,
    # 기체 화면 위치에서 이 거리(픽셀) 범위의 진행 반대쪽 부채꼴에서 생성한다. 세로는 지면 투영에 맞춰 vertical_squash로 줄인다.
    "spawn_radius_pixels": [70.0, 240.0],
    "spread_degrees": 70.0,
    "vertical_squash": 0.6,
    "color": "#8FD8FF",
    "max_lines": 120,
}


class SpeedLine:
    __slots__ = ("x", "y", "dx", "dy", "length", "width", "peak", "age", "life")

    def __init__(self, x, y, dx, dy, length, width, peak, life):
        self.x, self.y, self.dx, self.dy = x, y, dx, dy
        self.length, self.width, self.peak = length, width, peak
        self.age, self.life = 0.0, life


class SpeedLines:
    def __init__(self, settings=None, *, seed=47):
        merged = {**DEFAULTS, **(settings or {})}
        self.spawn = dict(merged["spawn_per_second"])
        self.opacity = dict(merged["opacity"])
        self.length_range = tuple(merged["length_pixels"])
        self.reference_speed = merged["reference_speed_mps"]
        self.length_exponent = merged["length_speed_exponent"]
        self.width_range = tuple(merged["width_pixels"])
        self.flow = merged["flow_pixels_per_second"]
        self.lifetime = merged["lifetime_seconds"]
        self.radius_range = tuple(merged["spawn_radius_pixels"])
        self.spread = radians(merged["spread_degrees"])
        self.squash = merged["vertical_squash"]
        self.color = merged["color"]
        self.max_lines = merged["max_lines"]
        values = (*self.spawn.values(), *self.opacity.values(), *self.length_range, *self.width_range,
                  *self.radius_range, self.flow, self.lifetime, self.spread, self.squash, self.length_exponent)
        if (not all(isfinite(value) and value >= 0 for value in values) or self.lifetime <= 0
                or not isfinite(self.reference_speed) or self.reference_speed <= 0
                or any(value > 1 for value in self.opacity.values()) or self.length_range[0] > self.length_range[1]
                or self.width_range[0] > self.width_range[1] or self.radius_range[0] > self.radius_range[1]
                or self.spread > radians(180) or self.squash <= 0
                or type(self.max_lines) is not int or self.max_lines < 0):
            raise ValueError("속도선 생성 수·불투명도(0~1)·길이·폭·흐름 속도·수명·생성 반경·부채꼴 범위 오류")
        self.random = Random(seed)
        self.lines = []
        self._carry = 0.0

    def reset(self):
        self.lines.clear()
        self._carry = 0.0

    def update(self, delta_seconds, movement_state, direction, window_size, center=None, speed_mps=None):
        """direction은 화면 좌표의 진행 방향이다. 줄기는 그 반대로 흐른다. center 주변은 비운다(없으면 화면 중앙).

        speed_mps가 있으면 새 줄기의 길이를 기준 속도 대비 비율로 늘이거나 줄인다."""
        if not isfinite(delta_seconds) or delta_seconds < 0:
            raise ValueError("속도선 갱신 시간은 0 이상의 유한한 초 단위다.")
        for line in self.lines:
            line.age += delta_seconds
            line.x += line.dx * self.flow * delta_seconds
            line.y += line.dy * self.flow * delta_seconds
        self.lines = [line for line in self.lines if line.age < line.life]
        length = hypot(*direction)
        rate = self.spawn.get(movement_state, 0.0)
        if not length or not rate:
            self._carry = 0.0
            return
        flow_x, flow_y = -direction[0] / length, -direction[1] / length
        self._carry += rate * delta_seconds
        width, height = window_size
        peak = self.opacity.get(movement_state, 0.0)
        scale = 1.0
        if speed_mps is not None and isfinite(speed_mps) and speed_mps > 0:
            scale = (speed_mps / self.reference_speed) ** self.length_exponent
        while self._carry >= 1:
            self._carry -= 1
            if len(self.lines) >= self.max_lines:
                continue
            x, y = self._spawn_point(flow_x, flow_y, center or (width / 2, height / 2))
            self.lines.append(SpeedLine(
                x, y, flow_x, flow_y, self.random.uniform(*self.length_range) * scale,
                self.random.uniform(*self.width_range), peak * self.random.uniform(.55, 1.0),
                self.lifetime * self.random.uniform(.75, 1.15)))

    def _spawn_point(self, flow_x, flow_y, center):
        # 기체 뒤(흐름 방향) 부채꼴에서 뽑는다. 줄기가 기체에서 뻗어 나가는 꼬리로 보이게 한다.
        angle = atan2(flow_y, flow_x) + self.random.uniform(-self.spread, self.spread)
        distance = self.random.uniform(*self.radius_range)
        return center[0] + cos(angle) * distance, center[1] + sin(angle) * distance * self.squash

    def vertices(self):
        """머리(흐름 앞쪽)가 밝고 꼬리로 사라지는 마름모꼴 줄기의 (x, y, 색, 불투명도) 꼭짓점."""
        rows = []
        for line in self.lines:
            progress = line.age / line.life
            envelope = min(1.0, progress / .15) * min(1.0, (1 - progress) / .45)
            alpha = line.peak * envelope
            if alpha <= 1 / 255:
                continue
            fx, fy, nx, ny = line.dx, line.dy, -line.dy, line.dx
            half, side = line.length / 2, line.width / 2
            head = (line.x + fx * half, line.y + fy * half)
            tail = (line.x - fx * half, line.y - fy * half)
            mid = (line.x + fx * half * .55, line.y + fy * half * .55)
            left = (mid[0] + nx * side, mid[1] + ny * side)
            right = (mid[0] - nx * side, mid[1] - ny * side)
            rows.extend(((*head, self.color, alpha * .5), (*left, self.color, alpha), (*right, self.color, alpha),
                         (*left, self.color, alpha), (*tail, self.color, 0.0), (*right, self.color, alpha)))
        return rows

    def draw(self, renderer):
        rows = self.vertices()
        if not rows:
            return
        pico = renderer.pico
        renderer.flush_batch()
        previous = c_int()
        pico.SDL_GetRenderDrawBlendMode(pico.renderer, byref(previous))
        pico.SDL_SetRenderDrawBlendMode(pico.renderer, pico.SDL_BLENDMODE_ADD)
        try:
            renderer.vertex_triangles(rows)
        finally:
            pico.SDL_SetRenderDrawBlendMode(pico.renderer, previous.value)
