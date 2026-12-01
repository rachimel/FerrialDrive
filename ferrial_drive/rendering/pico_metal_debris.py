"""금속 파편의 낙하·회전과 그림자·절단면·열기를 한 번의 정점 제출로 표시한다."""

import ctypes as ct
from math import cos, exp, sin, sqrt

import numpy as np

from ferrial_drive.combat.metal_debris import (
    DEBRIS_BIRTH_COLUMN, DEBRIS_CORNERS, DEBRIS_LIFETIME_COLUMN, DEBRIS_ROW_VALUES, MAX_PIECES)

try:
    from numba import config, njit
except ModuleNotFoundError as error:
    if error.name != "numba":
        raise
    config = njit = None


GRAVITY_PIXELS_PER_SECOND_SQUARED = 1500.
BOUNCE_RATIO = .28
AIR_DRAG = 2.6
GROUND_DRAG = 6.
# 화면 px(줌 1 기준)
SIDE_THICKNESS_PIXELS = 3.4
GLINT_WIDTH_PIXELS = 1.5
# 조각마다: 그림자·절단면·윗면의 부채꼴(중심+6), 어두운 반쪽 4, 반사광 선 4, 달아오른 모서리 선 4×2
FAN_VERTICES = DEBRIS_CORNERS + 1
PIECE_VERTICES = FAN_VERTICES * 3 + 4 + 4 * 3
# 조각 행: 지면 x·y, 속도 x·y, 높이, 상승 속도, 회전 속도, 시작 각, 명도, 나이, 수명, 윤곽 12
# 저장소 행과 열 배치가 같고 탄생 열만 그릴 때 나이로 바뀐다.
ROW_VALUES = DEBRIS_ROW_VALUES


def piece_indices():
    indices = []
    for fan in range(3):
        center = fan * FAN_VERTICES
        for corner in range(DEBRIS_CORNERS):
            indices.extend((center, center + 1 + corner, center + 1 + (corner + 1) % DEBRIS_CORNERS))
    for quad in range(4):
        base = FAN_VERTICES * 3 + quad * 4
        indices.extend((base, base + 1, base + 2, base, base + 2, base + 3))
    return tuple(indices)


PIECE_INDICES = piece_indices()


def build_index_buffer(capacity):
    """조각 capacity개분 색인 배열(int32). 조각마다 PIECE_VERTICES씩 정점 번호가 이동한다."""
    shifts = np.arange(capacity, dtype=np.int32) * PIECE_VERTICES
    return (shifts[:, None] + np.asarray(PIECE_INDICES, dtype=np.int32)[None, :]).ravel()


def live_rows(stored, now_seconds, out):
    """저장 행 중 0 <= 나이 < 수명인 행만 순서대로 out에 복사하고 나이를 채워 개수를 돌려준다."""
    age = now_seconds - stored[:, DEBRIS_BIRTH_COLUMN]
    alive = (age >= 0) & (age < stored[:, DEBRIS_LIFETIME_COLUMN])
    count = int(np.count_nonzero(alive))
    if count:
        out[:count] = stored[alive]
        out[:count, DEBRIS_BIRTH_COLUMN] = age[alive]
    return count


VERTEX_DTYPE = np.dtype({
    "names": ("x", "y", "red", "green", "blue", "alpha", "u", "v"),
    "formats": ("<f4", "<f4", "u1", "u1", "u1", "u1", "<f4", "<f4"),
    "offsets": (0, 4, 8, 9, 10, 11, 12, 16), "itemsize": 20,
})


def _smooth(value):
    value = min(1., max(0., value))
    return value * value * (3 - 2 * value)


def _put(vertices, index, x, y, red, green, blue, alpha):
    vertex = vertices[index]
    vertex["x"] = x
    vertex["y"] = y
    vertex["red"] = red
    vertex["green"] = green
    vertex["blue"] = blue
    vertex["alpha"] = round(255 * min(1., max(0., alpha)))


def _put_line(vertices, index, ax, ay, bx, by, width, red, green, blue, alpha):
    dx, dy = bx - ax, by - ay
    size = sqrt(dx * dx + dy * dy)
    scale = width / 2 / size if size > 1e-9 else 0.
    nx, ny = -dy * scale, dx * scale
    _put(vertices, index, ax + nx, ay + ny, red, green, blue, alpha)
    _put(vertices, index + 1, ax - nx, ay - ny, red, green, blue, alpha)
    _put(vertices, index + 2, bx - nx, by - ny, red, green, blue, alpha)
    _put(vertices, index + 3, bx + nx, by + ny, red, green, blue, alpha)


