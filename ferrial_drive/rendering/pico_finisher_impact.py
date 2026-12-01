"""결정타 강조선(가산)과 피니셔 레터박스(알파)를 NumPy 정점으로 만들어 각각 한 번에 제출한다.

검 충격파와 같이 빛만 더한다. 바닥 파면 → 발광선 → 주 검광 순으로 쌓는다.
길이·폭은 확대 전 픽셀이다.
"""

import ctypes as ct
from math import cos, sin

import numpy as np

from ferrial_drive.combat.finisher_impact import FINISHER_IMPACT_SECONDS
from .pico_finisher_slash import VERTEX_DTYPE


WHITE = (255, 255, 255)
HOT = (255, 226, 170)
GOLD = (255, 168, 72)
EMBER = (255, 96, 28)
LETTERBOX_COLOR = (6, 8, 14)

# 선의 단면: (길이 위치, 폭 비율, 밝기 비율). 앞쪽이 가장 굵고 밝으며 꼬리는 사라진다.
LINE_PROFILE = np.array(((0., 0., 0.), (.4, .45, .4), (.76, 1., 1.), (.92, .62, 1.), (1., 0., 0.)))
# 발광선. 겉 번짐은 폭 배율과 밝기
RAY_SECONDS = .62
RAY_GLOW_WIDTH, RAY_GLOW_ALPHA = 3.4, .42
# 주 검광. 층은 (반폭, 색, 알파)
MAIN_SECONDS = .7
MAIN_BACK_LENGTH, MAIN_FRONT_LENGTH = 700, 1600
MAIN_REACH_SECONDS = .06
MAIN_LAYERS = ((46, EMBER, .5), (19, GOLD, .9), (6.4, WHITE, 1.))
# 바닥 파면: 휩쓸기 범위까지 한 번 지나가는 얇은 빛띠. 안쪽으로 길게, 바깥은 짧게 사라진다.
GROUND_SECONDS = 1.0
GROUND_GROW_SECONDS = .46
# 파면은 (지연, 밝기). 뒤따르는 옅은 파면이 여운을 남긴다.
GROUND_WAVES = ((0., 1.), (.2, .5))
GROUND_SEGMENTS = 96
GROUND_TRAIL, GROUND_EDGE = 110, 24
# 옅어지면서 파면이 안팎으로 번져 뭉개지는 배율의 증가분과 시작 위치(파면 수명 비율)
GROUND_SMEAR, GROUND_SMEAR_START = 2.6, .22
GROUND_CORE_SCALE = .2
GROUND_ALPHA, GROUND_CORE_ALPHA = .42, .8
# 접점 섬광: (반지름, 색, 알파)
FLASH_SECONDS = .26
FLASH_SEGMENTS = 28
FLASH_GLOWS = ((200, EMBER, .45), (92, HOT, .8), (38, WHITE, 1.))
# 남는 불티. 처음 속도에서 지수로 감속하고 천천히 떨어진다.
EMBER_DRAG = 3.4
EMBER_TAIL_SECONDS = .05


def _smooth(value):
    value = np.clip(value, 0., 1.)
    return value * value * (3 - 2 * value)


def _ease_out(value, power=3):
    return 1 - (1 - np.clip(value, 0., 1.)) ** power


def triangles(points, color, alpha):
    """(삼각형, 3, 2) 좌표를 정점 배열로 바꾼다. color는 (삼각형, 3) 또는 공통, alpha는 (삼각형, 3)이다."""
    count = len(points)
    result = np.zeros(count * 3, dtype=VERTEX_DTYPE)
    result["x"] = points[..., 0].ravel()
    result["y"] = points[..., 1].ravel()
    rgb = np.broadcast_to(np.asarray(color), (count, 3))
    for channel, name in enumerate(("red", "green", "blue")):
        result[name] = np.repeat(rgb[:, channel], 3)
    result["alpha"] = np.rint(255 * np.clip(np.broadcast_to(alpha, (count, 3)), 0, 1)).ravel()
    return result


