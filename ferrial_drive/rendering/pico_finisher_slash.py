"""Break Assault의 쓸기 검광을 Numba 정점으로 계산해 층마다 한 번씩 제출한다.

공용 검 충격파 렌더러와 분리한 피니셔 전용이다. 금속 파편 뒤에는 직선 검광을, 앞에는 섬광·속도선·불티를 그린다.
"""

import ctypes as ct
from math import atan2, cos, exp, pi, sin, sqrt, tau

import numpy as np

from ferrial_drive.combat.finisher_slash import FINISHER_SLASH_SECONDS, STREAK_COLORS, STRENGTHS

try:
    from numba import config, njit
except ModuleNotFoundError as error:
    if error.name != "numba":
        raise
    config = njit = None


# 층 번호가 그리는 순서다.
SMEAR_VEIL, SMEAR_CORE, HALO, STREAK, HOT = range(5)
ADDITIVE_LAYERS = (False, True, True, False, True)
BACK_LAYERS = (SMEAR_VEIL, SMEAR_CORE)
FRONT_LAYERS = (HALO, STREAK, HOT)
SMEAR_SECONDS = .22
SMEAR_VEIL_COLOR = (196, 224, 255)
FLASH_SECONDS = .15
EMBER_DRAG = 4.2
# 직선 띠 단면: (길이 위치, 폭 비율)
BAND_PROFILE = ((0., 0.), (.3, .45), (.68, 1.), (.88, .66), (1., 0.))
MAX_SMEARS, MAX_STREAKS, MAX_EMBERS = (max(getattr(strength, name) for strength in STRENGTHS)
                                       for name in ("smear_count", "streak_count", "ember_count"))
BIG_EMBERS = (MAX_EMBERS + 10) // 11
# 검광 하나가 층마다 쓸 수 있는 최대 정점 수
LAYER_VERTICES = (MAX_SMEARS * 48, MAX_SMEARS * 48, 2 * 22 * 3 + BIG_EMBERS * 14 * 3,
                  MAX_STREAKS * 6 + MAX_EMBERS * 6, MAX_EMBERS * 6 + 22 * 3)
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


def _band(vertices, cursor, layer, view, profile, x, y, angle, start, end, width, red, green, blue, alpha):
    """옆 가장자리만 부드러운 직선 띠. 양 끝은 뾰족하고 진행 방향 앞쪽이 가장 넓다."""
    ax, ay = cos(angle), sin(angle)
    nx, ny = -ay, ax
    for segment in range(len(profile) - 1):
        for lane in range(2):
            # 삼각형 둘: (현재 a, 현재 b, 다음 b), (현재 a, 다음 b, 다음 a). 열 0·2는 투명한 가장자리다.
            for row, column in ((0, 0), (0, 1), (1, 1), (0, 0), (1, 1), (1, 0)):
                f = profile[segment + row, 0]
                half = width * profile[segment + row, 1]
                edge = lane + column - 1
                distance = start + (end - start) * f
                _vertex(vertices, cursor, layer, view, x + ax * distance + nx * half * edge,
                        y + ay * distance + ny * half * edge, red, green, blue,
                        alpha * min(1., f * 2.4) if edge == 0 else 0.)


def _glow(vertices, cursor, layer, view, x, y, radius, segments, red, green, blue, alpha):
    for i in range(segments):
        _vertex(vertices, cursor, layer, view, x, y, red, green, blue, alpha)
        for step in (i, (i + 1) % segments):
            _vertex(vertices, cursor, layer, view, x + cos(tau * step / segments) * radius,
                    y + sin(tau * step / segments) * radius, red, green, blue, 0.)


