"""Overdrive 에너지 폭발을 Numba 정점으로 계산해 층마다 한 번씩 제출한다.

층 순서는 지면 빛(가산) → 휜 칼날 → 폭발 플립북 → 플립북 발광(가산) → 원형 충격파 → 충격파 앞날(가산)
→ 방전 가시(가산) → 섬광(가산)이다. 휜 칼날은 반지름을 키우지 않고 머리가 나선을 따라 뻗고 꼬리가 뒤따른다.
길이는 월드 픽셀, 각도는 라디안, 시간은 초, 색은 RGB, 알파는 0~1이다.
"""

import ctypes as ct
from math import cos, pi, sin, tau
import warnings

import numpy as np

from ferrial_drive.assets.overdrive_blast import (BLAST_ATLAS_DIRECTORY, BLAST_ATLAS_NAME, FRAME_COUNT,
                                                  VARIANT_COUNT)
from ferrial_drive.combat.overdrive_blast import HEAVY_RAY_COUNT, OVERDRIVE_BLAST_SECONDS
from .index_buffers import sequential_index_array

try:
    from numba import config, njit
except ModuleNotFoundError as error:
    if error.name != "numba":
        raise
    config = njit = None


# 층 번호가 그리는 순서다.
GROUND, SWIRL, BODY, SHINE, EDGE, HOT, RAYS, HALO = range(8)
ADDITIVE_LAYERS = (True, False, False, True, False, True, True, True)
TEXTURED_LAYERS = (BODY, SHINE)

# 지면 빛
GROUND_SECONDS = .16
GROUND_OFFSET_Y = 46
GROUND_RADIUS_RATIOS = .86, .38
GROUND_COLOR = 255, 18, 66
GROUND_ALPHA = .16
GLOW_SEGMENTS = 22

# 플립북. 크기는 폭발 크기의 비율이고 퍼지며 조금 커진다.
SPRITE_BASE_SCALE, SPRITE_GROWTH_SCALE = .86, .42
SHINE_ALPHA, SHINE_FADE_RATIO = .12, .8
UV_INSET = .002

# 휜 칼날: (시작 각, 길이 비율, 휨, 굵기 비율, 지연). 지연은 수명 비율이다.
BLADES = ((0., 1., 1.45, 1.15, 0.), (1.05, .62, .80, .60, .07), (2.2, .88, 1.15, .90, .03),
          (3.45, .98, .95, .85, .01), (4.3, .52, 1.30, .55, .10), (5.25, .74, .70, .70, .05))
# 겹: (빨강, 초록, 파랑, 폭 비율, 불투명도)
BLADE_PASSES = ((226, 46, 96, 1., .56), (255, 140, 172, .46, .32))
BLADE_SEGMENTS = 22
BLADE_REACH_RATIO, BLADE_WIDTH_RATIO = .55, .098
BLADE_HEAD_SECONDS_RATIO = .66
BLADE_SPIN_RADIANS = .55

# 원형 충격파. 속을 채우지 않고 안쪽 꼬리는 옅게, 앞날은 가늘게 둔다.
RING_DELAY_SECONDS = .025
RING_SECONDS, HEAVY_RING_SECONDS = .22, .28
RING_START_RATIO = .24
RING_REACH_RATIO, HEAVY_RING_REACH_RATIO = .54, .68
RING_STRENGTH, HEAVY_RING_STRENGTH = .55, 1.
RING_WIDTH_SCALE, HEAVY_RING_WIDTH_SCALE = 1., 1.45
RING_NARROWING = .72
RING_FADE_POWER = 1.25
RING_SEGMENTS = 72
# 단면: (반지름 차, 빨강, 초록, 파랑, 불투명도)
EDGE_PROFILE = ((-17, 236, 8, 62, 0.), (-8, 236, 8, 62, .035), (-3, 255, 62, 112, .14), (0, 255, 62, 112, .42),
                (3, 236, 8, 62, 0.))
HOT_PROFILE = ((-3.2, 255, 62, 112, 0.), (-.6, 255, 226, 238, .30), (.3, 255, 226, 238, .30),
               (2.1, 255, 62, 112, 0.))