def _fill_debris(vertices, rows, camera_x, camera_y, screen_x, screen_y, zoom):
    gravity = GRAVITY_PIXELS_PER_SECOND_SQUARED
    xs = np.empty(DEBRIS_CORNERS)
    ys = np.empty(DEBRIS_CORNERS)
    shadow_ys = np.empty(DEBRIS_CORNERS)
    for piece in range(len(rows)):
        ground_x, ground_y = rows[piece, 0], rows[piece, 1]
        vx, vy = rows[piece, 2], rows[piece, 3]
        height, rise, spin, phase = rows[piece, 4], rows[piece, 5], rows[piece, 6], rows[piece, 7]
        tone, age, lifetime = rows[piece, 8], rows[piece, 9], rows[piece, 10]
        land = (rise + sqrt(rise * rise + 2 * gravity * height)) / gravity
        travel = (1 - exp(-AIR_DRAG * min(age, land))) / AIR_DRAG
        if age <= land:
            lifted = height + rise * age - .5 * gravity * age * age
        else:
            # 한 번만 낮게 튀고 지면에서 미끄러지며 멎는다.
            bounce = (gravity * land - rise) * BOUNCE_RATIO
            rest = age - land
            lifted = max(0., bounce * rest - .5 * gravity * rest * rest)
            travel += (1 - exp(-GROUND_DRAG * rest)) / GROUND_DRAG * exp(-AIR_DRAG * land) * .45
        turn = phase + spin * (min(age, land) + max(0., age - land) * .15)
        cosine, sine = cos(turn), sin(turn)
        base_x, base_y = ground_x + vx * travel, ground_y + vy * travel
        center_x, center_y, shadow_y = 0., 0., 0.
        for corner in range(DEBRIS_CORNERS):
            x, y = rows[piece, 11 + corner * 2], rows[piece, 12 + corner * 2]
            local_x, local_y = x * cosine - y * sine, x * sine + y * cosine
            xs[corner] = (base_x + local_x - camera_x) * zoom + screen_x
            ys[corner] = (base_y - lifted + local_y - camera_y) * zoom + screen_y
            shadow_ys[corner] = (base_y + local_y * .4 - camera_y) * zoom + screen_y
            center_x += xs[corner] / DEBRIS_CORNERS
            center_y += ys[corner] / DEBRIS_CORNERS
            shadow_y += shadow_ys[corner] / DEBRIS_CORNERS
        alpha = 1 - _smooth((age / lifetime - .7) / .3)
        glint = max(0., cos(turn * 1.7)) ** 8
        shade = min(255., (88 + 48 * max(0., sine)) * tone + 135 * glint)
        red, green, blue = round(shade), round(min(255., shade + 6)), round(min(255., shade + 16))
        side = SIDE_THICKNESS_PIXELS * zoom
        first = piece * PIECE_VERTICES
        top = first + FAN_VERTICES * 2
        _put(vertices, first, center_x, shadow_y, 14, 10, 8, .36 * alpha)
        _put(vertices, first + FAN_VERTICES, center_x, center_y + side, 27, 27, 32, alpha)
        _put(vertices, top, center_x, center_y, red, green, blue, alpha)
        for corner in range(DEBRIS_CORNERS):
            _put(vertices, first + 1 + corner, xs[corner], shadow_ys[corner], 14, 10, 8, .36 * alpha)
            _put(vertices, first + FAN_VERTICES + 1 + corner, xs[corner], ys[corner] + side, 27, 27, 32, alpha)
            _put(vertices, top + 1 + corner, xs[corner], ys[corner], red, green, blue, alpha)
        quads = first + FAN_VERTICES * 3
        dark_red, dark_green, dark_blue = round(red * .62), round(green * .62), round(blue * .62)
        _put(vertices, quads, center_x, center_y, dark_red, dark_green, dark_blue, alpha)
        for offset, corner in enumerate((2, 3, 4)):
            _put(vertices, quads + 1 + offset, xs[corner], ys[corner], dark_red, dark_green, dark_blue, alpha)
        _put_line(vertices, quads + 4, xs[5], ys[5], xs[0], ys[0], GLINT_WIDTH_PIXELS * zoom,
                  214, 224, 236, (.45 + .55 * glint) * alpha)
        # 막 뜯긴 두 모서리만 달아올랐다가 식는다.
        heat = 1 - _smooth((age - .06) / .4)
        hot_green, hot_blue = round(95 + 135 * heat), round(24 + 96 * heat)
        width = (1.4 + 1.8 * heat) * zoom
        for edge in range(2):
            _put_line(vertices, quads + 8 + edge * 4, xs[edge], ys[edge], xs[edge + 1], ys[edge + 1], width,
                      255, hot_green, hot_blue, heat * alpha)