def soft_strip(left, spine, right, color, alpha):
    """가운데 선이 밝고 양 가장자리가 투명한 띠. 좌표는 (띠, 마디, 2), alpha는 (띠, 마디)다."""
    count, segments = spine.shape[0], spine.shape[1] - 1
    rgb = np.repeat(np.broadcast_to(np.asarray(color), (count, 3)), segments, axis=0)
    first, second = alpha[:, :-1], alpha[:, 1:]
    clear = np.zeros_like(first)
    points, alphas = [], []
    for edge in (left, right):
        a, b = spine[:, :-1], spine[:, 1:]
        c, d = edge[:, 1:], edge[:, :-1]
        for corners, values in (((a, b, c), (first, second, clear)), ((a, c, d), (first, clear, clear))):
            points.append(np.stack(corners, axis=2).reshape(-1, 3, 2))
            alphas.append(np.stack(values, axis=2).reshape(-1, 3))
    return triangles(np.concatenate(points), np.tile(rgb, (len(points), 1)), np.concatenate(alphas))


def lines(origin, angles, starts, ends, widths, color, alpha):
    """타격점에서 각 방향으로 뻗는 부드러운 선."""
    axis = np.stack((np.cos(angles), np.sin(angles)), axis=-1)[:, None, :]
    normal = np.stack((-axis[..., 1], axis[..., 0]), axis=-1)
    along = starts[:, None] + (ends - starts)[:, None] * LINE_PROFILE[:, 0]
    spine = origin + axis * along[..., None]
    side = normal * (widths[:, None] * LINE_PROFILE[:, 1])[..., None]
    return soft_strip(spine + side, spine, spine - side, color, alpha[:, None] * LINE_PROFILE[:, 2])


def _rays(burst, point, zoom, age):
    rows = burst.rays
    local = age - rows[:, 4]
    alive = (local >= 0) & (local < RAY_SECONDS)
    if not alive.any():
        return []
    rows, local = rows[alive], local[alive]
    u = local / RAY_SECONDS
    head = (rows[:, 1] + rows[:, 2] * _ease_out(u * 3.4) + 90 * u) * zoom
    tail = (rows[:, 1] + rows[:, 2] * _smooth((u - .18) / .82) * .94) * zoom
    width = rows[:, 3] * zoom * (1 - u) ** .8
    alpha = 1 - _smooth((u - .45) / .55)
    color = np.rint(np.asarray(GOLD) + (np.asarray(HOT) - np.asarray(GOLD)) * rows[:, 5:6])
    return [lines(point, rows[:, 0], tail, head, width * RAY_GLOW_WIDTH, EMBER, alpha * RAY_GLOW_ALPHA),
            lines(point, rows[:, 0], tail, head, width, color, alpha),
            lines(point, rows[:, 0], tail + (head - tail) * .45, head, width * .4, WHITE, alpha)]


def _main_blade(burst, point, zoom, age):
    if not burst.slash or age >= MAIN_SECONDS:
        return []
    u = age / MAIN_SECONDS
    reach = float(_ease_out(age / MAIN_REACH_SECONDS))
    leave = float(_smooth((u - .3) / .7))
    # 뒤에서 앞으로 지나간다. 꼬리가 앞끝을 따라 빠진다.
    start = (-MAIN_BACK_LENGTH * reach * (1 - leave) + MAIN_FRONT_LENGTH * leave * .55) * zoom
    end = MAIN_FRONT_LENGTH * zoom * reach * (1 + .12 * u)
    return [lines(point, np.array((burst.cut,)), np.array((start,)), np.array((end,)),
                  np.array((width * zoom * (1 - u) ** (.9 + .3 * index),)), color,
                  np.array((strength * (1 - u * u),)))
            for index, (width, color, strength) in enumerate(MAIN_LAYERS)]