# 방전 가시. 파편이 아니므로 중력을 받지 않는다.
RAY_START_RATIO = .12
RAY_LENGTH_SCALE = 1.5
RAY_NECK_RATIO = .2
RAY_WIDTH_SCALE = .5
RAY_TAIL_COLOR, RAY_BODY_COLOR, RAY_TIP_COLOR = (236, 8, 62), (255, 62, 112), (255, 226, 238)

# 터지는 순간의 섬광: (반경 비율, 빨강, 초록, 파랑, 불투명도)
HALO_SECONDS = .07
HALO_GLOWS = ((.50, 255, 34, 90, .20), (.20, 255, 236, 244, .55))

# row는 (x, y, 나이, 크기, 회전, 모양 변형, 강타, 가시 수, 가시 값...)이다.
RAY_AT, RAY_STRIDE = 8, 5
ROW_VALUES = RAY_AT + HEAVY_RAY_COUNT * RAY_STRIDE
# 폭발 하나가 층마다 쓸 수 있는 최대 정점 수
LAYER_VERTICES = (
    GLOW_SEGMENTS * 3, len(BLADES) * len(BLADE_PASSES) * BLADE_SEGMENTS * 2 * 6, 12, 12,
    (len(EDGE_PROFILE) - 1) * RING_SEGMENTS * 6, (len(HOT_PROFILE) - 1) * RING_SEGMENTS * 6,
    HEAVY_RAY_COUNT * 6, len(HALO_GLOWS) * GLOW_SEGMENTS * 3,
)
VERTEX_DTYPE = np.dtype({
    "names": ("x", "y", "red", "green", "blue", "alpha", "u", "v"),
    "formats": ("<f4", "<f4", "u1", "u1", "u1", "u1", "<f4", "<f4"),
    "offsets": (0, 4, 8, 9, 10, 11, 12, 16), "itemsize": 20,
})


def _smooth(low, high, value):
    k = min(1., max(0., (value - low) / (high - low)))
    return k * k * (3 - 2 * k)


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


def _glow(vertices, cursor, layer, view, x, y, rx, ry, red, green, blue, alpha):
    for i in range(GLOW_SEGMENTS):
        _vertex(vertices, cursor, layer, view, x, y, red, green, blue, alpha)
        for step in (i, i + 1):
            angle = tau * (step % GLOW_SEGMENTS) / GLOW_SEGMENTS
            _vertex(vertices, cursor, layer, view, x + cos(angle) * rx, y + sin(angle) * ry, red, green, blue, 0.)


def _sprite(vertices, cursor, layer, view, x, y, size, turn, variant, progress, alpha):
    """중심을 원점으로 돌린 플립북 사각형. 이웃 프레임은 알파로 이어 붙인다."""
    position = min(.999, progress) * (FRAME_COUNT - 1)
    first = int(position)
    cosine, sine = cos(turn), sin(turn)
    for step in range(2):
        frame = first if step == 0 else min(FRAME_COUNT - 1, first + 1)
        weight = 1. if step == 0 else position - first
        if weight <= .02:
            continue
        for corner in (0, 1, 2, 0, 2, 3):
            u = 1 if corner == 1 or corner == 2 else 0
            v = 1 if corner >= 2 else 0
            local_x, local_y = (u - .5) * size, (v - .5) * size
            index = cursor[layer]
            _vertex(vertices, cursor, layer, view, x + local_x * cosine - local_y * sine,
                    y + local_x * sine + local_y * cosine, 255, 255, 255, alpha * weight)
            vertices[index]["u"] = (frame + min(1 - UV_INSET, max(UV_INSET, u))) / FRAME_COUNT
            vertices[index]["v"] = (variant + min(1 - UV_INSET, max(UV_INSET, v))) / VARIANT_COUNT