def _fill_slash(vertices, cursor, view, header, streaks, embers, smears, streak_colors, profile):
    """header는 (x, y, 나이, 크기, 섬광 배율, 섬광 불투명도)다."""
    x, y, age, size = header[0], header[1], header[2], header[3]
    flash_scale, flash_opacity = header[4], header[5]
    # 직선 검광
    for i in range(len(smears)):
        angle, length, width = smears[i, 0], smears[i, 1], smears[i, 2]
        local = age - smears[i, 3]
        if not 0 <= local < SMEAR_SECONDS:
            continue
        u = local / SMEAR_SECONDS
        reach = length * size * (1 - (1 - min(1., u * 2.2)) ** 3)
        tail = -length * size * .78 + reach * 1.5 * _smooth((u - .3) / .7)
        bx, by = x - sin(angle) * smears[i, 4], y + cos(angle) * smears[i, 4]
        fade = 1 - _smooth((u - .3) / .7)
        _band(vertices, cursor, SMEAR_VEIL, view, profile, bx, by, angle, tail, reach,
              width * size * (1.25 - .6 * u), SMEAR_VEIL_COLOR[0], SMEAR_VEIL_COLOR[1], SMEAR_VEIL_COLOR[2],
              .72 * fade)
        _band(vertices, cursor, SMEAR_CORE, view, profile, bx, by, angle, tail + 10, reach * .96,
              width * size * .36 * (1 - u * .7), 255, 255, 255, .9 * fade)
    # 접점 섬광
    if age < FLASH_SECONDS:
        u = age / FLASH_SECONDS
        fade = (1 - u) ** 1.5 * flash_opacity
        _glow(vertices, cursor, HALO, view, x, y, (120 + 60 * u) * size * flash_scale, 22, 255, 168, 112, .5 * fade)
        _glow(vertices, cursor, HALO, view, x, y, (58 + 28 * u) * size * flash_scale, 22, 255, 232, 206, .85 * fade)
        _glow(vertices, cursor, HOT, view, x, y, 26 * size * flash_scale * (1 - .5 * u), 22, 255, 255, 255, fade)
    # 속도선
    for i in range(len(streaks)):
        life = streaks[i, 5]
        local = age - streaks[i, 4]
        if not 0 <= local < life:
            continue
        u = local / life
        head = (streaks[i, 1] + streaks[i, 2] * (1 - (1 - min(1., u * 2.4)) ** 3) + 55 * u) * size
        tail = head - streaks[i, 2] * size * (1 - u) ** .8
        color = int(streaks[i, 6])
        _wedge(vertices, cursor, STREAK, view, x, y, streaks[i, 0], tail, head, streaks[i, 3] * (1 - .5 * u), .72,
               int(streak_colors[color, 0]), int(streak_colors[color, 1]), int(streak_colors[color, 2]),
               (1 - u * u) * .92)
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
        _wedge(vertices, cursor, STREAK, view, head_x, head_y, direction, -stretch, extent * 1.2, extent, .78,
               255, green, blue, alpha)
        _wedge(vertices, cursor, HOT, view, head_x, head_y, direction, -stretch * .45, extent * .8, extent * .45,
               .72, 255, 250, 232, alpha)
        if embers[i, 7] > 0:
            _glow(vertices, cursor, HALO, view, head_x, head_y, extent * 3.6, 14, 255, max(90, green - 40), 60,
                  .5 * alpha)


if njit is not None and not config.DISABLE_JIT:
    _smooth = njit(cache=True)(_smooth)
    _vertex = njit(cache=True)(_vertex)
    _quad = njit(cache=True)(_quad)
    _wedge = njit(cache=True)(_wedge)
    _band = njit(cache=True)(_band)
    _glow = njit(cache=True)(_glow)
    _fill_slash = njit(cache=True)(_fill_slash)


def _rows(values, columns):
    return np.array(values, dtype=np.float64).reshape(len(values), columns)


def pack_slash(item):
    """생성 뒤 바뀌지 않는 모양을 커널 입력 배열로 옮긴다."""
    return _rows(item.streaks, 7), _rows(item.embers, 8), _rows(item.smears, 5)


