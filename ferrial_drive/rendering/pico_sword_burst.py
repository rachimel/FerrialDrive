"""검 명중 충격파를 Numba 정점으로 계산해 층마다 한 번씩 제출한다.

금속 파편 위에 베인 틈 → 직각 파열 → 섬광 → 불티 순으로 그린다.
"""

import ctypes as ct
from math import atan2, cos, exp, pi, sin, sqrt, tau

import numpy as np

from ferrial_drive.combat.sword_burst import STRENGTHS, SWORD_BURST_SECONDS
from .index_buffers import sequential_index_array

try:
    from numba import config, njit
except ModuleNotFoundError as error:
    if error.name != "numba":
        raise
    config = njit = None


# 층 번호. 짝은 (가산 여부)로 정하며 번호 순서가 그리는 순서다.
SEAM, BURST, HALO, EMBER, HOT = range(5)
ADDITIVE_LAYERS = (False, False, True, False, True)
LANCE_SECONDS = .13
LINE_SECONDS = .1
SEAM_SECONDS = .24
FLASH_SECONDS = .15
EMBER_DRAG = 4.2
# 벌어지는 어두운 틈. 베임선과 겹치는 한 겹만 두고 옅게 깐다.
SEAM_GAP_COLOR = 14, 6, 3
SEAM_GAP_ALPHA = .34
# 흰 선은 베임선 하나만 남긴다. 쐐기·파열선·불티 심은 옅은 금색, 쐐기 몸통은 짙은 주황이다.
PALE_GOLD = 255, 222, 138
DEEP_GOLD = 255, 148, 42
# 버퍼는 모든 강도의 최댓값으로 잡는다.
MAX_LANCES, MAX_LINES, MAX_SEAM_SPARKS, MAX_EMBERS = (
    max(getattr(strength, name) for strength in STRENGTHS)
    for name in ("lance_count", "line_count", "seam_spark_count", "ember_count"))
BIG_EMBERS = (MAX_EMBERS + 10) // 11
# 충격파 하나가 층마다 쓸 수 있는 최대 정점 수. 큰 쐐기 둘을 더한 쐐기마다 세 겹이다.
LAYER_VERTICES = (
    6, MAX_SEAM_SPARKS * 6 + (MAX_LANCES + 2) * 18 + MAX_LINES * 6,
    2 * 22 * 3 + BIG_EMBERS * 14 * 3, MAX_EMBERS * 6, MAX_EMBERS * 6 + 22 * 3,
)
VERTEX_DTYPE = np.dtype({
    "names": ("x", "y", "red", "green", "blue", "alpha", "u", "v"),
    "formats": ("<f4", "<f4", "u1", "u1", "u1", "u1", "<f4", "<f4"),
    "offsets": (0, 4, 8, 9, 10, 11, 12, 16), "itemsize": 20,
})


def _smooth(value):
    value = min(1., max(0., value))
    return value * value * (3 - 2 * value)


def _vertex(vertices, cursor, layer, view, x, y, red, green, blue, alpha):
    index = cursor[layer]
    vertex = vertices[index]
    vertex["x"] = x * view[2] + view[0]
    vertex["y"] = y * view[2] + view[1]
    vertex["red"] = red
    vertex["green"] = green
    vertex["blue"] = blue
    vertex["alpha"] = round(255 * min(1., max(0., alpha)))
    cursor[layer] = index + 1


def _quad(vertices, cursor, layer, view, ax, ay, bx, by, cx, cy, dx, dy, red, green, blue, alpha):
    _vertex(vertices, cursor, layer, view, ax, ay, red, green, blue, alpha)
    _vertex(vertices, cursor, layer, view, bx, by, red, green, blue, alpha)
    _vertex(vertices, cursor, layer, view, cx, cy, red, green, blue, alpha)
    _vertex(vertices, cursor, layer, view, ax, ay, red, green, blue, alpha)
    _vertex(vertices, cursor, layer, view, cx, cy, red, green, blue, alpha)
    _vertex(vertices, cursor, layer, view, dx, dy, red, green, blue, alpha)


