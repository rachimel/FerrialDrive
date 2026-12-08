"""대시·부스트 중 화면에 더하는 가산 광선. 흑백 집중선이 아니라 검 효과처럼 빛을 더하는 표현으로 속도감을 준다.

style에 따라 줄기의 생성 위치와 움직임이 다르다.
- flow: 화면 가장자리에서 진행 반대로 흐른다. 깊이마다 속도·길이·굵기·밝기가 달라 시차가 난다.
- world: 지면에 고정된다. 줄기는 스스로 움직이지 않고 카메라가 지나가며 흐른다(scroll_pixels).
- radial: 기체 주변에서 바깥으로 퍼진다. 상태가 시작되는 순간에 몰린다.

상태 갱신은 창·렌더러와 독립이다. 그리기는 한 프레임의 모든 줄기를 `vertex_triangles` 한 번으로 제출한다.
"""

from ctypes import byref, c_int
from math import atan2, cos, hypot, isfinite, pi, radians, sin
from random import Random

STYLES = ("flow", "world", "radial")

# 보이는 구간의 단면 (위치 0=꼬리·1=머리, 폭 비율, 밝기 비율). 폭은 양 끝에서 0이고 밝기는 꼬리에서 머리로 오를수록 세진다.
SEGMENTS = 8
_PROFILE = tuple((i / SEGMENTS, sin(pi * i / SEGMENTS) ** .6, sin(pi / 2 * (i / SEGMENTS) ** .8))
                 for i in range(SEGMENTS + 1))
# 줄기의 생애. 머리가 수명의 HEAD_END까지 빠르게 뻗고, 꼬리가 TAIL_START부터 따라붙어 머리와 만나면 사라진다.
# 머리·꼬리·이동 모두 ease-out(처음에 빠르고 끝에 잦아든다)이며 전체를 같은 비율로 흐리게 하지 않는다.
HEAD_END, TAIL_START = .35, .3
MIN_VISIBLE_PIXELS = 2.0

DEFAULTS = {
    "style": "flow",
    # 상태별 초당 생성 수. presentation_state의 run(약출력)·dash(강출력)·boost를 쓴다. burst가 0이 아니면 시작에 몰린다.
    "spawn_per_second": {"run": 0.0, "dash": 0.0, "boost": 220.0},
    # 상태별 최대 불투명도
    "opacity": {"run": 0.0, "dash": 0.0, "boost": 0.85},
    # 길이는 짧은 쪽에 몰리도록 u ** length_power로 고른다. 긴 줄기는 드물다.
    "length_pixels": [60.0, 300.0],
    "length_power": 2.0,
    # length_pixels는 reference_speed_mps 기준이다. 실제 속도 비율의 length_speed_exponent 제곱만큼 늘이거나 줄인다.
    "reference_speed_mps": 130.0,
    "length_speed_exponent": 0.5,
    "width_pixels": [1.0, 2.6],
    "flow_pixels_per_second": 2200.0,
    "lifetime_seconds": 0.24,
    # 상태가 바뀐 뒤 burst_seconds 동안 생성 수가 sustain_ratio까지 부드럽게 줄어든다. 0이면 일정하다.
    "burst_seconds": 0.3,
    "sustain_ratio": 0.25,
    "angle_jitter_degrees": 2.5,
    # 줄기는 돌지 않는다. 현재 흐름 방향과 이 각도 넘게 어긋난 줄기는 수명이 retire_speed배 빨라져 꼬리가 따라붙어 접히며 사라진다.
    "retire_angle_degrees": 25.0,
    "retire_speed": 5.0,
    # flow: 깊이 계수 범위. 클수록 가깝다(빠르고 길고 굵고 옅다).
    "depth_range": [0.55, 1.0],
    # flow: 기체 화면 위치에서 이 비율(반폭·반높이 기준) 안쪽 타원에는 만들지 않는다.
    "clear_radius": 0.8,
    # world: 기체 주변 지면 타원의 반경(픽셀). 세로는 vertical_squash로 줄인다.
    "ground_radius_pixels": [140.0, 760.0],
    "vertical_squash": 0.6,
    # radial: 기체에서 줄기가 시작하는 거리 범위(픽셀)
    "ring_pixels": [150.0, 420.0],
    "color": "#DFF3FF",
    "max_lines": 140,
}


class SpeedLine:
    __slots__ = ("x", "y", "dx", "dy", "length", "width", "peak", "age", "life", "speed", "anchored")

    def __init__(self, x, y, dx, dy, length, width, peak, life, speed=0.0, anchored=False):
        self.x, self.y, self.dx, self.dy = x, y, dx, dy
        self.length, self.width, self.peak = length, width, peak
        self.age, self.life = 0.0, life
        self.speed, self.anchored = speed, anchored


