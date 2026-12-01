"""총탄 직격의 가시 섬광·도탄·불꽃 소나기·파면(Numba 정점)과 화염·먼지 플립북을 그린다.

층 순서는 지면 빛(가산) → 강타 먼지 → 평타 먼지 → 화염(일반) → 화염 발광(가산) → 색 본체 → 밝은 빛(가산)이다.
"""

import ctypes as ct
from math import cos, exp, sin, sqrt, tau
import warnings

import numpy as np

from ferrial_drive.assets.hit_vfx import (CELL_PIXELS, FRAME_COUNT, HIT_ATLAS_DIRECTORY, HIT_ATLAS_NAMES,
                                          JET_ORIGIN_U, VARIANT_COUNT)
from ferrial_drive.combat.gun_hit_effects import GUN_HIT_SECONDS
from .energy_tones import energy_tones

try:
    from numba import config, njit
except ModuleNotFoundError as error:
    if error.name != "numba":
        raise
    config = njit = None


FLASH_SECONDS = .065
FIRE_SECONDS = .13
NORMAL_DUST_SECONDS = .24
MAX_SPIKES, MAX_RICOCHETS, MAX_POPS, MAX_SHOWER = 10, 4, 3, 28

# 아래 표현 값의 길이·속도는 월드 픽셀, 시간은 초, 각도는 라디안, 색은 RGB, 알파는 0~1이다.
# 타원 분할 수와 파면 점 수는 정점 버퍼 크기 계산에도 쓴다.

# 강타의 지면 빛. 색은 에너지 발광색을 GROUND_TINT 쪽으로 섞는다.
GROUND_SECONDS = .11
GROUND_FADE_POWER = 1.6
GROUND_OFFSET_Y = 40
GROUND_RADIUS_X, GROUND_RADIUS_Y = 120, 56
GROUND_SEGMENTS = 20
GROUND_TINT = 255, 164, 76
GROUND_TINT_RATIO = .55
GROUND_ALPHA = .30

# 2차 섬광: 타원 발광과 십자 가시. 가시의 길이·폭은 섬광 크기의 비율이다.
POP_SECONDS = .05
POP_GLOW_SCALE = 1.5
POP_GLOW_SEGMENTS = 12
POP_GLOW_COLOR = 255, 170, 74
POP_GLOW_ALPHA = .55
POP_ARMS = 4
POP_LONG_ARM_SCALE, POP_SHORT_ARM_SCALE = 2.1, 1.2
POP_ARM_WIDTH_SCALE = .2
POP_ARM_COLOR = 255, 238, 205

# 가시 한 개의 모양. 시작점에서 길이의 SHOULDER 지점이 가장 넓다.
SPIKE_SHOULDER_RATIO = .28
SPIKE_SPREAD_SCALE = 1.35
SPIKE_EDGE_ALPHA = .08
SPIKE_VERTICES = 4 * 3

# 강타의 파면 호. (시작각, 길이)
RING_ARCS = ((.35, 1.25), (2.45, .9), (4.2, 1.45))
RING_SECONDS = .075
RING_RADIUS, RING_GROWTH = 18, 58
RING_WIDTH, RING_MIN_WIDTH = 3.2, .6
RING_POINTS = 15
RING_TURN_RATIO = .3
RING_TAPER_POWER = .7
RING_INNER_WIDTHS, RING_OUTER_WIDTHS = 2.2, .4
RING_DEPTH_RATIO = .46
RING_ALPHA = .85

# 불꽃 소나기. 감속 계수(1/초), 세로 투영 비율, 중력(픽셀/초²)
SHOWER_DRAG = 4.5
SHOWER_VERTICAL_RATIO = .72
SHOWER_GRAVITY = 620
SHOWER_TAIL_SECONDS = .022
SHOWER_RED = 255
SHOWER_HOT_GREEN, SHOWER_COOL_GREEN = 240, 106
SHOWER_HOT_BLUE, SHOWER_COOL_BLUE = 190, 26
SHOWER_COOL_RATE = 1.4
SHOWER_FADE_START = .5
SHOWER_TIP_WIDTHS = 2
SHOWER_TIP_ALPHA = .4