def _wedge(vertices, cursor, layer, view, x, y, angle, start, end, width, shoulder, red, green, blue, alpha):
    """곧은 변으로만 이룬 양끝이 뾰족한 쐐기. 가장자리를 흐리지 않는다."""
    ax, ay = cos(angle), sin(angle)
    nx, ny = -ay, ax
    middle = start + (end - start) * shoulder
    mx, my = x + ax * middle, y + ay * middle
    _quad(vertices, cursor, layer, view, x + ax * start, y + ay * start, mx + nx * width, my + ny * width,
          x + ax * end, y + ay * end, mx - nx * width, my - ny * width, red, green, blue, alpha)


def _lens(vertices, cursor, layer, view, x, y, angle, half_length, width, red, green, blue, alpha):
    ax, ay = cos(angle), sin(angle)
    nx, ny = -ay, ax
    _quad(vertices, cursor, layer, view, x - ax * half_length, y - ay * half_length, x + nx * width, y + ny * width,
          x + ax * half_length, y + ay * half_length, x - nx * width, y - ny * width, red, green, blue, alpha)


def _glow(vertices, cursor, layer, view, x, y, radius, segments, red, green, blue, alpha):
    for i in range(segments):
        _vertex(vertices, cursor, layer, view, x, y, red, green, blue, alpha)
        for step in (i, (i + 1) % segments):
            _vertex(vertices, cursor, layer, view, x + cos(tau * step / segments) * radius,
                    y + sin(tau * step / segments) * radius, red, green, blue, 0.)


