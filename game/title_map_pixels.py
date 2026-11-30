"""타이틀 전술 지도의 겹을 만든다. 렌더러에 의존하지 않는다.

길이는 지도 좌표(1920×1080 화면 기준 px)다. 승인한 외형을 유지하려면 난수 호출 순서가 배치의 일부이므로,
순서를 바꾸면 지도 전체가 달라진다. 반투명 선은 덮는 면적만큼 쌓여 겹칠수록 밝아진다.
색은 그리는 쪽이 테마에 맞춰 입힌다.
"""

from dataclasses import dataclass
from math import floor

from numba import njit
import numpy as np
from PIL import Image, ImageDraw, ImageFilter


MAP_WIDTH, MAP_HEIGHT = 3200, 2400
# 회전과 시점 이동에도 보이지 않는 가장자리를 잘라 텍스처를 줄인다.
CROP_LEFT, CROP_TOP, CROP_WIDTH, CROP_HEIGHT = 100, 50, 3000, 2300
# 지도 좌표 1px당 텍스처 화소.
TEXTURE_SCALE = .8
SEED = 41
# 구조물 무리·낱개 조각·연결선의 양.
DENSITY = 1.7
ROOF_RATIO, WIRE_RATIO, FILL_RATIO = .11, .95, .42
# 빛이 모이는 지역의 (x, y, 반경).
SPOTS = tuple((MAP_WIDTH / 2 + x, MAP_HEIGHT / 2 + y, radius) for x, y, radius in (
    (120, -60, 330), (330, 130, 230), (-300, 260, 230), (560, -330, 250), (-80, -430, 170), (760, 250, 210),
    (-620, -120, 160), (40, 430, 180)))
# 네온 겹을 번지게 하는 반경(지도 px)과 축소 비율.
SOFT_BLUR_PIXELS, SOFT_DIVISOR, BLOOM_PIXELS = 5, 3, 6
# 상자는 이 배수로 크게 그려 줄인다. 상자 면의 바탕 밝기(0~255).
ROOF_SUPERSAMPLE, ROOF_BASE_LEVEL = 2, 13


@dataclass(frozen=True)
class MapLayers:
    wires: Image.Image
    glow: Image.Image
    soft: Image.Image
    bloom: Image.Image
    blocks: Image.Image


def _random_source(seed):
    """32비트 정수 연산만 쓰는 작은 난수 생성기(mulberry32). 값은 0 이상 1 미만이다."""
    state = [seed]

    def next_value():
        state[0] = (state[0] + 0x6D2B79F5) & 0xFFFFFFFF
        value = state[0]
        mixed = ((value ^ (value >> 15)) * (1 | value)) & 0xFFFFFFFF
        mixed = ((mixed + (((mixed ^ (mixed >> 7)) * (61 | mixed)) & 0xFFFFFFFF)) & 0xFFFFFFFF) ^ mixed
        return ((mixed ^ (mixed >> 14)) & 0xFFFFFFFF) / 4294967296

    return next_value


def _detail_source():
    """구조물의 세부를 그릴 난수열. 구획을 나누며 먼저 소비한 뒤의 상태를 쓴다."""
    r = _random_source(SEED)

    def split(width, height, depth):
        big = max(width, height)
        if depth >= 13 or (big < 92 and r() < .62) or big < 40:
            return
        gap = 24 if depth < 2 else 11 if depth < 4 else 5 if depth < 7 else 3
        if width > height:
            cut = width * (.3 + r() * .4)
            split(cut - gap / 2, height, depth + 1)
            split(width - cut - gap / 2, height, depth + 1)
        else:
            cut = height * (.3 + r() * .4)
            split(width, cut - gap / 2, depth + 1)
            split(width, height - cut - gap / 2, depth + 1)

    split(MAP_WIDTH, MAP_HEIGHT, 0)
    return r