def _blades(vertices, cursor, view, blades, passes, x, y, size, turn, t):
    """가장자리 불투명도가 0인 휜 칼날. 머리가 먼저 뻗고 꼬리가 안쪽부터 따라가며 사라진다."""
    spin = BLADE_SPIN_RADIANS * (1 - (1 - t) ** 2.2)
    fade = _smooth(0., .07, t) * (1 - _smooth(.56, 1., t))
    if fade <= 0:
        return
    rows = np.empty((BLADE_SEGMENTS + 1, 3, 3))
    for b in range(len(blades)):
        start_angle, length, sweep, fat, lag = (blades[b, 0], blades[b, 1], blades[b, 2], blades[b, 3],
                                                blades[b, 4])
        local = max(0., (t - lag) / (1 - lag))
        head = 1 - (1 - min(1., local / BLADE_HEAD_SECONDS_RATIO)) ** 2.4
        tail = .96 * _smooth(.18, 1.12, local) ** 1.2
        if head - tail < .02:
            continue
        thick = size * BLADE_WIDTH_RATIO * fat * (1 - .55 * _smooth(.40, 1., local))
        for p in range(len(passes)):
            red, green, blue = int(passes[p, 0]), int(passes[p, 1]), int(passes[p, 2])
            wide, alpha = passes[p, 3], passes[p, 4]
            for index in range(BLADE_SEGMENTS + 1):
                k = index / BLADE_SEGMENTS
                s = tail + (head - tail) * k
                radius = size * BLADE_REACH_RATIO * length * s ** .72
                theta = turn + start_angle + sweep * s + spin
                # 머리 쪽이 굵고 밝으며 꼬리는 실처럼 가늘어진다.
                half = thick * wide * max(0., sin(pi * k ** 1.5)) ** 1.1 * (.35 + .65 * s ** .5)
                for lane in range(3):
                    off = half if lane == 0 else 0. if lane == 1 else -half
                    rows[index, lane, 0] = x + cos(theta) * (radius + off)
                    rows[index, lane, 1] = y + sin(theta) * (radius + off)
                    rows[index, lane, 2] = alpha * fade * (.25 + .75 * k ** .8) if lane == 1 else 0.
            for index in range(BLADE_SEGMENTS):
                for lane in range(2):
                    for row, column in ((0, 0), (0, 1), (1, 1), (0, 0), (1, 1), (1, 0)):
                        _vertex(vertices, cursor, SWIRL, view, rows[index + row, lane + column, 0],
                                rows[index + row, lane + column, 1], red, green, blue,
                                rows[index + row, lane + column, 2])


def _ring(vertices, cursor, layer, view, profile, x, y, radius, width, strength):
    for band in range(len(profile) - 1):
        for segment in range(RING_SEGMENTS):
            # 사각형 (안 a0, 밖 a0, 밖 a1, 안 a1)을 삼각형 둘로 나눈다.
            for corner in (0, 1, 2, 0, 2, 3):
                row = band + (1 if corner == 1 or corner == 2 else 0)
                step = segment + (1 if corner >= 2 else 0)
                angle = tau * step / RING_SEGMENTS
                r = max(0., radius + profile[row, 0] * width)
                _vertex(vertices, cursor, layer, view, x + cos(angle) * r, y + sin(angle) * r,
                        int(profile[row, 1]), int(profile[row, 2]), int(profile[row, 3]), profile[row, 4] * strength)