if njit is not None and not config.DISABLE_JIT:
    _smooth = njit(cache=True)(_smooth)
    _put = njit(cache=True)(_put)
    _put_line = njit(cache=True)(_put_line)
    _fill_debris = njit(cache=True)(_fill_debris)


class PicoMetalDebris:
    """창과 파편 상태는 외부가 소유한다. 정점·색인 버퍼는 상한 크기까지 재사용한다."""

    def __init__(self, renderer, *, capacity=MAX_PIECES):
        self.renderer = renderer
        pico = renderer.pico
        if (ct.sizeof(pico.SDL_Vertex) != VERTEX_DTYPE.itemsize or pico.SDL_Vertex.position.offset != 0
                or pico.SDL_Vertex.color.offset != 8 or pico.SDL_Vertex.tex_coord.offset != 12):
            raise RuntimeError("금속 파편의 정점 배치가 SDL_Vertex와 다르다.")
        self.capacity = 0
        self.vertices = self.indices = None
        self.rows = np.empty((0, ROW_VALUES))
        # 교전 중에 버퍼를 다시 만들지 않도록 파편 상한 크기로 미리 확보한다.
        self._reserve(capacity)
        # 교전 중 첫 명중에서 컴파일하지 않도록 로딩에서 한 번 실행한다.
        warm = (pico.SDL_Vertex * PIECE_VERTICES)()
        _fill_debris(np.ndarray((PIECE_VERTICES,), dtype=VERTEX_DTYPE, buffer=warm),
                     np.ones((1, ROW_VALUES)), 0., 0., 0., 0., 1.)

    def _reserve(self, count):
        if count <= self.capacity:
            return
        pico = self.renderer.pico
        self.capacity = max(count, self.capacity * 2)
        self.vertices = (pico.SDL_Vertex * (self.capacity * PIECE_VERTICES))()
        self.indices = (ct.c_int * (self.capacity * len(PIECE_INDICES))).from_buffer_copy(
            build_index_buffer(self.capacity))
        self.rows = np.empty((self.capacity, ROW_VALUES))

    def draw(self, camera, debris, now_seconds):
        stored = debris.pieces.rows
        if not len(stored):
            return 0
        # 살아 있는 행만 골라 그리기 버퍼에 복사한다. 버퍼가 모자라면 먼저 늘린다.
        self._reserve(len(stored))
        count = live_rows(stored, now_seconds, self.rows)
        if not count:
            return 0
        vertex_count = count * PIECE_VERTICES
        packed = np.ndarray((vertex_count,), dtype=VERTEX_DTYPE, buffer=self.vertices)
        screen_x, screen_y = camera.world_to_screen((0, 0))
        _fill_debris(packed, self.rows[:count], 0., 0., screen_x, screen_y, camera.zoom)
        pico = self.renderer.pico
        self.renderer.flush_batch()
        previous = ct.c_int()
        pico.SDL_GetRenderDrawBlendMode(pico.renderer, ct.byref(previous))
        pico.SDL_SetRenderDrawBlendMode(pico.renderer, pico.SDL_BLENDMODE_BLEND)
        try:
            if pico.SDL_RenderGeometry(pico.renderer, None, self.vertices, vertex_count, self.indices,
                                       count * len(PIECE_INDICES)):
                raise RuntimeError("금속 파편 그리기 실패")
        finally:
            pico.SDL_SetRenderDrawBlendMode(pico.renderer, previous.value)
        return count

    def close(self):
        self.vertices = self.indices = None
        self.rows = np.empty((0, ROW_VALUES))
        self.capacity = 0