def _layout():
    """(구조물 (x, y, 폭, 높이) 목록, 연결선 (x, y, 가로, 세로, 밝음) 목록)."""
    r = _random_source(SEED + 7)
    lots, links = [], []

    def gauss():
        return (r() + r() + r() - 1.5) / 1.5

    def cluster(cx, cy, spread, count):
        for _ in range(count):
            big = r() < .07
            size = 60 + r() * 80 if big else 9 + r() ** 1.8 * 46
            width = size * (.55 + r() * .9)
            height = size * (.45 + r() * .8)
            x = cx + gauss() * spread - width / 2
            y = cy + gauss() * spread * .75 - height / 2
            lots.append((x, y, width, height))

    def times(limit):
        return range(int(np.ceil(limit)))

    for _ in times(430 * DENSITY):
        cx, cy = r() * MAP_WIDTH, r() * MAP_HEIGHT
        spread = 26 + r() ** 2 * 150
        cluster(cx, cy, spread, 2 + floor(r() ** 1.6 * 13))
    for sx, sy, radius in SPOTS:
        for _ in times(13 * DENSITY):
            cx = sx + gauss() * radius * 1.1
            cy = sy + gauss() * radius * .9
            spread = 22 + r() * 70
            cluster(cx, cy, spread, 4 + floor(r() * 10))
    # 낱개의 작은 조각이 무리 사이의 빈 곳을 옅게 채운다.
    for _ in times(900 * DENSITY * 1.4):
        x, y = r() * MAP_WIDTH, r() * MAP_HEIGHT
        width = 5 + r() * 15
        lots.append((x, y, width, 4 + r() * 11))
    for _ in times(95 * DENSITY):
        lot = lots[floor(r() * len(lots))]
        sx, sy, radius = SPOTS[floor(r() * len(SPOTS))]
        x = sx + gauss() * radius * 1.3 if r() < .55 else lot[0]
        y = sy + gauss() * radius if r() < .55 else lot[1]
        dx, dy = gauss() * 520, gauss() * 380
        gauss()
        links.append((x, y, dx, dy, r() < .55))
    return lots, links


@njit(cache=True)
def _fill_pixels(layer, left, top, right, bottom, alpha):
    """덮는 면적만큼의 알파를 위에 쌓는다. 좌표는 텍스처 화소다."""
    height, width = layer.shape
    for y in range(max(0, int(np.floor(top))), min(height, int(np.ceil(bottom)))):
        cover = min(bottom, y + 1.0) - max(top, float(y))
        for x in range(max(0, int(np.floor(left))), min(width, int(np.ceil(right)))):
            value = alpha * cover * (min(right, x + 1.0) - max(left, float(x)))
            layer[y, x] = value + layer[y, x] * (1 - value)


@njit(cache=True)
def _ring_pixels(layer, cx, cy, radius, width, alpha):
    height, columns = layer.shape
    reach = radius + width + 1
    for y in range(max(0, int(cy - reach)), min(height, int(cy + reach) + 1)):
        for x in range(max(0, int(cx - reach)), min(columns, int(cx + reach) + 1)):
            distance = abs(np.hypot(x + .5 - cx, y + .5 - cy) - radius)
            value = alpha * min(1.0, max(0.0, width / 2 + .5 - distance))
            layer[y, x] = value + layer[y, x] * (1 - value)


class _CoverageLayer:
    """흰색 한 가지의 알파 겹."""

    def __init__(self):
        self.data = np.zeros((round(CROP_HEIGHT * TEXTURE_SCALE), round(CROP_WIDTH * TEXTURE_SCALE)), np.float32)

    def fill(self, x, y, width, height, alpha):
        left, top = (x - CROP_LEFT) * TEXTURE_SCALE, (y - CROP_TOP) * TEXTURE_SCALE
        _fill_pixels(self.data, left, top, left + width * TEXTURE_SCALE, top + height * TEXTURE_SCALE,
                     float(min(1.0, max(0.0, alpha))))

    def stroke_rect(self, x, y, width, height, alpha, line=1.0):
        half = line / 2
        self.fill(x - half, y - half, width + line, line, alpha)
        self.fill(x - half, y + height - half, width + line, line, alpha)
        self.fill(x - half, y + half, line, max(0.0, height - line), alpha)
        self.fill(x + width - half, y + half, line, max(0.0, height - line), alpha)

    def line(self, x1, y1, x2, y2, alpha):
        """수평 또는 수직의 1px 선."""
        if abs(y2 - y1) < abs(x2 - x1):
            self.fill(min(x1, x2), y1 - .5, abs(x2 - x1), 1, alpha)
        else:
            self.fill(x1 - .5, min(y1, y2), 1, abs(y2 - y1), alpha)

    def ring(self, x, y, radius, alpha):
        _ring_pixels(self.data, (x - CROP_LEFT) * TEXTURE_SCALE, (y - CROP_TOP) * TEXTURE_SCALE,
                     radius * TEXTURE_SCALE, TEXTURE_SCALE, float(alpha))