def _fill_burst(vertices, cursor, view, header, lances, lines, seam_sparks, embers):
    """header는 (x, y, 베어 나가는 각, 베임선 각, 나이, 크기, 틈 배율, 섬광 배율, 섬광 불투명도)다."""
    x, y, cut, age, size = header[0], header[1], header[3], header[4], header[5]
    seam_scale, flash_scale, flash_opacity = header[6], header[7], header[8]
    # 벌어지는 베인 틈. 화면의 베임선을 따른다.
    ax, ay = cos(cut), sin(cut)
    if age < SEAM_SECONDS:
        u = age / SEAM_SECONDS
        half = (80 + 150 * min(1., age / .045)) * size * seam_scale
        gap = (3 + 34 * (1 - (1 - u) ** 3)) * size * seam_scale
        _lens(vertices, cursor, SEAM, view, x, y, cut, half * .8, gap * .78, SEAM_GAP_COLOR[0], SEAM_GAP_COLOR[1],
              SEAM_GAP_COLOR[2], SEAM_GAP_ALPHA * (1 - _smooth((u - .35) / .65)))
    half = (80 + 150 * min(1., age / .045)) * size * seam_scale
    gap = (3 + 34 * (1 - (1 - min(1., age / SEAM_SECONDS)) ** 3)) * size * seam_scale
    for i in range(len(seam_sparks)):
        position, angle, speed = seam_sparks[i, 0] * half, seam_sparks[i, 1], seam_sparks[i, 2]
        life = seam_sparks[i, 3]
        if age >= life:
            continue
        k = age / life
        start = gap + speed * (1 - exp(-9 * age)) / 9
        _wedge(vertices, cursor, BURST, view, x + ax * position, y + ay * position, angle, start,
               start + seam_sparks[i, 4] * (1 - k), seam_sparks[i, 5], .65, 255, round(220 - 110 * k),
               round(140 - 110 * k), 1 - k * k)
    # 베임선에 직각인 파열. 어두운 외곽선이 흙바닥과 밝은 기체 위에서 형태를 끊어 준다.
    for part in range(3):
        for i in range(len(lances)):
            angle, length = lances[i, 0], lances[i, 1]
            local = age - lances[i, 3]
            if not 0 <= local < LANCE_SECONDS:
                continue
            u = local / LANCE_SECONDS
            reach = length * size * (1 - (1 - min(1., u * 2.6)) ** 3)
            tail = reach * _smooth((u - .22) / .78) * .96
            w = lances[i, 2] * size * (1 - u) ** .8
            if part == 0:
                _wedge(vertices, cursor, BURST, view, x, y, angle, tail - 5, reach + 12, w + 3.2, .22,
                       22, 14, 8, .7 * (1 - u * .6))
            elif part == 1:
                _wedge(vertices, cursor, BURST, view, x, y, angle, tail, reach, w, .22,
                       DEEP_GOLD[0], DEEP_GOLD[1], DEEP_GOLD[2], 1.)
            else:
                _wedge(vertices, cursor, BURST, view, x, y, angle, tail + 3, reach * .93, w * .52, .22,
                       PALE_GOLD[0], PALE_GOLD[1], PALE_GOLD[2], 1.)
        if part == 1:
            for i in range(len(lines)):
                local = age - lines[i, 4]
                if not 0 <= local < LINE_SECONDS:
                    continue
                u = local / LINE_SECONDS
                head = (lines[i, 1] + lines[i, 2] * (1 - (1 - u) ** 2) + 40 * u) * size
                tail = head - lines[i, 2] * size * (1 - u)
                _wedge(vertices, cursor, BURST, view, x, y, lines[i, 0], tail, head, lines[i, 3] * (1 - u * .6),
                       .75, PALE_GOLD[0], PALE_GOLD[1], PALE_GOLD[2], 1 - u * .5)
    # 접점 섬광
    if age < FLASH_SECONDS:
        u = age / FLASH_SECONDS
        fade = (1 - u) ** 1.5 * flash_opacity
        _glow(vertices, cursor, HALO, view, x, y, (120 + 60 * u) * size * flash_scale, 22, 255, 168, 112, .5 * fade)
        _glow(vertices, cursor, HALO, view, x, y, (58 + 28 * u) * size * flash_scale, 22, 255, 232, 206, .85 * fade)
        _glow(vertices, cursor, HOT, view, x, y, 26 * size * flash_scale * (1 - .5 * u), 22, 255, 255, 255, fade)
    # 흩날리는 불티. 속도 방향으로 늘어나며 식는다.
    for i in range(len(embers)):
        angle, speed, life, extent = embers[i, 0], embers[i, 1], embers[i, 2], embers[i, 3]
        drop, phase = embers[i, 4], embers[i, 5]
        local = age - embers[i, 6]
        if not 0 <= local < life:
            continue
        k = local / life
        travel = (1 - exp(-EMBER_DRAG * local)) / EMBER_DRAG + .026 * (1 - exp(-60 * local))
        head_x = x + cos(angle) * speed * travel * size + sin(local * 17 + phase) * 7 * local
        head_y = y + sin(angle) * speed * travel * size + drop * 4.2 * local * local
        earlier = max(0., local - .026)
        travel = (1 - exp(-EMBER_DRAG * earlier)) / EMBER_DRAG + .026 * (1 - exp(-60 * earlier))
        dx = head_x - (x + cos(angle) * speed * travel * size + sin(earlier * 17 + phase) * 7 * earlier)
        dy = head_y - (y + sin(angle) * speed * travel * size + drop * 4.2 * earlier * earlier)
        distance = sqrt(dx * dx + dy * dy)
        direction = atan2(dy, dx) if distance > 1e-6 else angle
        flicker = .78 + .22 * sin(local * 70 + phase * 3)
        alpha = (1 - _smooth((k - .55) / .45)) * flicker
        cool = min(1., k * 1.3)
        green, blue = round(232 - 122 * cool), round(176 - 140 * cool)
        stretch = max(extent * 2.2, distance)
        _wedge(vertices, cursor, EMBER, view, head_x, head_y, direction, -stretch, extent * 1.2, extent, .78,
               255, green, blue, alpha)
        _wedge(vertices, cursor, HOT, view, head_x, head_y, direction, -stretch * .45, extent * .8, extent * .45,
               .72, PALE_GOLD[0], PALE_GOLD[1], PALE_GOLD[2], alpha)
        if embers[i, 7] > 0:
            _glow(vertices, cursor, HALO, view, head_x, head_y, extent * 3.6, 14, 255, max(90, green - 40), 60,
                  .5 * alpha)


if njit is not None and not config.DISABLE_JIT:
    _smooth = njit(cache=True)(_smooth)
    _vertex = njit(cache=True)(_vertex)
    _quad = njit(cache=True)(_quad)
    _wedge = njit(cache=True)(_wedge)
    _lens = njit(cache=True)(_lens)
    _glow = njit(cache=True)(_glow)
    _fill_burst = njit(cache=True)(_fill_burst)


def _rows(values, columns):
    return np.array(values, dtype=np.float64).reshape(len(values), columns)


def pack_burst(burst):
    """생성 뒤 바뀌지 않는 모양을 커널 입력 배열로 옮긴다."""
    return (_rows(burst.lances, 4), _rows(burst.lines, 5), _rows(burst.seam_sparks, 6),
            _rows(burst.embers, 8))