# 접점 섬광: 발광 타원, 에너지색 가시와 흰 심, 중앙 흰 점
FLASH_REACH_BASE, FLASH_REACH_GROWTH = .72, .55
FLASH_NORMAL_REACH_SCALE = .82
FLASH_GLOW_RADIUS_X, FLASH_GLOW_RADIUS_Y = 56, 50
FLASH_GLOW_SHRINK = .4
FLASH_GLOW_SEGMENTS = 18
FLASH_ACCENT_GLOW_ALPHA, FLASH_NORMAL_GLOW_ALPHA = .55, .34
FLASH_SPIKE_SHRINK = .55
FLASH_CORE_LENGTH_RATIO, FLASH_CORE_WIDTH_RATIO = .62, .72
FLASH_DOT_RADIUS = 18
FLASH_DOT_SEGMENTS = 12

# 도탄. SOLID는 본체, CORE는 밝은 심의 가산 층이다.
RICOCHET_DRAG = 7.
RICOCHET_GRAVITY = 220
RICOCHET_TAIL_DROP_RATIO = .6
RICOCHET_NARROWING = .6
RICOCHET_FADE_START, RICOCHET_FADE_SPAN = .45, .55
RICOCHET_SOLID_WIDTH_SCALE, RICOCHET_CORE_WIDTH_SCALE = 1.7, .72
RICOCHET_SOLID_COLOR, RICOCHET_CORE_COLOR = (255, 140, 34), (255, 244, 206)
RICOCHET_SOLID_TAIL_COLOR, RICOCHET_CORE_TAIL_COLOR = (214, 78, 20), (255, 170, 60)
RICOCHET_SOLID_ALPHA = .72
RICOCHET_NECK_WIDTHS = 3

# 강타 먼지. 반경 배율은 피격마다 뽑은 먼지 반경에 곱한다.
SMOKE_TRAVEL_SPEED_RATIO, SMOKE_DRAG = .5, 6
SMOKE_LIT_DELAY_SECONDS, SMOKE_LIT_FADE_SECONDS = .02, .11
SMOKE_BACK_OFFSET = 12
SMOKE_RISE_SPEED = 36
SMOKE_RADIUS_SCALE = 2.35
SMOKE_TILT_RADIANS = .35
SMOKE_ORIGIN_U = .5
SMOKE_COLOR, SMOKE_LIT_COLOR = (176, 160, 146), (255, 188, 112)
SMOKE_ALPHA = .74
SMOKE_FADE_IN_SECONDS = .024

# 강타 화염. 정면 분출과 옆 분출의 크기(피격 크기 배율에 곱함)와 지연
FIRE_MAIN_SIZE, FIRE_SIDE_SIZE = 172, 104
FIRE_SIDE_DELAY_SECONDS = .012
FIRE_SIDE_ANGLE, FIRE_SIDE_ANGLE_SWING = 1.35, .5
FIRE_PROGRESS_START, FIRE_PROGRESS_SPAN = .05, .82
FIRE_GLOW_COLOR = 255, 214, 150
FIRE_GLOW_ALPHA = .34

# 평타 먼지
DUST_TRAVEL_SPEED_RATIO, DUST_DRAG = .25, 8
DUST_RISE_SPEED = 14
DUST_RADIUS_SCALE = 3.1
DUST_PROGRESS_SPAN = .93
DUST_COLOR, DUST_END_COLOR = (246, 224, 190), (186, 164, 140)
DUST_ALPHA = .84

SPIKE_AT = 11
RICOCHET_AT = SPIKE_AT + MAX_SPIKES * 3
POP_AT = RICOCHET_AT + MAX_RICOCHETS * 5
SHOWER_AT = POP_AT + MAX_POPS * 5
ROW_VALUES = SHOWER_AT + MAX_SHOWER * 5
# 피격 하나가 층마다 쓸 수 있는 최대 정점 수
GROUND_VERTICES = GROUND_SEGMENTS * 3
SOLID_VERTICES = MAX_SPIKES * SPIKE_VERTICES + MAX_RICOCHETS * 6
RING_VERTICES = len(RING_ARCS) * (RING_POINTS - 1) * 2 * 6
LIGHT_VERTICES = (MAX_POPS * (POP_GLOW_SEGMENTS * 3 + POP_ARMS * SPIKE_VERTICES) + RING_VERTICES + MAX_SHOWER * 6
                  + FLASH_GLOW_SEGMENTS * 3 + MAX_SPIKES * SPIKE_VERTICES + FLASH_DOT_SEGMENTS * 3
                  + MAX_RICOCHETS * 6)
GROUND, SOLID, LIGHT = 0, 1, 2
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


def _quad(vertices, cursor, layer, view, points, colors):
    """points는 (4, 2) 좌표, colors는 (4, 4) RGBA(알파 0~1)다."""
    for corner in (0, 1, 2, 0, 2, 3):
        _vertex(vertices, cursor, layer, view, points[corner, 0], points[corner, 1], int(colors[corner, 0]),
                int(colors[corner, 1]), int(colors[corner, 2]), colors[corner, 3])