def _embers(burst, point, zoom, age):
    rows = burst.embers
    local = age - rows[:, 4]
    alive = (local >= 0) & (local < rows[:, 2])
    if not alive.any():
        return []
    rows, local = rows[alive], local[alive]
    k = local / rows[:, 2]
    heading = np.stack((np.cos(rows[:, 0]), np.sin(rows[:, 0])), axis=-1)

    def position(times):
        travel = rows[:, 1] * (1 - np.exp(-EMBER_DRAG * times)) / EMBER_DRAG
        offset = heading * travel[:, None]
        offset[:, 1] += rows[:, 5] * times * times
        return point + offset * zoom

    head = position(local)
    movement = head - position(np.maximum(0, local - EMBER_TAIL_SECONDS))
    length = np.hypot(movement[:, 0], movement[:, 1])
    angles = np.arctan2(movement[:, 1], movement[:, 0])
    alpha = 1 - _smooth((k - .4) / .6)
    width = rows[:, 3] * zoom * (1 - .5 * k)
    along = np.maximum(length, width * 3)[:, None] * LINE_PROFILE[:, 0] - np.maximum(length, width * 3)[:, None]
    axis = np.stack((np.cos(angles), np.sin(angles)), axis=-1)[:, None, :]
    normal = np.stack((-axis[..., 1], axis[..., 0]), axis=-1)
    spine = head[:, None, :] + axis * (along + width[:, None])[..., None]
    side = normal * (width[:, None] * LINE_PROFILE[:, 1])[..., None]
    values = alpha[:, None] * LINE_PROFILE[:, 2]
    return [soft_strip(spine + side * 2.6, spine, spine - side * 2.6, EMBER, values * .5),
            soft_strip(spine + side, spine, spine - side, HOT, values)]


def _ground(burst, center, zoom, age):
    return [layer for delay, brightness in GROUND_WAVES
            for layer in _ground_wave(burst, center, zoom, age - delay, brightness)]


def _ground_wave(burst, center, zoom, age, brightness):
    if not 0 <= age < GROUND_SECONDS - GROUND_WAVES[-1][0]:
        return []
    u = age / (GROUND_SECONDS - GROUND_WAVES[-1][0])
    spread = float(_ease_out(age / GROUND_GROW_SECONDS, 4)) * (1 + .05 * u)
    angles = np.linspace(0, 2 * np.pi, GROUND_SEGMENTS + 1)
    unit = np.stack((np.cos(angles), np.sin(angles)), axis=-1)
    ring = center + unit * np.array(burst.radius) * zoom * spread
    # 띠 두께도 바닥에 눕힌 비율을 따른다.
    flat = unit * np.array((1., burst.radius[1] / burst.radius[0])) * zoom
    # 베는 방향 쪽 파면이 가장 밝아 휩쓴 방향이 읽힌다.
    heading = np.array((cos(burst.cut), sin(burst.cut)))
    weight = .35 + .65 * np.clip(unit @ heading * .5 + .5, 0, 1) ** 1.6
    fade = (1 - _smooth((u - .35) / .65)) * weight
    smear = 1 + GROUND_SMEAR * float(_smooth((u - GROUND_SMEAR_START) / (1 - GROUND_SMEAR_START)))
    layers = []
    for scale, color, strength in ((1., GOLD, GROUND_ALPHA), (GROUND_CORE_SCALE, HOT, GROUND_CORE_ALPHA)):
        inner = ring - flat * GROUND_TRAIL * scale * (1 - .5 * u) * smear
        outer = ring + flat * GROUND_EDGE * scale * smear * smear
        layers.append(soft_strip(inner[None], ring[None], outer[None], color, (fade * strength * brightness)[None]))
    return layers


def _flash(point, zoom, age):
    if age >= FLASH_SECONDS:
        return []
    u = age / FLASH_SECONDS
    angles = np.linspace(0, 2 * np.pi, FLASH_SEGMENTS + 1)
    ring = np.stack((np.cos(angles), np.sin(angles)), axis=-1)
    layers = []
    for radius, color, strength in FLASH_GLOWS:
        size = radius * zoom * (1 + .35 * u)
        points = np.stack((np.broadcast_to(point, (FLASH_SEGMENTS, 2)), point + ring[:-1] * size,
                           point + ring[1:] * size), axis=1)
        layers.append(triangles(points, color, np.array((strength * (1 - u) ** 1.5, 0., 0.))))
    return layers


