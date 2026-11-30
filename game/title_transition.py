"""중앙선 다층 개방과 로고의 스캔 동기화를 표시한다."""

from ctypes import byref, c_int
from math import sin
from random import Random

import numpy as np

from ferrial_drive.ui.components import Rect

from .title_intro import (LOGO_SCAN_SECONDS, LOGO_SCAN_START_SECONDS, LOGO_SETTLE_SECONDS, OPEN_SECONDS,
                          TitleIntro, open_amount)


# SDL_Vertex와 같은 20바이트 배치다.
VERTEX = np.dtype([("position", "<f4", 2), ("color", "u1", 4), ("uv", "<f4", 2)])
# 길이·두께는 높이 1080 기준 px다. (지연 초, 두께, 색, 불투명도)
LAYERS = ((.07, 54, "#103A66", .95), (.13, 20, "#0A8CE8", .90), (.19, 6, "#10BEF5", 1.0))
# (두께, 불투명도 배율, 색)
LINE_GLOW = ((26, .09, (22, 149, 238)), (10, .24, (42, 180, 255)), (2.4, 1.0, (223, 246, 255)))
EDGE_BITS = 230

# 로고 원본에서 글자가 있는 세로 범위(px)와 조각 높이.
LOGO_INK_ROWS = (326, 530)
LOGO_STRIP_ROWS = 12
# 어긋남은 이 간격(초)마다 새 값으로 바뀐다.
GLITCH_STEP_SECONDS = 1 / 24


def _clamp(value):
    return min(1.0, max(0.0, value))


def _random_rows(seed, count):
    rng = Random(seed)
    return tuple((rng.random() * 2 - 1, rng.random(), rng.random()) for _ in range(count))


_EDGE = _random_rows(9, EDGE_BITS)
_EDGE_EXTRA = _random_rows(10, EDGE_BITS)
_ROWS = _random_rows(41, 97)
_DASHES = _random_rows(42, 70)
_DASH_EXTRA = _random_rows(43, 70)


class _Triangles:
    """가산 합성할 삼각형을 모아 한 번에 제출한다."""

    def __init__(self):
        self.positions, self.colors = [], []

    def quad(self, points, color, alphas):
        """네 꼭짓점의 사각형. 불투명도는 꼭짓점마다 0~1이다."""
        for index in (0, 1, 2, 0, 2, 3):
            self.positions.append(points[index])
            self.colors.append((*color, round(255 * _clamp(alphas[index]))))

    def band(self, left, right, top, bottom, color, top_alpha, bottom_alpha):
        self.quad(((left, top), (right, top), (right, bottom), (left, bottom)), color,
                  (top_alpha, top_alpha, bottom_alpha, bottom_alpha))

    def streak(self, head, tail, width, color, opacity):
        dx, dy = head[0] - tail[0], head[1] - tail[1]
        length = max(1e-3, (dx * dx + dy * dy) ** .5)
        sx, sy = -dy / length * width / 2, dx / length * width / 2
        self.quad((tail, (head[0] + sx, head[1] + sy), head, (head[0] - sx, head[1] - sy)), color,
                  (0, opacity, opacity, opacity))

    def glow_line(self, left, right, y, opacity, scale, fade=0.0):
        """fade는 양끝이 투명해지는 길이(px)다."""
        for thickness, ratio, color in LINE_GLOW:
            half, alpha = thickness * scale / 2, opacity * ratio
            if fade <= 0:
                self.band(left, right, y - half, y + half, color, alpha, alpha)
                continue
            for start, end, first, last in ((left, left + fade, 0, alpha), (left + fade, right - fade, alpha, alpha),
                                            (right - fade, right, alpha, 0)):
                self.quad(((start, y - half), (end, y - half), (end, y + half), (start, y + half)), color,
                          (first, last, last, first))

    def submit(self, renderer):
        count = len(self.positions)
        if not count:
            return
        vertices = np.zeros(count, VERTEX)
        vertices["position"] = self.positions
        vertices["color"] = self.colors
        renderer.flush_batch()
        p = renderer.pico
        previous = c_int()
        # 직접 OpenGL의 대체 함수는 값이 0인 c_int를 그대로 받으면 빈 포인터로 본다.
        p.SDL_GetRenderDrawBlendMode(p.renderer, byref(previous))
        p.SDL_SetRenderDrawBlendMode(p.renderer, p.SDL_BLENDMODE_ADD)
        try:
            buffer = (p.SDL_Vertex * count).from_buffer(vertices)
            faces = (c_int * count).from_buffer(np.arange(count, dtype=np.intc))
            if p.SDL_RenderGeometry(p.renderer, None, buffer, count, faces, count):
                raise RuntimeError("타이틀 전환 도형 제출 실패")
        finally:
            p.SDL_SetRenderDrawBlendMode(p.renderer, previous.value)