def _set(points, colors, corner, x, y, red, green, blue, alpha):
    points[corner, 0] = x
    points[corner, 1] = y
    colors[corner, 0] = red
    colors[corner, 1] = green
    colors[corner, 2] = blue
    colors[corner, 3] = alpha


def _fan(vertices, cursor, layer, view, x, y, rx, ry, segments, red, green, blue, inner):
    """중심에서 투명한 가장자리로 감쇠하는 타원."""
    for i in range(segments):
        _vertex(vertices, cursor, layer, view, x, y, red, green, blue, inner)
        for step in (i, (i + 1) % segments):
            _vertex(vertices, cursor, layer, view, x + cos(tau * step / segments) * rx,
                    y + sin(tau * step / segments) * ry, red, green, blue, 0.)


def _spike(vertices, cursor, layer, view, x, y, angle, length, width, red, green, blue, alpha):
    """중심선은 밝고 양 옆은 투명해 단색 다각형의 윤곽이 생기지 않는 가시."""
    ax, ay = cos(angle), sin(angle)
    nx, ny = -ay, ax
    mx, my = x + ax * length * SPIKE_SHOULDER_RATIO, y + ay * length * SPIKE_SHOULDER_RATIO
    lx, ly = mx + nx * width * SPIKE_SPREAD_SCALE, my + ny * width * SPIKE_SPREAD_SCALE
    rx, ry = mx - nx * width * SPIKE_SPREAD_SCALE, my - ny * width * SPIKE_SPREAD_SCALE
    tx, ty = x + ax * length, y + ay * length
    for part in range(4):
        side_x, side_y = (lx, ly) if part < 2 else (rx, ry)
        if part % 2 == 0:  # 시작점, 옆, 중심
            _vertex(vertices, cursor, layer, view, x, y, red, green, blue, alpha)
            _vertex(vertices, cursor, layer, view, side_x, side_y, red, green, blue, alpha * SPIKE_EDGE_ALPHA)
            _vertex(vertices, cursor, layer, view, mx, my, red, green, blue, alpha)
        else:  # 중심, 옆, 끝
            _vertex(vertices, cursor, layer, view, mx, my, red, green, blue, alpha)
            _vertex(vertices, cursor, layer, view, side_x, side_y, red, green, blue, alpha * SPIKE_EDGE_ALPHA)
            _vertex(vertices, cursor, layer, view, tx, ty, red, green, blue, 0.)