def _fill_blasts(vertices, cursor, rows, view, blades, passes, edge_profile, hot_profile, halos):
    for h in range(len(rows)):
        row = rows[h]
        x, y, age, size, turn = row[0], row[1], row[2], row[3], row[4]
        variant, heavy, ray_count = int(row[5]), row[6] > 0, int(row[7])
        t = age / OVERDRIVE_BLAST_SECONDS
        if age < GROUND_SECONDS:
            fade = (1 - age / GROUND_SECONDS) ** 1.4
            _glow(vertices, cursor, GROUND, view, x, y + GROUND_OFFSET_Y, size * GROUND_RADIUS_RATIOS[0],
                  size * GROUND_RADIUS_RATIOS[1], GROUND_COLOR[0], GROUND_COLOR[1], GROUND_COLOR[2],
                  GROUND_ALPHA * fade)
        _blades(vertices, cursor, view, blades, passes, x, y, size, turn, t)
        growth = size * (SPRITE_BASE_SCALE + SPRITE_GROWTH_SCALE * (1 - (1 - t) ** 3))
        _sprite(vertices, cursor, BODY, view, x, y, growth, turn, variant, t, 1.)
        _sprite(vertices, cursor, SHINE, view, x, y, growth, turn, variant, t,
                SHINE_ALPHA * (1 - SHINE_FADE_RATIO * t))
        # 원형 충격파. 퍼질수록 얇아진다.
        ring_age = age - RING_DELAY_SECONDS
        seconds = HEAVY_RING_SECONDS if heavy else RING_SECONDS
        if 0 <= ring_age < seconds:
            k = ring_age / seconds
            radius = size * RING_START_RATIO + size * (HEAVY_RING_REACH_RATIO if heavy else RING_REACH_RATIO) * (
                1 - (1 - k) ** 3)
            strength = (HEAVY_RING_STRENGTH if heavy else RING_STRENGTH) * (1 - k) ** RING_FADE_POWER
            width = (HEAVY_RING_WIDTH_SCALE if heavy else RING_WIDTH_SCALE) * (1 - RING_NARROWING * k)
            _ring(vertices, cursor, EDGE, view, edge_profile, x, y, radius, width, strength)
            _ring(vertices, cursor, HOT, view, hot_profile, x, y, radius, width, strength)
        if age < HALO_SECONDS:
            fade = 1 - age / HALO_SECONDS
            for index in range(len(halos)):
                reach = size * halos[index, 0]
                _glow(vertices, cursor, HALO, view, x, y, reach, reach, int(halos[index, 1]), int(halos[index, 2]),
                      int(halos[index, 3]), halos[index, 4] * fade)
        for ray in range(ray_count):
            at = RAY_AT + ray * RAY_STRIDE
            angle, speed, length, thickness, life = row[at], row[at + 1], row[at + 2], row[at + 3], row[at + 4]
            if age >= life:
                continue
            k = age / life
            head = speed * (1 - (1 - k) ** 2) * life + size * RAY_START_RATIO
            tail = max(0., head - length * RAY_LENGTH_SCALE * (1 - k))
            ax, ay = cos(angle), sin(angle)
            neck = head - (head - tail) * RAY_NECK_RATIO
            half = thickness * RAY_WIDTH_SCALE
            for corner in (0, 1, 2, 0, 2, 3):
                if corner == 0:
                    _vertex(vertices, cursor, RAYS, view, x + ax * tail, y + ay * tail, RAY_TAIL_COLOR[0],
                            RAY_TAIL_COLOR[1], RAY_TAIL_COLOR[2], 0.)
                elif corner == 2:
                    _vertex(vertices, cursor, RAYS, view, x + ax * head, y + ay * head, RAY_TIP_COLOR[0],
                            RAY_TIP_COLOR[1], RAY_TIP_COLOR[2], 1 - k)
                else:
                    side = half if corner == 1 else -half
                    _vertex(vertices, cursor, RAYS, view, x + ax * neck - ay * side, y + ay * neck + ax * side,
                            RAY_BODY_COLOR[0], RAY_BODY_COLOR[1], RAY_BODY_COLOR[2], 1 - k)


if njit is not None and not config.DISABLE_JIT:
    _smooth = njit(cache=True)(_smooth)
    _vertex = njit(cache=True)(_vertex)
    _glow = njit(cache=True)(_glow)
    _sprite = njit(cache=True)(_sprite)
    _blades = njit(cache=True)(_blades)
    _ring = njit(cache=True)(_ring)
    _fill_blasts = njit(cache=True)(_fill_blasts)


def pack_blast(row, blast, age_seconds):
    if len(blast.rays) > HEAVY_RAY_COUNT:
        raise ValueError(f"방전 가시는 {HEAVY_RAY_COUNT}개까지 지원한다.")
    row[:RAY_AT] = (blast.origin.x, blast.origin.y, age_seconds, blast.size, blast.turn, blast.variant,
                    blast.heavy, len(blast.rays))
    for index, ray in enumerate(blast.rays):
        row[RAY_AT + index * RAY_STRIDE:RAY_AT + (index + 1) * RAY_STRIDE] = ray