def draw_opening(renderer, width, height, seconds):
    """아직 열리지 않은 위아래를 덮고, 파란 층·경계선·흩어지는 조각을 얹는다."""
    if seconds >= OPEN_SECONDS + .30:
        return
    scale = height / 1080
    middle = height / 2
    half = middle * open_amount(seconds)
    if half < middle:
        renderer.rect(Rect(0, 0, width, middle - half), "#000000")
        renderer.rect(Rect(0, middle + half, width, middle - half), "#000000")
    for delay, thickness, color, opacity in LAYERS:
        lag = middle * open_amount(seconds - delay)
        lead = half - lag
        if lead < .5:
            continue
        size = thickness * scale
        for side in (-1, 1):
            renderer.rect(Rect(0, middle + side * lag - size / 2, width, size), color,
                          opacity * _clamp(lead / (60 * scale)))
    shapes = _Triangles()
    fade = 1 - _clamp((seconds - .60) / .30)
    if fade > 0:
        for side in (-1, 1):
            shapes.glow_line(0, width, middle + side * half, fade, scale)
    for index, ((spread, born, life), (rise, side_roll, size_roll)) in enumerate(zip(_EDGE, _EDGE_EXTRA)):
        born_seconds = born * .75
        life_seconds = .18 + life * .50
        age = seconds - born_seconds
        if not 0 <= age <= life_seconds:
            continue
        side = -1 if side_roll < .5 else 1
        vx = spread * 350 * scale
        vy = (20 + (rise + 1) * 105) * scale
        x = (index * .6180339887 % 1) * width + vx * age
        y = middle + side * (middle * open_amount(born_seconds) - vy * age)
        color = (255, 255, 255) if age < .1 else (56, 188, 255)
        shapes.streak((x, y), (x - vx * .045, y + side * vy * .045), (1 + 2 * size_roll) * scale,
                      color, 1 - age / life_seconds)
    shapes.submit(renderer)


def draw_press_line(renderer, width, height, press):
    """열리기 직전, 가운데에서 양옆으로 뻗는 선. press는 0~1이다."""
    shapes = _Triangles()
    shapes.glow_line(width * (1 - press) / 2, width * (1 + press) / 2, height / 2, press, height / 1080)
    shapes.submit(renderer)


def logo_scanning(seconds):
    return seconds < LOGO_SCAN_START_SECONDS + LOGO_SCAN_SECONDS + LOGO_SETTLE_SECONDS


class LogoPlacement:
    """원본 선택 영역을 비율 유지로 배치하는 `image()`와 같은 좌표 변환."""

    def __init__(self, target, source):
        self.source = source
        self.scale = min(target.width / source.width, target.height / source.height)
        self.left = target.x + (target.width - source.width * self.scale) / 2
        self.top = target.y + (target.height - source.height * self.scale) / 2

    def x(self, source_x):
        return self.left + (source_x - self.source.x) * self.scale

    def y(self, source_y):
        return self.top + (source_y - self.source.y) * self.scale

    def scan_y(self, sweep):
        """스캔선의 화면 높이. 글자 범위의 조금 위에서 조금 아래까지 지난다."""
        first, last = LOGO_INK_ROWS
        return self.y(first - 30) + (self.y(last + 30) - self.y(first - 30)) * sweep