class PicoFinisherSlash:
    """창과 검광 상태는 외부가 소유한다. 정점 저장소는 동시 상한 크기로 재사용한다."""

    def __init__(self, renderer, *, capacity=8):
        self.renderer = renderer
        pico = renderer.pico
        if (ct.sizeof(pico.SDL_Vertex) != VERTEX_DTYPE.itemsize or pico.SDL_Vertex.position.offset != 0
                or pico.SDL_Vertex.color.offset != 8 or pico.SDL_Vertex.tex_coord.offset != 12):
            raise RuntimeError("피니셔 검광의 정점 배치가 SDL_Vertex와 다르다.")
        self.capacity = 0
        self.vertices = self.indices = self.packed = None
        self.cursor = np.zeros(len(LAYER_VERTICES), dtype=np.int64)
        self.starts = self.cursor.copy()
        self.shapes = {}
        self.stats = dict(slashes=0, submits=0)
        self.streak_colors = np.array(STREAK_COLORS, dtype=np.uint8)
        self.profile = np.array(BAND_PROFILE, dtype=np.float64)
        self._reserve(capacity)
        # 교전 중 첫 명중에서 컴파일하지 않도록 로딩에서 한 번 실행한다.
        self.cursor[:] = self.starts
        _fill_slash(self.packed, self.cursor, np.array((0., 0., 1.)), np.zeros(6), np.zeros((0, 7)),
                    np.zeros((0, 8)), np.zeros((0, 5)), self.streak_colors, self.profile)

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
        self.indices = (ct.c_int * longest)(*range(longest))

    def prepare(self, camera, slashes, now_seconds):
        """살아 있는 검광의 정점을 만든다. draw_back과 draw_front 전에 한 번 호출한다."""
        alive = [item for item in slashes if 0 <= now_seconds - item.created_seconds < FINISHER_SLASH_SECONDS]
        self.shapes = {id(item): self.shapes.get(id(item)) or (item, pack_slash(item)) for item in alive}
        self._reserve(len(alive))
        self.cursor[:] = self.starts
        self.stats = dict(slashes=len(alive), submits=0)
        if not alive:
            return 0
        screen_x, screen_y = camera.world_to_screen((0, 0))
        view = np.array((screen_x, screen_y, camera.zoom), dtype=np.float64)
        for item in alive:
            strength = item.strength
            header = np.array((*item.origin, now_seconds - item.created_seconds, item.size,
                               strength.flash_scale, strength.flash_opacity))
            _fill_slash(self.packed, self.cursor, view, header, *self.shapes[id(item)][1],
                        self.streak_colors, self.profile)
        return len(alive)

    def draw_back(self):
        self._submit(BACK_LAYERS)

    def draw_front(self):
        self._submit(FRONT_LAYERS)

    def _submit(self, layers):
        counts = [(layer, int(self.cursor[layer] - self.starts[layer])) for layer in layers]
        if not any(count for _, count in counts):
            return
        pico = self.renderer.pico
        self.renderer.flush_batch()
        previous = ct.c_int()
        pico.SDL_GetRenderDrawBlendMode(pico.renderer, ct.byref(previous))
        vertex_size = ct.sizeof(pico.SDL_Vertex)
        try:
            for layer, count in counts:
                if not count:
                    continue
                pico.SDL_SetRenderDrawBlendMode(
                    pico.renderer, pico.SDL_BLENDMODE_ADD if ADDITIVE_LAYERS[layer] else pico.SDL_BLENDMODE_BLEND)
                first = ct.cast(ct.byref(self.vertices, int(self.starts[layer]) * vertex_size),
                                ct.POINTER(pico.SDL_Vertex))
                if pico.SDL_RenderGeometry(pico.renderer, None, first, count, self.indices, count):
                    raise RuntimeError("피니셔 검광 그리기 실패")
                self.stats["submits"] += 1
        finally:
            pico.SDL_SetRenderDrawBlendMode(pico.renderer, previous.value)

    def close(self):
        self.vertices = self.indices = self.packed = None
        self.shapes = {}
        self.capacity = 0