class PicoOverdriveBlast:
    """창과 폭발 상태는 외부가 소유한다. 아틀라스가 없으면 플립북 두 층만 생략한다."""

    def __init__(self, renderer, *, atlas_directory=None, capacity=4):
        self.renderer = renderer
        pico = renderer.pico
        if (ct.sizeof(pico.SDL_Vertex) != VERTEX_DTYPE.itemsize or pico.SDL_Vertex.position.offset != 0
                or pico.SDL_Vertex.color.offset != 8 or pico.SDL_Vertex.tex_coord.offset != 12):
            raise RuntimeError("Overdrive 폭발의 정점 배치가 SDL_Vertex와 다르다.")
        self.texture = None
        self.capacity = 0
        self.vertices = self.indices = self.packed = None
        self.rows = np.empty((0, ROW_VALUES))
        self.cursor = np.zeros(len(LAYER_VERTICES), dtype=np.int64)
        self.starts = self.cursor.copy()
        self.view = np.zeros(3)
        self.blades = np.array(BLADES, dtype=np.float64)
        self.passes = np.array(BLADE_PASSES, dtype=np.float64)
        self.edge_profile = np.array(EDGE_PROFILE, dtype=np.float64)
        self.hot_profile = np.array(HOT_PROFILE, dtype=np.float64)
        self.halos = np.array(HALO_GLOWS, dtype=np.float64)
        self.stats = dict(blasts=0, submits=0)
        try:
            self._load_atlas(atlas_directory or BLAST_ATLAS_DIRECTORY)
            self._reserve(capacity)
            # 교전 중 첫 폭발에서 컴파일하지 않도록 로딩에서 한 번 실행한다.
            self._fill(np.zeros((0, ROW_VALUES)))
        except BaseException:
            self.close()
            raise

    def _load_atlas(self, directory):
        pico = self.renderer.pico
        path = directory / f"{BLAST_ATLAS_NAME}.png"
        if not path.is_file():
            warnings.warn(f"Overdrive 폭발 플립북을 생략한다. 없는 파일: {path.name}. "
                          "python automate/run.py od-blast-atlas 로 준비한다.", RuntimeWarning)
            return
        self.texture = pico.IMG_LoadTexture(pico.renderer, str(path).encode("utf-8"))
        if not self.texture:
            raise OSError(f"Overdrive 폭발 아틀라스 로딩 실패: {path}")
        if pico.SDL_SetTextureScaleMode(self.texture, pico.SDL_ScaleModeLinear):
            raise RuntimeError(f"Overdrive 폭발 아틀라스 필터 설정 실패: {path}")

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
        self.indices = sequential_index_array(max(LAYER_VERTICES) * self.capacity)
        self.rows = np.zeros((self.capacity, ROW_VALUES))

    def _fill(self, rows):
        self.cursor[:] = self.starts
        _fill_blasts(self.packed, self.cursor, rows, self.view, self.blades, self.passes, self.edge_profile,
                     self.hot_profile, self.halos)

    def draw(self, camera, contact):
        now = contact.time_seconds
        alive = [blast for blast in contact.blasts if 0 <= now - blast.created_seconds < OVERDRIVE_BLAST_SECONDS]
        self.stats = dict(blasts=len(alive), submits=0)
        if not alive:
            return
        self._reserve(len(alive))
        for index, blast in enumerate(alive):
            pack_blast(self.rows[index], blast, now - blast.created_seconds)
        screen_x, screen_y = camera.world_to_screen((0, 0))
        self.view[:] = screen_x, screen_y, camera.zoom
        self._fill(self.rows[:len(alive)])
        pico = self.renderer.pico
        self.renderer.flush_batch()
        previous = ct.c_int()
        pico.SDL_GetRenderDrawBlendMode(pico.renderer, ct.byref(previous))
        vertex_size = ct.sizeof(pico.SDL_Vertex)
        try:
            for layer, additive in enumerate(ADDITIVE_LAYERS):
                count = int(self.cursor[layer] - self.starts[layer])
                texture = self.texture if layer in TEXTURED_LAYERS else None
                if not count or layer in TEXTURED_LAYERS and not texture:
                    continue
                mode = pico.SDL_BLENDMODE_ADD if additive else pico.SDL_BLENDMODE_BLEND
                if texture:
                    pico.SDL_SetTextureBlendMode(texture, mode)
                else:
                    pico.SDL_SetRenderDrawBlendMode(pico.renderer, mode)
                first = ct.cast(ct.byref(self.vertices, int(self.starts[layer]) * vertex_size),
                                ct.POINTER(pico.SDL_Vertex))
                if pico.SDL_RenderGeometry(pico.renderer, texture, first, count, self.indices, count):
                    raise RuntimeError("Overdrive 폭발 그리기 실패")
                self.stats["submits"] += 1
        finally:
            pico.SDL_SetRenderDrawBlendMode(pico.renderer, previous.value)

    def close(self):
        if self.texture:
            self.renderer.pico.SDL_DestroyTexture(self.texture)
            self.texture = None
        self.vertices = self.indices = self.packed = None
        self.rows = np.empty((0, ROW_VALUES))
        self.capacity = 0