def draw_scanned_logo(renderer, path, intro, placement, offset_x, opacity):
    """스캔선이 지나간 가로 조각만 표시하고, 방금 지난 조각은 좌우로 어긋나게 둔다.

    패널 배치를 모으는 임시 렌더러에서도 불리므로 이미지 표시만 사용한다.
    """
    sweep = intro.logo_sweep()
    if sweep <= 0:
        return
    line = placement.scan_y(sweep)
    source = placement.source
    first, last = LOGO_INK_ROWS
    travel = placement.scan_y(1) - placement.scan_y(0)
    tick = int(intro.seconds / GLITCH_STEP_SECONDS)
    # 스캔이 끝나면 남은 어긋남을 모두 거둔다.
    release = 1 - _clamp((intro.seconds - LOGO_SCAN_START_SECONDS - LOGO_SCAN_SECONDS) / LOGO_SETTLE_SECONDS)
    for number, row in enumerate(range(first, last, LOGO_STRIP_ROWS)):
        rows = min(LOGO_STRIP_ROWS, last - row)
        top, bottom = round(placement.y(row)), round(placement.y(row + rows))
        if top >= line:
            break
        # 선과의 거리가 멀어질수록(지나간 지 오래될수록) 제자리로 맞춰진다.
        amount = max(0.0, 1 - (line - top) / (travel * .75)) ** 2 * release
        spread, large, _ = _ROWS[(number * 7 + tick * 13) % len(_ROWS)]
        offset = amount * spread * (74 if large > .62 else 12) + amount * sin(number * 2.1 + intro.seconds * 40) * 5
        crop = Rect(source.x, row, source.width, rows)
        box = Rect(placement.x(source.x) + offset_x + offset, top, source.width * placement.scale, bottom - top)
        if amount > .06:
            for direction, tint in ((1, "#12D8FF"), (-1, "#1260C8")):
                renderer.image(path, box.translated(direction * (10 + 16 * abs(spread)) * amount),
                               opacity * .55 * min(1.0, amount * 1.6), tint=tint, source_rect=crop,
                               preserve_aspect=False)
        renderer.image(path, box, opacity, source_rect=crop, preserve_aspect=False)


def draw_logo_scan(renderer, intro, placement, offset_x=0.0):
    """로고 폭에 한정한 스캔선, 뒤따르는 옅은 띠, 짧은 데이터 조각."""
    seconds = intro.seconds
    if placement is None or not 0 < seconds - LOGO_SCAN_START_SECONDS < LOGO_SCAN_SECONDS + .30:
        return
    sweep = intro.logo_sweep()
    left = placement.x(placement.source.x) + offset_x - 20
    right = left + placement.source.width * placement.scale + 40
    line = placement.scan_y(sweep)
    shapes = _Triangles()
    fade = 1 - _clamp((seconds - LOGO_SCAN_START_SECONDS - LOGO_SCAN_SECONDS) / .16)
    if fade > 0 and sweep > 0:
        trail = max(placement.scan_y(0), line - 46)
        # 아래쪽 안쪽만 밝고 위와 양끝은 투명해져 상자 모양이 남지 않는다.
        glow, edge = .22 * fade, 120
        for start, end, first, last in ((left, left + edge, 0, glow), (left + edge, right - edge, glow, glow),
                                        (right - edge, right, glow, 0)):
            shapes.quad(((start, trail), (end, trail), (end, line), (start, line)), (60, 190, 255),
                        (0, 0, last, first))
        shapes.glow_line(left, right, line, fade * .85, .72, fade=90)
    for (x_roll, born, life), (speed, drop, tone) in zip(_DASHES, _DASH_EXTRA):
        born_seconds = born * LOGO_SCAN_SECONDS
        life_seconds = .10 + life * .24
        age = seconds - LOGO_SCAN_START_SECONDS - born_seconds
        if not 0 <= age <= life_seconds:
            continue
        progress = _clamp(born_seconds / LOGO_SCAN_SECONDS)
        eased = 4 * progress ** 3 if progress < .5 else 1 - (-2 * progress + 2) ** 3 / 2
        x = left + (x_roll + 1) / 2 * (right - left) + speed * 2 * 420 - 420
        y = placement.scan_y(eased) - drop * 20
        length = (6 + (tone ** 2) * 66) * (1 - age / life_seconds)
        thickness = 3 if tone < .2 else 2
        color = (255, 255, 255) if tone < .15 else (66, 196, 255) if tone < .65 else (20, 102, 192)
        alpha = .8 * (1 - age / life_seconds)
        shapes.band(x, x + length, y, y + thickness, color, alpha, alpha)
    shapes.submit(renderer)


class TitleEntrance(TitleIntro):
    """시간축에 로고 배치를 더해 타이틀 진입의 그리기를 맡는다."""

    def __init__(self):
        super().__init__()
        self.placement = None

    def logo_animating(self):
        return logo_scanning(self.seconds)

    def draw_logo(self, renderer, path, target, source, offset_x, opacity):
        self.placement = LogoPlacement(target, source)
        draw_scanned_logo(renderer, path, self, self.placement, offset_x, opacity)

    def draw_effects(self, renderer, width, height):
        """타이틀과 메뉴를 그린 위에 합성한다."""
        if not self.active:
            return
        draw_opening(renderer, width, height, self.seconds)
        draw_logo_scan(renderer, self, self.placement)
