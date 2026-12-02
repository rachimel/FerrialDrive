"""중앙선 부팅 로딩화면의 배치와 연출. 960×540 논리 좌표를 쓰며 GL·창에 의존하지 않는다.

canvas는 `area`(창 전체의 논리 좌표 `left, top, width, height`)와 `rect`·`image`·`quads`·`clip`·`scaled`를 제공한다.
"""

from dataclasses import dataclass
from math import ceil, floor

import numpy as np


WIDTH, HEIGHT = 960, 540
ENTER_SECONDS = 1.0
HOLD_SECONDS = 0.35
EXIT_SECONDS = 1.25
EXIT_DELAY_SECONDS = 0.05
CANCEL_SECONDS = 0.3
TIP_IN_SECONDS = 0.35
CELL = 15
GRID_LINE_STEP = 48
LOGO_CENTER_X, LOGO_TOP, LOGO_WIDTH = 260, 48, 410
TEXT_LEFT, TIP_TOP, TIP_WIDTH, TIP_LINE_HEIGHT = 56, 316, 470, 28
BAR_TOP, BAR_HEIGHT = 508, 3
# 기체는 오른쪽 끝에서 진행률 바 위에 여백을 두고 선다.
MECH_RIGHT, MECH_BOTTOM, MECH_WIDTH, MECH_HEIGHT = 936, BAR_TOP - 16, 270, 270 * 924 / 626
MECH_LEFT, MECH_TOP = MECH_RIGHT - MECH_WIDTH, MECH_BOTTOM - MECH_HEIGHT
# `ui_scale`로 줄일 때 고정하는 기준점. 로고는 왼쪽 위, 팁은 구분선 왼쪽 끝, 진행률은 왼쪽 아래, 기체는 오른쪽 아래다.
LOGO_ANCHOR, TIP_ANCHOR = (TEXT_LEFT, LOGO_TOP), (TEXT_LEFT, TIP_TOP)
STATUS_ANCHOR, MECH_ANCHOR = (TEXT_LEFT, 490), (MECH_RIGHT, MECH_BOTTOM)


@dataclass(frozen=True)
class Sprite:
    """텍스처 한 장과, 기준점에서의 위치·크기(논리 좌표)."""

    key: str
    width: float
    height: float
    offset_x: float = 0.0
    offset_y: float = 0.0
    advance: float = 0.0


@dataclass
class Tip:
    tag: Sprite
    title: Sprite
    lines: tuple


@dataclass
class State:
    progress: float = 0.0
    seconds: float = 0.0
    tip: Tip | None = None
    tip_age: float = 0.0
    label: Sprite | None = None


def rgb(color):
    return tuple(int(color[k:k + 2], 16) / 255 for k in (1, 3, 5))


def span(seconds, start, length):
    return min(1.0, max(0.0, (seconds - start) / length))


def ease_out(value):
    return 1 - (1 - value) ** 3


def ease_in_out_quint(value):
    return 16 * value ** 5 if value < .5 else 1 - (-2 * value + 2) ** 5 / 2


def _sprite(canvas, sprite, x, y, color, alpha):
    if sprite is not None and alpha > 0:
        canvas.image(sprite.key, x + sprite.offset_x, y + sprite.offset_y, sprite.width, sprite.height,
                     color, alpha)


def boot_screen(canvas, theme, sprites, state, k=1.0, ui_scale=1.0):
    """로딩 중 화면. k는 입장 때 요소가 자리 잡는 비율, ui_scale은 배경을 뺀 구성요소의 크기 배율이다."""
    left, top, width, height = canvas.area
    canvas.rect(left, top, width, height, rgb(theme["background"]), 1)
    line = rgb(theme["line"])
    for x in range(floor(left / GRID_LINE_STEP) * GRID_LINE_STEP, ceil(left + width) + 1, GRID_LINE_STEP):
        canvas.rect(x - .5, top, 1, height, line, .28)
    for y in range(floor((top - 30) / GRID_LINE_STEP) * GRID_LINE_STEP + 30, ceil(top + height) + 1,
                   GRID_LINE_STEP):
        canvas.rect(left, y - .5, width, 1, line, .28)
    highlight, surface = rgb(theme["highlight"]), rgb(theme["surface"])
    text, muted = rgb(theme["text"]), rgb(theme["muted"])
    slide = (1 - ease_out(k)) * 70
    if "mech_body" in sprites and k > 0:
        # 기체는 아래에서부터 진행률만큼 채워진다.
        x = MECH_LEFT + slide
        box = (x, MECH_TOP, MECH_WIDTH, MECH_HEIGHT)
        cut = MECH_TOP + MECH_HEIGHT * (1 - state.progress)
        with canvas.scaled(*MECH_ANCHOR, ui_scale):
            canvas.image(sprites["mech_body"].key, *box, surface, .45 * k)
            with canvas.clip(x, cut, MECH_WIDTH, MECH_TOP + MECH_HEIGHT - cut):
                canvas.image(sprites["mech_body"].key, *box, surface, k)
                if "mech_rim" in sprites:
                    canvas.image(sprites["mech_rim"].key, *box, rgb(theme["accent"]), k)
            if state.progress < 1:
                canvas.rect(x - 18, cut - 1, MECH_WIDTH + 36, 2, highlight, k)
                canvas.rect(x - 18, cut - 9, MECH_WIDTH + 36, 8, highlight, .14 * k)
    with canvas.scaled(*LOGO_ANCHOR, ui_scale):
        _logo(canvas, sprites["logo"], ease_out(k), slide)
    with canvas.scaled(*TIP_ANCHOR, ui_scale):
        _tip(canvas, theme, sprites, state, k, slide)
    with canvas.scaled(*STATUS_ANCHOR, ui_scale):
        _status(canvas, theme, sprites, state, k, slide)
    canvas.rect(left, BAR_TOP, width, BAR_HEIGHT, surface, 1)
    canvas.rect(left, BAR_TOP, width * state.progress, BAR_HEIGHT, highlight, 1)