# 레터박스의 투명해지는 구간을 나누는 마디 수
LETTERBOX_STEPS = 10


def letterbox_vertices(window_size, band, opacity, solid_ratio):
    """화면 위아래 끝에서 안쪽으로 투명해지는 어두운 띠. 경계선이 생기지 않게 부드럽게 줄인다."""
    width, height = window_size
    fade = np.linspace(0, 1, LETTERBOX_STEPS + 1)
    depth = np.concatenate(((0.,), solid_ratio + (1 - solid_ratio) * fade)) * band
    alpha = np.concatenate(((1.,), 1 - _smooth(fade))) * opacity
    points, alphas = [], []
    for edge, inward in ((0., 1.), (float(height), -1.)):
        y = edge + inward * depth
        for index in range(len(depth) - 1):
            a, b = (0, y[index]), (width, y[index])
            c, d = (width, y[index + 1]), (0, y[index + 1])
            points += [(a, b, c), (a, c, d)]
            near, far = alpha[index], alpha[index + 1]
            alphas += [(near, near, far), (near, far, far)]
    return triangles(np.array(points, dtype=np.float64), LETTERBOX_COLOR, np.array(alphas))


def impact_layers(camera, impact):
    """가산 혼합으로 그릴 정점 목록. 창과 제출은 호출하는 쪽이 맡는다."""
    burst, age = impact.burst, impact.age_seconds
    if burst is None or not 0 <= age < FINISHER_IMPACT_SECONDS:
        return []
    point = np.array(camera.world_to_screen(burst.point), dtype=np.float64)
    ground = np.array(camera.world_to_screen(burst.ground), dtype=np.float64)
    zoom = camera.zoom
    return [*_ground(burst, ground, zoom, age), *_embers(burst, point, zoom, age), *_rays(burst, point, zoom, age),
            *_main_blade(burst, point, zoom, age), *_flash(point, zoom, age)]


class PicoFinisherImpact:
    """창과 강조선 상태는 외부가 소유한다."""

    def __init__(self, renderer):
        self.renderer = renderer
        pico = renderer.pico
        if (ct.sizeof(pico.SDL_Vertex) != VERTEX_DTYPE.itemsize or pico.SDL_Vertex.position.offset != 0
                or pico.SDL_Vertex.color.offset != 8):
            raise RuntimeError("결정타 강조선의 정점 배치가 SDL_Vertex와 다르다.")
        self.indices = (ct.c_int * 0)()
        self.stats = dict(vertices=0, submits=0)

    def draw(self, camera, impact):
        layers = impact_layers(camera, impact)
        self.stats = dict(vertices=0, submits=0)
        if layers:
            self._submit(np.concatenate(layers), self.renderer.pico.SDL_BLENDMODE_ADD)

    def draw_letterbox(self, window_size, band, opacity, solid_ratio):
        self.stats = dict(vertices=0, submits=0)
        self._submit(letterbox_vertices(window_size, band, opacity, solid_ratio),
                     self.renderer.pico.SDL_BLENDMODE_BLEND)

    def _submit(self, vertices, mode):
        pico = self.renderer.pico
        count = len(vertices)
        if count > len(self.indices):
            self.indices = (ct.c_int * count)(*range(count))
        self.renderer.flush_batch()
        previous = ct.c_int()
        pico.SDL_GetRenderDrawBlendMode(pico.renderer, ct.byref(previous))
        try:
            pico.SDL_SetRenderDrawBlendMode(pico.renderer, mode)
            first = vertices.ctypes.data_as(ct.POINTER(pico.SDL_Vertex))
            if pico.SDL_RenderGeometry(pico.renderer, None, first, count, self.indices, count):
                raise RuntimeError("결정타 강조선·레터박스 그리기 실패")
        finally:
            pico.SDL_SetRenderDrawBlendMode(pico.renderer, previous.value)
        self.stats = dict(vertices=count, submits=1)