class _RoofLayer:
    """불투명한 어두운 바탕에 옅은 흰색을 얹은 낮은 상자."""

    def __init__(self):
        size = tuple(round(value * TEXTURE_SCALE) * ROOF_SUPERSAMPLE for value in (CROP_WIDTH, CROP_HEIGHT))
        self.image = Image.new("RGBA", size)
        self.draw = ImageDraw.Draw(self.image)

    @staticmethod
    def at(x, y):
        scale = TEXTURE_SCALE * ROOF_SUPERSAMPLE
        return (x - CROP_LEFT) * scale, (y - CROP_TOP) * scale

    @staticmethod
    def level(alpha):
        value = round(ROOF_BASE_LEVEL * (1 - alpha) + 255 * alpha)
        return value, value, value, 255

    def face(self, points, alpha):
        self.draw.polygon([self.at(*point) for point in points], fill=self.level(alpha))

    def rect(self, x, y, width, height, alpha):
        self.face(((x, y), (x + width, y), (x + width, y + height), (x, y + height)), alpha)

    def volume(self, r, x, y, width, height, near):
        """구조물 안에 아래·오른쪽 옆면과 들어 올린 지붕을 그린다. near는 빛 지역의 가까움(0~1)이다."""
        box_width, box_height = min(width * .86, 150), min(height * .86, 120)
        left = x + r() * (width - box_width)
        top = y + r() * (height - box_height)
        lift = 9 + r() * 24 + near * 18
        shade = .1 + r() ** 2 * .5 + near * .22
        shift = lift * .55
        right, bottom = left + box_width, top + box_height
        self.face(((left, bottom), (right, bottom), (right - shift, bottom - lift), (left - shift, bottom - lift)),
                  shade * .2)
        self.face(((right, top), (right, bottom), (right - shift, bottom - lift), (right - shift, top - lift)),
                  shade * .1)
        roof_left, roof_top = left - shift, top - lift
        self.rect(roof_left, roof_top, box_width, box_height, shade * .55)
        if r() < .5:
            panel_width = box_width * (.2 + r() * .4)
            panel_height = box_height * (.18 + r() * .35)
            self.rect(roof_left + box_width * .18, roof_top + box_height * .2, panel_width, panel_height,
                      1 - (1 - shade * .55) ** 2)
        self.draw.rectangle((*self.at(roof_left, roof_top), *self.at(roof_left + box_width, roof_top + box_height)),
                            outline=self.level(1 - (1 - shade * .55) ** 2),
                            width=max(1, round(TEXTURE_SCALE * ROOF_SUPERSAMPLE)))

    def finish(self):
        size = self.image.width // ROOF_SUPERSAMPLE, self.image.height // ROOF_SUPERSAMPLE
        return self.image.resize(size, Image.Resampling.BOX)


def _nearness(x, y):
    return max(float(np.exp(-((x - sx) ** 2 + (y - sy) ** 2) / (radius * radius * 1.6)))
               for sx, sy, radius in SPOTS)