class PicoSwordBurst:
    """창과 충격파 상태는 외부가 소유한다. 정점 저장소는 동시 상한 크기로 재사용한다."""

    def __init__(self, renderer, *, capacity=8):
        self.renderer = renderer
        pico = renderer.pico
        if (ct.sizeof(pico.SDL_Vertex) != VERTEX_DTYPE.itemsize or pico.SDL_Vertex.position.offset != 0
                or pico.SDL_Vertex.color.offset != 8 or pico.SDL_Vertex.tex_coord.offset != 12):
            raise RuntimeError("검 충격파의 정점 배치가 SDL_Vertex와 다르다.")
        self.capacity = 0
        self.vertices = self.indices = self.packed = None
        self.cursor = np.zeros(len(LAYER_VERTICES), dtype=np.int64)
        self.starts = self.cursor.copy()
        self.shapes = {}
        self.stats = dict(bursts=0, submits=0)
        self._reserve(capacity)
        # 교전 중 첫 명중에서 컴파일하지 않도록 로딩에서 한 번 실행한다.
        self.cursor[:] = self.starts
        _fill_burst(self.packed, self.cursor, np.array((0., 0., 1.)), np.zeros(9), np.zeros((0, 4)),
                    np.zeros((0, 5)), np.zeros((0, 6)), np.zeros((0, 8)))

    def _reserve(self, count):
        if count <= self.capacity:
            return
        pico = self.renderer.pico
        self.capacity = max(count, self.capacity * 2)
        self.starts = np.cumsum((0, *LAYER_VERTICES[:-1]), dtype=np.int64) * self.capacity
        total = sum(LAYER_VERTICES) * self.capacity
        self.vertices = (pico.SDL_Vertex * total)()
        self.packed = np.ndarray((total,), dtype=VERTEX_DTYPE, buffer=self.vertices)
        # 층마다 정점 순서가 곧 삼각형 순서다.
        longest = max(LAYER_VERTICES) * self.capacity
        self.indices = sequential_index_array(longest)

    def prepare(self, camera, bursts, now_seconds):
        """살아 있는 충격파의 정점을 만든다. draw 전에 한 번 호출한다."""
        alive = [item for item in bursts if 0 <= now_seconds - item.created_seconds < SWORD_BURST_SECONDS]
        self.stats = dict(bursts=len(alive), submits=0)
        self.shapes = {id(item): self.shapes.get(id(item)) or (item, pack_burst(item)) for item in alive}
        self._reserve(len(alive))
        self.cursor[:] = self.starts
        if not alive:
            return 0
        screen_x, screen_y = camera.world_to_screen((0, 0))
        view = np.array((screen_x, screen_y, camera.zoom), dtype=np.float64)
        for item in alive:
            strength = item.strength
            header = np.array((*item.origin, item.along, item.cut, now_seconds - item.created_seconds, item.size,
                               strength.seam_scale, strength.flash_scale, strength.flash_opacity))
            _fill_burst(self.packed, self.cursor, view, header, *self.shapes[id(item)][1])
        return len(alive)

    def draw(self):
        counts = [int(self.cursor[layer] - self.starts[layer]) for layer in range(len(LAYER_VERTICES))]
        if not any(counts):
            return
        pico = self.renderer.pico
        self.renderer.flush_batch()
        previous = ct.c_int()
        pico.SDL_GetRenderDrawBlendMode(pico.renderer, ct.byref(previous))
        vertex_size = ct.sizeof(pico.SDL_Vertex)
        try:
            for layer, count in enumerate(counts):
                if not count:
                    continue
                pico.SDL_SetRenderDrawBlendMode(
                    pico.renderer, pico.SDL_BLENDMODE_ADD if ADDITIVE_LAYERS[layer] else pico.SDL_BLENDMODE_BLEND)
                first = ct.cast(ct.byref(self.vertices, int(self.starts[layer]) * vertex_size),
                                ct.POINTER(pico.SDL_Vertex))
                if pico.SDL_RenderGeometry(pico.renderer, None, first, count, self.indices, count):
                    raise RuntimeError("검 충격파 그리기 실패")
                self.stats["submits"] += 1
        finally:
            pico.SDL_SetRenderDrawBlendMode(pico.renderer, previous.value)

    def close(self):
        self.vertices = self.indices = self.packed = None
        self.shapes = {}
        self.capacity = 0