def _fill_hits(vertices, cursor, rows, tones, view):
    """tones는 (glow, body, pale) RGB 행이다. cursor는 층별 다음 정점 번호다."""
    points = np.empty((4, 2))
    colors = np.empty((4, 4))
    ring = np.empty((RING_POINTS * 3, 3))
    glow_red, glow_green, glow_blue = int(tones[0, 0]), int(tones[0, 1]), int(tones[0, 2])
    body_red, body_green, body_blue = int(tones[1, 0]), int(tones[1, 1]), int(tones[1, 2])
    pale_red, pale_green, pale_blue = int(tones[2, 0]), int(tones[2, 1]), int(tones[2, 2])
    for h in range(len(rows)):
        row = rows[h]
        cx, cy, back, age, size = row[0], row[1], row[2], row[3], row[4]
        accent, turn = row[5] > 0, row[6]
        spike_count, ricochet_count = int(row[7]), int(row[8])
        pop_count, shower_count = int(row[9]), int(row[10])
        if accent and age < GROUND_SECONDS:
            fade = (1 - age / GROUND_SECONDS) ** GROUND_FADE_POWER
            tint_red, tint_green, tint_blue = GROUND_TINT
            _fan(vertices, cursor, GROUND, view, cx, cy + GROUND_OFFSET_Y, GROUND_RADIUS_X * size,
                 GROUND_RADIUS_Y * size, GROUND_SEGMENTS,
                 round(glow_red + (tint_red - glow_red) * GROUND_TINT_RATIO),
                 round(glow_green + (tint_green - glow_green) * GROUND_TINT_RATIO),
                 round(glow_blue + (tint_blue - glow_blue) * GROUND_TINT_RATIO), GROUND_ALPHA * fade)
        # 조금 늦게 터지는 작은 2차 섬광
        for pop in range(pop_count):
            at = POP_AT + pop * 5
            local = age - row[at]
            if not 0 <= local < POP_SECONDS:
                continue
            fade = 1 - local / POP_SECONDS
            px, py, rotation, reach = row[at + 1], row[at + 2], row[at + 3], row[at + 4]
            red, green, blue = POP_GLOW_COLOR
            _fan(vertices, cursor, LIGHT, view, px, py, reach * POP_GLOW_SCALE, reach * POP_GLOW_SCALE,
                 POP_GLOW_SEGMENTS, red, green, blue, POP_GLOW_ALPHA * fade)
            red, green, blue = POP_ARM_COLOR
            for arm in range(POP_ARMS):
                _spike(vertices, cursor, LIGHT, view, px, py, rotation + arm * tau / POP_ARMS,
                       reach * (POP_LONG_ARM_SCALE if arm % 2 == 0 else POP_SHORT_ARM_SCALE),
                       reach * POP_ARM_WIDTH_SCALE, red, green, blue, fade)
        # 강타의 파면. 닫힌 고리는 방울처럼 보여 길이가 다른 끊긴 호 세 개만 남긴다.
        if accent and age < RING_SECONDS:
            u = age / RING_SECONDS
            radius = size * (RING_RADIUS + RING_GROWTH * (1 - (1 - u) ** 3))
            width = RING_WIDTH * (1 - u) + RING_MIN_WIDTH
            ax, ay = cos(back), sin(back)
            for arc in range(len(RING_ARCS)):
                first, sweep = RING_ARCS[arc]
                for index in range(RING_POINTS):
                    f = index / (RING_POINTS - 1)
                    theta = first + turn * RING_TURN_RATIO + sweep * f
                    taper = max(0., 4 * f * (1 - f)) ** RING_TAPER_POWER
                    for lane in range(3):
                        r = (radius - width * RING_INNER_WIDTHS if lane == 0 else radius if lane == 1
                             else radius + width * RING_OUTER_WIDTHS)
                        along, across = cos(theta) * r * RING_DEPTH_RATIO, sin(theta) * r
                        ring[index * 3 + lane, 0] = cx + ax * along - ay * across
                        ring[index * 3 + lane, 1] = cy + ay * along + ax * across
                        ring[index * 3 + lane, 2] = RING_ALPHA * (1 - u) * taper if lane == 1 else 0.
                for index in range(RING_POINTS - 1):
                    for lane in range(2):
                        i = index * 3 + lane
                        for corner, source in enumerate((i, i + 1, i + 4, i + 3)):
                            _set(points, colors, corner, ring[source, 0], ring[source, 1],
                                 pale_red, pale_green, pale_blue, ring[source, 2])
                        _quad(vertices, cursor, LIGHT, view, points, colors)
        # 중력으로 떨어지는 불꽃 소나기
        for spark in range(shower_count):
            at = SHOWER_AT + spark * 5
            angle, speed, lift, life, width = row[at], row[at + 1], row[at + 2], row[at + 3], row[at + 4]
            if age >= life:
                continue
            k = age / life
            travel = (1 - exp(-SHOWER_DRAG * age)) / SHOWER_DRAG
            head_x = cx + cos(angle) * speed * travel
            head_y = cy + sin(angle) * speed * travel * SHOWER_VERTICAL_RATIO + lift * travel + SHOWER_GRAVITY * age * age
            earlier = max(0., age - SHOWER_TAIL_SECONDS)
            travel = (1 - exp(-SHOWER_DRAG * earlier)) / SHOWER_DRAG
            tail_x = cx + cos(angle) * speed * travel
            tail_y = (cy + sin(angle) * speed * travel * SHOWER_VERTICAL_RATIO + lift * travel
                      + SHOWER_GRAVITY * earlier * earlier)
            dx, dy = head_x - tail_x, head_y - tail_y
            length = sqrt(dx * dx + dy * dy)
            length = length if length > 0 else 1.
            nx, ny = -dy / length * width, dx / length * width
            cool = min(1., k * SHOWER_COOL_RATE)
            green = round(SHOWER_HOT_GREEN + (SHOWER_COOL_GREEN - SHOWER_HOT_GREEN) * cool)
            blue = round(SHOWER_HOT_BLUE + (SHOWER_COOL_BLUE - SHOWER_HOT_BLUE) * cool)
            alpha = 1 - _smooth((k - SHOWER_FADE_START) / (1 - SHOWER_FADE_START))
            _set(points, colors, 0, tail_x, tail_y, SHOWER_RED, green, blue, 0.)
            _set(points, colors, 1, head_x + nx, head_y + ny, SHOWER_RED, green, blue, alpha)
            _set(points, colors, 2, head_x + dx / length * width * SHOWER_TIP_WIDTHS,
                 head_y + dy / length * width * SHOWER_TIP_WIDTHS, SHOWER_RED, green, blue, alpha * SHOWER_TIP_ALPHA)
            _set(points, colors, 3, head_x - nx, head_y - ny, SHOWER_RED, green, blue, alpha)
            _quad(vertices, cursor, LIGHT, view, points, colors)
        # 접점의 짧은 방향성 가시 섬광
        if age < FLASH_SECONDS:
            u = age / FLASH_SECONDS
            fade = 1 - u * u
            reach = (size * (FLASH_REACH_BASE + FLASH_REACH_GROWTH * (1 - (1 - u) ** 3))
                     * (1. if accent else FLASH_NORMAL_REACH_SCALE))
            _fan(vertices, cursor, LIGHT, view, cx, cy, FLASH_GLOW_RADIUS_X * size * (1 - FLASH_GLOW_SHRINK * u),
                 FLASH_GLOW_RADIUS_Y * size * (1 - FLASH_GLOW_SHRINK * u), FLASH_GLOW_SEGMENTS,
                 glow_red, glow_green, glow_blue,
                 (FLASH_ACCENT_GLOW_ALPHA if accent else FLASH_NORMAL_GLOW_ALPHA) * fade)
            for spike in range(spike_count):
                at = SPIKE_AT + spike * 3
                angle, length, width = row[at], row[at + 1], row[at + 2]
                _spike(vertices, cursor, SOLID, view, cx, cy, angle, length * reach,
                       width * size * (1 - FLASH_SPIKE_SHRINK * u), body_red, body_green, body_blue, fade)
                _spike(vertices, cursor, LIGHT, view, cx, cy, angle, length * reach * FLASH_CORE_LENGTH_RATIO,
                       width * size * FLASH_CORE_WIDTH_RATIO * (1 - FLASH_SPIKE_SHRINK * u), 255, 255, 255, fade)
            _fan(vertices, cursor, LIGHT, view, cx, cy, FLASH_DOT_RADIUS * size * (1 - u),
                 FLASH_DOT_RADIUS * size * (1 - u), FLASH_DOT_SEGMENTS,
                 255, 255, 255, fade)
        # 도탄 줄기. 주황색 본체 위에 밝은 심을 가산한다.
        for ricochet in range(ricochet_count):
            at = RICOCHET_AT + ricochet * 5
            angle, speed, life, tail, base_width = row[at], row[at + 1], row[at + 2], row[at + 3], row[at + 4]
            if age >= life:
                continue
            k = age / life
            head = speed * (1 - exp(-RICOCHET_DRAG * age)) / RICOCHET_DRAG
            behind = speed * (1 - exp(-RICOCHET_DRAG * max(0., age - tail))) / RICOCHET_DRAG
            drop = RICOCHET_GRAVITY * age * age
            hx, hy = cx + cos(angle) * head, cy + sin(angle) * head + drop
            tx, ty = cx + cos(angle) * behind, cy + sin(angle) * behind + drop * RICOCHET_TAIL_DROP_RATIO
            nx, ny = -sin(angle), cos(angle)
            width = base_width * (1 - RICOCHET_NARROWING * k)
            fade = 1 - _smooth((k - RICOCHET_FADE_START) / RICOCHET_FADE_SPAN)
            for layer in (SOLID, LIGHT):
                solid = layer == SOLID
                half = width * (RICOCHET_SOLID_WIDTH_SCALE if solid else RICOCHET_CORE_WIDTH_SCALE)
                red, green, blue = RICOCHET_SOLID_COLOR if solid else RICOCHET_CORE_COLOR
                tail_red, tail_green, tail_blue = RICOCHET_SOLID_TAIL_COLOR if solid else RICOCHET_CORE_TAIL_COLOR
                alpha = RICOCHET_SOLID_ALPHA * fade if solid else fade
                neck_x = hx - cos(angle) * width * RICOCHET_NECK_WIDTHS
                neck_y = hy - sin(angle) * width * RICOCHET_NECK_WIDTHS
                _set(points, colors, 0, tx, ty, tail_red, tail_green, tail_blue, 0.)
                _set(points, colors, 1, neck_x + nx * half, neck_y + ny * half, red, green, blue, alpha)
                _set(points, colors, 2, hx, hy, red, green, blue, alpha)
                _set(points, colors, 3, neck_x - nx * half, neck_y - ny * half, red, green, blue, alpha)
                _quad(vertices, cursor, layer, view, points, colors)