def _logo(canvas, logo, reveal, slide):
    """위쪽에 붙는 로고. 왼쪽부터 드러난다."""
    if reveal > 0:
        canvas.image(logo.key, LOGO_CENTER_X - slide - logo.width / 2, LOGO_TOP,
                     logo.width * reveal, logo.height, (1, 1, 1), 1, (0, 0, reveal, 1))


def _tip(canvas, theme, sprites, state, k, slide):
    """진행률 위에 놓는 구분선과 현재 팁."""
    highlight, line = rgb(theme["highlight"]), rgb(theme["line"])
    text, muted = rgb(theme["text"]), rgb(theme["muted"])
    x = TEXT_LEFT - slide
    canvas.rect(x, TIP_TOP, 500, 1, line, 1)
    if state.tip is not None:
        t = ease_out(span(state.tip_age, 0, TIP_IN_SECONDS))
        rise = (1 - t) * 14
        _sprite(canvas, state.tip.tag, x, TIP_TOP + 28, highlight, t * k)
        _sprite(canvas, state.tip.title, x, TIP_TOP + 64 + rise, text, t * k)
        for index, sprite in enumerate(state.tip.lines):
            _sprite(canvas, sprite, x, TIP_TOP + 104 + index * TIP_LINE_HEIGHT + rise, muted, t * k)


def _status(canvas, theme, sprites, state, k, slide):
    """진행률 숫자와 단계 이름."""
    text, muted = rgb(theme["text"]), rgb(theme["muted"])
    cursor = TEXT_LEFT - slide
    for digit in f"{int(state.progress * 100):03d}":
        sprite = sprites["digit" + digit]
        _sprite(canvas, sprite, cursor, 462, text, k)
        cursor += sprite.advance
    _sprite(canvas, state.label, 200 - slide, 450, text, k)
    _sprite(canvas, sprites[f"link{1 + int(state.seconds * 3) % 3}"], 200 - slide, 474, muted, k)


def enter_screen(canvas, theme, sprites, state, seconds, previous, ui_scale=1.0):
    """이전 화면을 어둡게 하고 중앙선을 뻗은 뒤 위아래로 연다."""
    left, top, width, height = canvas.area
    if previous is None:
        canvas.rect(left, top, width, height, (0, 0, 0), 1)
    else:
        canvas.image(previous, left, top, width, height, (1, 1, 1), 1)
    canvas.rect(left, top, width, height, (0, 0, 0), span(seconds, 0, .25) * .9)
    edge = rgb(theme["edge"])
    opened = ease_in_out_quint(span(seconds, .35, .4))
    if opened <= 0:
        line = ease_out(span(seconds, .05, .3))
        canvas.rect(left + width / 2 * (1 - line), HEIGHT / 2 - 1, width * line, 2, edge, 1)
        return
    slit = height * opened
    upper = HEIGHT / 2 - slit / 2
    with canvas.clip(left, upper, width, slit):
        boot_screen(canvas, theme, sprites, state, span(seconds, .45, .55), ui_scale)
    if opened < 1:
        canvas.rect(left, upper - 1, width, 2, edge, 1)
        canvas.rect(left, upper + slit - 1, width, 2, edge, 1)


def quad_vertices(x, y, w, h, u0, v0, u1, v1, color, alpha):
    """사각형 N개를 삼각형 정점 (N*6, 8)로 만든다. 열은 x, y, u, v, r, g, b, a다."""
    count = len(x)
    corners = np.array(((0, 0), (1, 0), (1, 1), (0, 0), (1, 1), (0, 1)), np.float32)
    data = np.empty((count, 6, 8), np.float32)
    column = lambda value: np.broadcast_to(np.asarray(value, np.float32), (count,))[:, None]
    data[:, :, 0] = column(x) + column(w) * corners[:, 0]
    data[:, :, 1] = column(y) + column(h) * corners[:, 1]
    data[:, :, 2] = column(u0) + (column(u1) - column(u0)) * corners[:, 0]
    data[:, :, 3] = column(v0) + (column(v1) - column(v0)) * corners[:, 1]
    data[:, :, 4:7] = np.broadcast_to(np.asarray(color, np.float32), (count, 3))[:, None, :]
    data[:, :, 7] = column(alpha)
    return data.reshape(-1, 8)