def _paint_neon(r, glow, x, y, width, height, near):
    """밝은 윤곽, 안쪽의 작은 틀·눈금·채움·점."""
    r()
    alpha = .6 + r() * .4
    line = 2 if r() < .12 else 1
    glow.stroke_rect(x, y, width, height, alpha, line)
    if r() < .55:
        inner_width = 4 + r() * min(26, width * .4)
        inner_height = 4 + r() * min(20, height * .4)
        across, down = r(), r()
        glow.stroke_rect(x + across * (width - inner_width), y + down * (height - inner_height),
                         inner_width, inner_height, alpha, line)
    if r() < near * .6:
        count = 3 + floor(r() * 5)
        for index in range(1, count):
            column = x + width * index / count
            glow.line(column, y + 1, column, y + height * (.3 + r() * .6), alpha)
    if r() < .022:
        fill_alpha = .22 + r() * .4
        left, top = x + r() * width * .5, y + r() * height * .5
        panel_width = width * (.15 + r() * .3)
        glow.fill(left, top, panel_width, height * (.15 + r() * .3), fill_alpha)
    for _ in range(5):
        if r() < .3 + near * .4:
            left, top = x + r() * width, y + r() * height
            dot_width = 2 + r() * 2
            glow.fill(left, top, dot_width, 2 + r() * 2, .9)


def build_map():
    r = _detail_source()
    lots, links = _layout()
    ground, wires, glow, roofs = _CoverageLayer(), _CoverageLayer(), _CoverageLayer(), _RoofLayer()
    for x, y, dx, dy, bright in links:
        layer, alpha = (glow, .55) if bright else (wires, .16)
        layer.line(x, y, x + dx, y, alpha)
        layer.line(x + dx, y, x + dx, y + dy * .45, alpha)
        if bright:
            glow.fill(x - 2, y - 2, 4, 4, .85)
    for left, top, lot_width, lot_height in lots:
        near = _nearness(left + lot_width / 2, top + lot_height / 2)
        inset = 1 + r() * 4
        x, y, width, height = left + inset, top + inset, lot_width - inset * 2, lot_height - inset * 2
        if width < 6 or height < 6:
            continue
        ground.fill(x, y, width, height, (.012 + r() * .05) * FILL_RATIO)
        if r() < .7:
            alpha = (.1 + r() * .18) * WIRE_RATIO
            wires.stroke_rect(x + .5, y + .5, width, height, alpha)
            if r() < .4:
                count = 2 + floor(r() * 5)
                for index in range(1, count):
                    if width > height:
                        column = x + width * index / count
                        wires.line(column, y, column, y + height * (.4 + r() * .6), alpha)
                    else:
                        row = y + height * index / count
                        wires.line(x, row, x + width * (.4 + r() * .6), row, alpha)
            if r() < .18:
                wires.ring(x + width / 2, y + height / 2, min(width, height) * (.18 + r() * .2), alpha)
        if r() < .05:
            length = 60 + r() * 260
            flat = r() < .5
            glow.line(x, y, x + (length if flat else 0), y + (0 if flat else length), .5 + r() * .4)
        if r() < .2 + near * .8:
            _paint_neon(r, glow, x, y, width, height, near)
        if r() < ROOF_RATIO * (.35 + near) and width > 12 and height > 12:
            roofs.volume(r, x, y, width, height, near)

    def white(values):
        alpha = Image.fromarray(np.round(np.clip(values, 0, 1) * 255).astype(np.uint8))
        image = Image.new("RGBA", alpha.size, "white")
        image.putalpha(alpha)
        return image, alpha

    # 바닥 채움은 선 겹의 아래에 합쳐 텍스처 한 장을 줄인다.
    wire_values = wires.data * .9
    wire_image = white(wire_values + ground.data * (1 - wire_values))[0]
    glow_image, glow_alpha = white(glow.data)
    blurred = glow_alpha.filter(ImageFilter.GaussianBlur(SOFT_BLUR_PIXELS * TEXTURE_SCALE))
    soft = white(np.asarray(blurred, np.float32) / 255)[0]
    soft = soft.resize((soft.width // SOFT_DIVISOR, soft.height // SOFT_DIVISOR), Image.Resampling.BOX)
    bloom_divisor = BLOOM_PIXELS * TEXTURE_SCALE
    bloom = glow_image.resize((round(glow_image.width / bloom_divisor), round(glow_image.height / bloom_divisor)),
                              Image.Resampling.BOX)
    return MapLayers(wire_image, glow_image, soft, bloom, roofs.finish())