if njit is not None and not config.DISABLE_JIT:
    _smooth = njit(cache=True)(_smooth)
    _vertex = njit(cache=True)(_vertex)
    _quad = njit(cache=True)(_quad)
    _set = njit(cache=True)(_set)
    _fan = njit(cache=True)(_fan)
    _spike = njit(cache=True)(_spike)
    _fill_hits = njit(cache=True)(_fill_hits)


def _mix(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def pack_hit(row, hit, age_seconds):
    row[:SPIKE_AT] = (*hit.center, hit.back_angle, age_seconds, hit.size, hit.accent, hit.turn,
                      len(hit.spikes), len(hit.ricochets), len(hit.pops), len(hit.shower))
    for start, stride, values in ((SPIKE_AT, 3, hit.spikes), (RICOCHET_AT, 5, hit.ricochets),
                                  (POP_AT, 5, hit.pops), (SHOWER_AT, 5, hit.shower)):
        if values:
            row[start:start + stride * len(values)] = [value for item in values for value in item]


class _Flipbook:
    """플립북 한 장의 사각형을 모아 한 번에 제출한다. 정점 저장소는 재사용한다."""

    def __init__(self, pico):
        self.pico = pico
        self.vertices = self.indices = None
        self.capacity = self.count = 0

    def add(self, camera, x, y, size, turn, origin_u, variant, progress, rgb, alpha, *, mirror=False):
        """분출 원점(origin_u)을 (x, y)에 맞춘다. 이웃 프레임은 알파로 이어 붙인다."""
        position = min(.999, max(0., progress)) * (FRAME_COUNT - 1)
        first = int(position)
        inset = .5 / CELL_PIXELS
        cosine, sine = cos(turn), sin(turn)
        for frame, weight in ((first, 1.), (min(FRAME_COUNT - 1, first + 1), position - first)):
            if weight <= .02:
                continue
            self._reserve(self.count + 6)
            corners = []
            for u, v in ((0, 0), (1, 0), (1, 1), (0, 1)):
                local_x, local_y = (u - origin_u) * size, (v - .5) * size
                if mirror:
                    local_y = -local_y
                screen = camera.world_to_screen((x + local_x * cosine - local_y * sine,
                                                 y + local_x * sine + local_y * cosine))
                uv = ((frame + min(1 - inset, max(inset, u))) / FRAME_COUNT,
                      (variant + min(1 - inset, max(inset, v))) / VARIANT_COUNT)
                corners.append((screen, uv))
            opacity = round(255 * min(1., max(0., alpha * weight)))
            for corner in (0, 1, 2, 0, 2, 3):
                (screen_x, screen_y), (u, v) = corners[corner]
                vertex = self.vertices[self.count]
                vertex.position.x, vertex.position.y = screen_x, screen_y
                vertex.tex_coord.x, vertex.tex_coord.y = u, v
                vertex.color.r, vertex.color.g, vertex.color.b = rgb
                vertex.color.a = opacity
                self.count += 1

    def _reserve(self, required):
        if required <= self.capacity:
            return
        capacity = max(required, 96, self.capacity * 2)
        vertices = (self.pico.SDL_Vertex * capacity)()
        if self.count:
            ct.memmove(vertices, self.vertices, self.count * ct.sizeof(self.pico.SDL_Vertex))
        self.vertices, self.capacity = vertices, capacity
        self.indices = (ct.c_int * capacity)(*range(capacity))


class PicoGunHitEffects:
    """창과 피격 상태는 외부가 소유한다. 아틀라스가 없으면 화염·먼지만 생략한다."""

    def __init__(self, renderer, *, atlas_directory=None, capacity=64):
        self.renderer = renderer
        pico = renderer.pico
        if (ct.sizeof(pico.SDL_Vertex) != VERTEX_DTYPE.itemsize or pico.SDL_Vertex.position.offset != 0
                or pico.SDL_Vertex.color.offset != 8 or pico.SDL_Vertex.tex_coord.offset != 12):
            raise RuntimeError("총 피격 효과의 정점 배치가 SDL_Vertex와 다르다.")
        self.textures = {}
        self.books = {name: _Flipbook(pico) for name in ("smoke", "jet", "fire", "glow")}
        self.capacity = 0
        self.vertices = self.indices = None
        self.rows = np.empty((0, ROW_VALUES))
        self.cursor = np.zeros(3, dtype=np.int64)
        self.stats = dict(hits=0, submits=0)
        try:
            self._load_atlases(atlas_directory or HIT_ATLAS_DIRECTORY)
            # 교전 중에 버퍼를 다시 만들거나 커널을 컴파일하지 않도록 미리 준비한다.
            self._reserve(capacity)
            self.cursor[:] = self._layer_starts()
            _fill_hits(self.packed, self.cursor, np.zeros((1, ROW_VALUES)),
                       np.zeros((3, 3), dtype=np.uint8), np.array((0., 0., 1.)))
        except BaseException:
            self.close()
            raise

    def _load_atlases(self, directory):
        pico = self.renderer.pico
        paths = {name: directory / f"{name}.png" for name in HIT_ATLAS_NAMES}
        missing = [path.name for path in paths.values() if not path.is_file()]
        if missing:
            warnings.warn(f"총 피격 화염·먼지를 생략한다. 없는 파일: {', '.join(missing)}. "
                          "python automate/run.py hit-vfx-atlas 로 준비한다.", RuntimeWarning)
            return
        for name, path in paths.items():
            texture = pico.IMG_LoadTexture(pico.renderer, str(path).encode("utf-8"))
            if not texture:
                raise OSError(f"총 피격 아틀라스 로딩 실패: {path}")
            self.textures[name] = texture
            if pico.SDL_SetTextureScaleMode(texture, pico.SDL_ScaleModeLinear):
                raise RuntimeError(f"총 피격 아틀라스 필터 설정 실패: {path}")

    def _layer_starts(self):
        return 0, self.capacity * GROUND_VERTICES, self.capacity * (GROUND_VERTICES + SOLID_VERTICES)

    def _reserve(self, count):
        if count <= self.capacity:
            return
        pico = self.renderer.pico
        self.capacity = max(count, self.capacity * 2)
        total = self.capacity * (GROUND_VERTICES + SOLID_VERTICES + LIGHT_VERTICES)
        self.vertices = (pico.SDL_Vertex * total)()
        self.packed = np.ndarray((total,), dtype=VERTEX_DTYPE, buffer=self.vertices)
        # 층마다 정점 순서가 곧 삼각형 순서다.
        self.indices = (ct.c_int * (self.capacity * LIGHT_VERTICES))(*range(self.capacity * LIGHT_VERTICES))
        self.rows = np.zeros((self.capacity, ROW_VALUES))

    def _collect_flipbooks(self, camera, hit, age):
        smoke, jet, fire, glow = (self.books[name] for name in ("smoke", "jet", "fire", "glow"))
        x, y = hit.center
        kind = int(hit.turn * 997) % VARIANT_COUNT
        if hit.accent:
            t = age / GUN_HIT_SECONDS
            for index, (ox, oy, angle, speed, radius, turn, _spin) in enumerate(hit.puffs):
                travel = speed * SMOKE_TRAVEL_SPEED_RATIO * (1 - exp(-SMOKE_DRAG * age)) / SMOKE_DRAG
                lit = 1 - _smooth((age - SMOKE_LIT_DELAY_SECONDS) / SMOKE_LIT_FADE_SECONDS)
                # 명암이 위쪽 광원이라 크게 돌리지 않고 작은 기울기로 변주한다.
                smoke.add(camera, x + ox + cos(angle) * travel + cos(hit.back_angle) * SMOKE_BACK_OFFSET,
                          y + oy + sin(angle) * travel + sin(hit.back_angle) * SMOKE_BACK_OFFSET
                          - SMOKE_RISE_SPEED * age,
                          radius * SMOKE_RADIUS_SCALE, sin(turn) * SMOKE_TILT_RADIANS, SMOKE_ORIGIN_U,
                          (kind + index) % VARIANT_COUNT, t, _mix(SMOKE_COLOR, SMOKE_LIT_COLOR, lit),
                          SMOKE_ALPHA * _smooth(age / SMOKE_FADE_IN_SECONDS))
            if age < FIRE_SECONDS:
                side = (hit.back_angle
                        + (1 if kind % 2 else -1) * (FIRE_SIDE_ANGLE + FIRE_SIDE_ANGLE_SWING * sin(hit.turn)))
                for angle, size, variant, delay in (
                        (hit.back_angle, FIRE_MAIN_SIZE, kind, 0.),
                        (side, FIRE_SIDE_SIZE, (kind + 1) % VARIANT_COUNT, FIRE_SIDE_DELAY_SECONDS)):
                    local = (age - delay) / (FIRE_SECONDS - delay)
                    if local < 0:
                        continue
                    arguments = (camera, x, y, size * hit.size, angle, JET_ORIGIN_U, variant,
                                 FIRE_PROGRESS_START + FIRE_PROGRESS_SPAN * local)
                    fire.add(*arguments, (255, 255, 255), 1., mirror=cos(angle) < 0)
                    glow.add(*arguments, FIRE_GLOW_COLOR, FIRE_GLOW_ALPHA * (1 - age / FIRE_SECONDS),
                             mirror=cos(angle) < 0)
        elif age < NORMAL_DUST_SECONDS:
            t = age / NORMAL_DUST_SECONDS
            _ox, _oy, angle, speed, radius, _turn, _spin = hit.puffs[0]
            travel = speed * DUST_TRAVEL_SPEED_RATIO * (1 - exp(-DUST_DRAG * age)) / DUST_DRAG
            jet.add(camera, x + cos(angle) * travel, y + sin(angle) * travel - DUST_RISE_SPEED * age,
                    radius * DUST_RADIUS_SCALE, angle,
                    JET_ORIGIN_U, kind, t * DUST_PROGRESS_SPAN, _mix(DUST_COLOR, DUST_END_COLOR, t), DUST_ALPHA,
                    mirror=cos(angle) < 0)

    def _submit(self, vertices, vertex_count, indices, texture, additive):
        pico = self.renderer.pico
        mode = pico.SDL_BLENDMODE_ADD if additive else pico.SDL_BLENDMODE_BLEND
        if texture:
            pico.SDL_SetTextureBlendMode(texture, mode)
        else:
            pico.SDL_SetRenderDrawBlendMode(pico.renderer, mode)
        if pico.SDL_RenderGeometry(pico.renderer, texture, vertices, vertex_count, indices, vertex_count):
            raise RuntimeError("총 피격 효과 그리기 실패")
        self.stats["submits"] += 1

    def draw(self, camera, contact, energy_rgb):
        now = contact.time_seconds
        hits = [hit for hit in contact.hits if 0 <= now - hit.created_seconds < GUN_HIT_SECONDS]
        self.stats = dict(hits=len(hits), submits=0)
        if not hits:
            return
        self._reserve(len(hits))
        for book in self.books.values():
            book.count = 0
        for index, hit in enumerate(hits):
            age = now - hit.created_seconds
            pack_hit(self.rows[index], hit, age)
            if self.textures:
                self._collect_flipbooks(camera, hit, age)
        tones = energy_tones("#%02X%02X%02X" % tuple(energy_rgb))
        starts = self._layer_starts()
        self.cursor[:] = starts
        screen_x, screen_y = camera.world_to_screen((0, 0))
        _fill_hits(self.packed, self.cursor, self.rows[:len(hits)],
                   np.array((tones["glow"], tones["body"], tones["pale"]), dtype=np.uint8),
                   np.array((screen_x, screen_y, camera.zoom), dtype=np.float64))
        pico = self.renderer.pico
        self.renderer.flush_batch()
        previous = ct.c_int()
        pico.SDL_GetRenderDrawBlendMode(pico.renderer, ct.byref(previous))
        try:
            self._submit_shapes(GROUND, starts, True)
            for book, name, additive in (("smoke", "hit_smoke", False), ("jet", "hit_dust_jet", False),
                                         ("fire", "hit_fire", False), ("glow", "hit_fire", True)):
                batch = self.books[book]
                if batch.count:
                    self._submit(batch.vertices, batch.count, batch.indices, self.textures[name], additive)
            self._submit_shapes(SOLID, starts, False)
            self._submit_shapes(LIGHT, starts, True)
        finally:
            pico.SDL_SetRenderDrawBlendMode(pico.renderer, previous.value)

    def _submit_shapes(self, layer, starts, additive):
        count = int(self.cursor[layer]) - starts[layer]
        if count:
            vertex_size = ct.sizeof(self.renderer.pico.SDL_Vertex)
            first = ct.cast(ct.byref(self.vertices, starts[layer] * vertex_size),
                            ct.POINTER(self.renderer.pico.SDL_Vertex))
            self._submit(first, count, self.indices, None, additive)

    def close(self):
        for texture in self.textures.values():
            self.renderer.pico.SDL_DestroyTexture(texture)
        self.textures.clear()
        self.vertices = self.indices = self.packed = None
        self.rows = np.empty((0, ROW_VALUES))
        self.capacity = 0
        for book in self.books.values():
            book.vertices = book.indices = None
            book.capacity = book.count = 0