class SpeedLines:
    def __init__(self, settings=None, *, seed=47):
        merged = {**DEFAULTS, **(settings or {})}
        self.style = merged["style"]
        self.spawn = dict(merged["spawn_per_second"])
        self.opacity = dict(merged["opacity"])
        self.length_range = tuple(merged["length_pixels"])
        self.length_power = merged["length_power"]
        self.reference_speed = merged["reference_speed_mps"]
        self.length_exponent = merged["length_speed_exponent"]
        self.width_range = tuple(merged["width_pixels"])
        self.flow = merged["flow_pixels_per_second"]
        self.lifetime = merged["lifetime_seconds"]
        self.burst = merged["burst_seconds"]
        self.sustain = merged["sustain_ratio"]
        self.jitter = radians(merged["angle_jitter_degrees"])
        self.retire_angle = radians(merged["retire_angle_degrees"])
        self.retire_speed = merged["retire_speed"]
        self.depth_range = tuple(merged["depth_range"])
        self.clear_radius = merged["clear_radius"]
        self.ground_range = tuple(merged["ground_radius_pixels"])
        self.squash = merged["vertical_squash"]
        self.ring_range = tuple(merged["ring_pixels"])
        self.color = merged["color"]
        self.max_lines = merged["max_lines"]
        values = (*self.spawn.values(), *self.opacity.values(), *self.length_range, *self.width_range,
                  *self.depth_range, *self.ground_range, *self.ring_range, self.length_power, self.flow,
                  self.lifetime, self.burst, self.sustain, self.jitter, self.retire_angle, self.retire_speed,
                  self.clear_radius, self.squash, self.length_exponent)
        if (self.style not in STYLES or not all(isfinite(value) and value >= 0 for value in values)
                or self.lifetime <= 0 or self.length_power <= 0 or self.squash <= 0 or self.sustain > 1
                or self.retire_angle > pi or self.retire_speed < 1
                or not isfinite(self.reference_speed) or self.reference_speed <= 0
                or any(value > 1 for value in self.opacity.values()) or self.length_range[0] > self.length_range[1]
                or self.width_range[0] > self.width_range[1] or self.depth_range[0] > self.depth_range[1]
                or self.ground_range[0] > self.ground_range[1] or self.ring_range[0] > self.ring_range[1]
                or type(self.max_lines) is not int or self.max_lines < 0):
            raise ValueError("속도선 스타일·생성 수·불투명도(0~1)·길이·폭·흐름 속도·수명·시작 몰림·범위 오류")
        self.random = Random(seed)
        self.lines = []
        self._carry = 0.0
        self._state = None
        self._state_age = 0.0

    def reset(self):
        self.lines.clear()
        self._carry = 0.0
        self._state, self._state_age = None, 0.0

    def burst_scale(self):
        """현재 상태가 시작된 뒤 경과 시간에 따른 생성 수 배율. 시작에 1, burst_seconds 뒤에 sustain_ratio다."""
        if self.burst <= 0:
            return 1.0
        remaining = max(0.0, 1.0 - self._state_age / self.burst)
        return self.sustain + (1.0 - self.sustain) * remaining * remaining

    def update(self, delta_seconds, movement_state, direction, window_size, center=None, speed_mps=None,
               scroll_pixels=(0.0, 0.0)):
        """direction은 화면 좌표의 진행 방향이다. flow·world 줄기는 그 반대로 향한다. center는 기체의 화면 위치다(없으면 화면 중앙).

        speed_mps가 있으면 새 줄기의 길이를 기준 속도 대비 비율로 늘이거나 줄인다.
        scroll_pixels는 이번 갱신에서 카메라 이동 때문에 화면 속 지면이 움직인 양이다. world 줄기에 적용한다."""
        if not isfinite(delta_seconds) or delta_seconds < 0:
            raise ValueError("속도선 갱신 시간은 0 이상의 유한한 초 단위다.")
        if movement_state != self._state:
            self._state, self._state_age = movement_state, 0.0
        else:
            self._state_age += delta_seconds
        length = hypot(*direction)
        flow_x, flow_y = (-direction[0] / length, -direction[1] / length) if length else (0.0, 0.0)
        retire = bool(length) and self.style != "radial"
        retire_cos = cos(self.retire_angle)
        for line in self.lines:
            # 줄기는 돌지 않는다. 진행 방향이 크게 꺾였으면 옛 방향 줄기는 빨리 늙어 접히며 사라진다.
            fast = retire and line.dx * flow_x + line.dy * flow_y < retire_cos
            # 이동 속도는 수명 동안 ease-out(처음 빠르고 끝에 느려진다). 총 이동 거리는 speed * life로 일정하다.
            remaining = max(0.0, 1.0 - line.age / line.life)
            step = line.speed * 3.0 * remaining * remaining * delta_seconds
            line.age += delta_seconds * (self.retire_speed if fast else 1.0)
            line.x += line.dx * step
            line.y += line.dy * step
            if line.anchored:
                line.x += scroll_pixels[0]
                line.y += scroll_pixels[1]
        self.lines = [line for line in self.lines if line.age < line.life]
        rate = self.spawn.get(movement_state, 0.0)
        if not length or not rate:
            self._carry = 0.0
            return
        self._carry += rate * self.burst_scale() * delta_seconds
        width, height = window_size
        center = center or (width / 2, height / 2)
        peak = self.opacity.get(movement_state, 0.0)
        scale = 1.0
        if speed_mps is not None and isfinite(speed_mps) and speed_mps > 0:
            scale = (speed_mps / self.reference_speed) ** self.length_exponent
        while self._carry >= 1:
            self._carry -= 1
            if len(self.lines) >= self.max_lines:
                continue
            self.lines.append(self._make_line(flow_x, flow_y, width, height, center, peak, scale))

    def _make_line(self, flow_x, flow_y, width, height, center, peak, scale):
        rand = self.random
        low, high = self.length_range
        size = (low + (high - low) * rand.random() ** self.length_power) * scale
        thickness = rand.uniform(*self.width_range)
        alpha = peak * rand.uniform(.55, 1.0)
        life = self.lifetime * rand.uniform(.75, 1.15)
        if self.style == "radial":
            angle = rand.uniform(0.0, 6.283185307179586)
            radius = rand.uniform(*self.ring_range)
            x = center[0] + cos(angle) * radius
            y = center[1] + sin(angle) * radius * self.squash
            ux, uy = x - center[0], y - center[1]
            norm = hypot(ux, uy) or 1.0
            return SpeedLine(x, y, ux / norm, uy / norm, size, thickness, alpha, life, self.flow * rand.uniform(.6, 1.0))
        angle = atan2(flow_y, flow_x) + rand.uniform(-self.jitter, self.jitter)
        dx, dy = cos(angle), sin(angle)
        if self.style == "world":
            theta, radius = rand.uniform(0.0, 6.283185307179586), rand.uniform(*self.ground_range)
            x, y = center[0] + cos(theta) * radius, center[1] + sin(theta) * radius * self.squash
            return SpeedLine(x, y, dx, dy, size, thickness, alpha, life * 1.4, 0.0, True)
        depth = rand.uniform(*self.depth_range)
        x, y = self._edge_point(width, height, center)
        return SpeedLine(x, y, dx, dy, size * (.6 + .8 * depth), thickness * depth,
                         alpha * (1.15 - .55 * depth), life, self.flow * depth)

    def _edge_point(self, width, height, center):
        # 기체 주변 타원 밖에서 고르게 뽑는다. 화면을 조금 넘어선 곳도 허용해 들어오는 줄기를 만든다.
        for _ in range(64):
            x, y = self.random.uniform(-.1, 1.1) * width, self.random.uniform(-.1, 1.1) * height
            nx, ny = (x - center[0]) / (width / 2), (y - center[1]) / (height / 2)
            if hypot(nx, ny) > self.clear_radius:
                return x, y
        return x, y

    @staticmethod
    def visible_span(progress):
        """수명 진행도(0~1)에서 줄기 전체 길이 중 보이는 구간 (꼬리 위치, 머리 위치). 0=꼬리 끝·1=머리 끝이다."""
        grow = min(1.0, progress / HEAD_END)
        head = 1.0 - (1.0 - grow) ** 3
        follow = min(1.0, max(0.0, (progress - TAIL_START) / (1.0 - TAIL_START)))
        return head * (1.0 - (1.0 - follow) ** 3), head

    def vertices(self):
        """머리가 빠르게 뻗고 꼬리가 따라붙어 짧아지다 사라지는 방추형 줄기의 (x, y, 색, 불투명도) 꼭짓점.

        보이는 구간을 SEGMENTS개로 나누고, 폭 방향은 가장자리(0)·중심(밝음)·가장자리(0)의 세 꼭짓점으로
        그려 가장자리가 부드럽게 사라진다. 폭은 양 끝에서 0으로 가늘어진다. 전체 알파를 줄이지 않는다."""
        rows = []
        for line in self.lines:
            tail, head = self.visible_span(line.age / line.life)
            if (head - tail) * line.length < MIN_VISIBLE_PIXELS or line.peak <= 1 / 255:
                continue
            alpha = line.peak
            fx, fy, nx, ny = line.dx, line.dy, -line.dy, line.dx
            start_x, start_y = line.x - fx * line.length / 2, line.y - fy * line.length / 2
            side = line.width / 2
            stations = []
            for index, (u, shape, bright) in enumerate(_PROFILE):
                t = tail + (head - tail) * u
                x, y = start_x + fx * line.length * t, start_y + fy * line.length * t
                w, a = side * shape, alpha * bright
                stations.append(((x + nx * w, y + ny * w), (x, y), (x - nx * w, y - ny * w), a))
            for (l0, c0, r0, a0), (l1, c1, r1, a1) in zip(stations, stations[1:]):
                color = self.color
                rows.extend(((*l0, color, 0.0), (*c0, color, a0), (*l1, color, 0.0),
                             (*c0, color, a0), (*c1, color, a1), (*l1, color, 0.0),
                             (*c0, color, a0), (*r0, color, 0.0), (*c1, color, a1),
                             (*r0, color, 0.0), (*r1, color, 0.0), (*c1, color, a1)))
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