class GridExit:
    """화면을 정사각 셀로 나누고 중심부터 빛내며 수축해 뒤 화면을 드러낸다."""

    def __init__(self, area, glow):
        self.area = area
        left, top, width, height = area
        self.columns, self.rows = ceil(width / CELL - 1e-6), ceil(height / CELL - 1e-6)
        count = self.columns * self.rows
        column = np.tile(np.arange(self.columns), self.rows)
        row = np.repeat(np.arange(self.rows), self.columns)
        self.x = left + column * CELL
        self.y = top + row * CELL
        self.u = column * CELL / width
        self.v = row * CELL / height
        noise = np.random.default_rng(21).random(count + 20)
        # 거리 지연은 60px 셀 기준이다. 셀 크기를 바꿔도 퍼지는 속도와 전체 길이가 유지된다.
        reach = np.abs(column - (self.columns - 1) / 2) * .045 + np.abs(row - (self.rows - 1) / 2) * .072
        travel = reach * CELL / 60
        self.delay = travel + noise[:count] * .11
        tone = noise[20:count + 20]
        bands = glow["bands"]
        fill = np.array([rgb(pair[0]) for pair in bands], np.float32)
        edge = np.array([rgb(pair[1]) for pair in bands], np.float32)
        # 바깥으로 갈수록 다음 색 띠. 경계는 셀 잡음으로 섞는다.
        spread = np.clip(travel / max(travel.max(), 1e-6) + (tone - .5) * .15, 0, 1)
        index = np.minimum(len(bands) - 1, (spread * len(bands)).astype(int))
        self.fill = np.where((tone > .93)[:, None], np.array(rgb(glow["pale"]), np.float32), fill[index])
        self.edge = edge[index]
        self.strength = np.where(tone > .82, .55, .1)

    def vertices(self, seconds):
        """(앞 화면 셀, 가산 발광) 정점. 퇴장 시작 뒤 `seconds`초의 상태다."""
        k = np.clip((seconds - self.delay) / .42, 0, 1)
        k = np.where(k < .5, 4 * k ** 3, 1 - (-2 * k + 2) ** 3 / 2)
        size = CELL * (1 - k)
        left, top = self.x + CELL * k / 2, self.y + CELL * k / 2
        _, _, width, height = self.area
        shown = k < 1
        overlap = np.where(k == 0, .5, 0)
        cells = quad_vertices(left[shown], top[shown], (size + overlap)[shown], (size + overlap)[shown],
                              self.u[shown], self.v[shown], self.u[shown] + CELL / width,
                              self.v[shown] + CELL / height, (1, 1, 1), 1)
        flash = (np.clip((seconds - self.delay + .11) / .11, 0, 1)
                 * (1 - np.clip((seconds - self.delay - .06) / .34, 0, 1)))
        lit = (flash > 0) & (size >= 1)
        if not lit.any():
            return cells, np.empty((0, 8), np.float32)
        x, y, s, f = left[lit], top[lit], size[lit], flash[lit]

        def solid(qx, qy, qw, qh, color, alpha):
            return quad_vertices(qx, qy, qw, qh, 0, 0, 1, 1, color, alpha)

        parts = [solid(x, y, s, s, self.fill[lit], f * self.strength[lit])]
        for dx, dy, w, h in ((0, 0, 1, 0), (0, 1, 1, 0), (0, 0, 0, 1), (1, 0, 0, 1)):
            parts.append(solid(x + dx * (s - .6), y + dy * (s - .6), s if w else .6, s if h else .6,
                               self.edge[lit], f * .6))
        for dx, dy in ((0, 0), (1, 0), (0, 1), (1, 1)):
            parts.append(solid(x + dx * s - .75, y + dy * s - .4, 1.5, .8, (1, 1, 1), f * .5))
        return cells, np.concatenate(parts)


def exit_screen(canvas, grid, seconds, front, behind):
    """front(로딩화면)를 격자로 걷어 behind(첫 교전 화면)를 드러낸다."""
    left, top, width, height = canvas.area
    local = seconds - EXIT_DELAY_SECONDS
    zoom = 1.04 - .04 * ease_out(span(local, 0, 1.2))
    canvas.image(behind, left - width * (zoom - 1) / 2, top - height * (zoom - 1) / 2,
                 width * zoom, height * zoom, (1, 1, 1), 1)
    cells, glow = grid.vertices(local)
    canvas.quads(front, cells)
    canvas.quads(None, glow, additive=True)
