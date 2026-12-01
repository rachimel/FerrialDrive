"""ADV 하단 메뉴 아이콘의 도형, 래스터화와 SDL 텍스처 수명."""

from ctypes import byref, create_string_buffer
from math import ceil, cos, radians, sin


ICON_GRID = 20
ICON_ONLY_PIXELS = 30
ICON_LABEL_PIXELS = 24
ICON_LABEL_GAP_PIXELS = 8
# 1920x1080 논리 화면을 4K까지 확대해도 원본 픽셀이 모자라지 않게 표시 크기의 두 배로 만든다.
ICON_TEXTURE_SCALE = 2
ICON_SAMPLES = 4


def _box(left, top, right, bottom):
    return ((left, top), (right, top), (right, bottom), (left, bottom))


def _chevron_down(top):
    return ((5, top), (10, top + 4), (15, top), (15, top + 2.8), (10, top + 6.8), (5, top + 2.8))


def _chevron_up(top):
    return tuple((x, 2 * top + 6.8 - y) for x, y in _chevron_down(top))


def _arc(center, inner, outer, start_degrees, end_degrees, steps=64):
    angles = [radians(start_degrees + (end_degrees - start_degrees) * index / steps) for index in range(steps + 1)]
    return (tuple((center + outer * cos(angle), center + outer * sin(angle)) for angle in angles)
            + tuple((center + inner * cos(angle), center + inner * sin(angle)) for angle in reversed(angles)))


_TRAY = (_box(2, 12, 4, 18), _box(16, 12, 18, 18), _box(4, 16, 16, 18))

# 메뉴 동작 이름 → ICON_GRID 좌표의 다각형. 겹치는 다각형은 합집합으로 칠한다.
ICON_SHAPES = {
    "save": _TRAY + (_box(9, 2, 11, 8), ((5, 7), (15, 7), (10, 13))),
    "load": _TRAY + (((5, 8), (15, 8), (10, 2)), _box(9, 8, 11, 13)),
    "quick_save": _TRAY + (_chevron_down(1), _chevron_down(6.5)),
    "quick_load": _TRAY + (_chevron_up(1), _chevron_up(6.5)),
    "auto": (_arc(10, 6.5, 8.5, 20, 320), ((13.2, 6.4), (19, 7.2), (17.6, 1.6)),
             ((8, 6.5), (13.5, 10), (8, 13.5))),
    "skip": (((1, 4), (8, 10), (1, 16)), ((8, 4), (15, 10), (8, 16)), _box(16, 4, 19, 16)),
    # 착지선 위로 뛰어넘는 화살표
    "jump": (_arc(10, 5, 7.5, 180, 360), _box(2.5, 10, 5, 13), ((11.6, 9.6), (19, 9.6), (15.3, 14)),
             _box(2, 16, 18, 18)),
    # 무기 카드처럼 왼쪽 위·오른쪽 아래 모서리를 깎은 대사 기록 판
    "backlog": (((6, 2), (18, 2), (18, 4), (6.8, 4), (4, 6.8), (4, 6), (2, 6)),
                _box(2, 6, 4, 18), _box(4, 16, 13.2, 18),
                ((13.2, 16), (16, 13.2), (18, 14), (14, 18), (13.2, 18)), _box(16, 4, 18, 14),
                _box(6.5, 7, 13.5, 9), _box(6.5, 11, 13.5, 13)),
    "settings": (_box(2, 3, 18, 5), _box(11, 1, 15, 7), _box(2, 9, 18, 11), _box(5, 7, 9, 13),
                 _box(2, 15, 18, 17), _box(10, 13, 14, 19)),
}


def icon_pixels(action, size):
    """흰색 RGBA 원본. 알파는 다각형 합집합이 픽셀을 덮는 비율이다."""
    fine = size * ICON_SAMPLES
    scale = ICON_GRID / fine
    pixels = bytearray(b"\xff\xff\xff\x00" * (size * size))
    for pixel_y in range(size):
        coverage = [0] * size
        for sample_y in range(pixel_y * ICON_SAMPLES, (pixel_y + 1) * ICON_SAMPLES):
            y = (sample_y + 0.5) * scale
            row = bytearray(fine)
            for polygon in ICON_SHAPES[action]:
                crossings = sorted(x1 + (y - y1) * (x2 - x1) / (y2 - y1)
                                   for (x1, y1), (x2, y2) in zip(polygon, polygon[1:] + polygon[:1])
                                   if min(y1, y2) <= y < max(y1, y2))
                for left, right in zip(crossings[::2], crossings[1::2]):
                    first = max(0, ceil(left / scale - 0.5))
                    end = min(fine, ceil(right / scale - 0.5))
                    if first < end:
                        row[first:end] = b"\x01" * (end - first)
            for pixel_x in range(size):
                coverage[pixel_x] += row.count(1, pixel_x * ICON_SAMPLES, (pixel_x + 1) * ICON_SAMPLES)
        pixels[pixel_y * size * 4 + 3:(pixel_y + 1) * size * 4:4] = bytes(
            round(255 * hits / ICON_SAMPLES ** 2) for hits in coverage)
    return bytes(pixels)


class AdvMenuIcons:
    """로딩 때 모든 아이콘 텍스처를 만들고 색은 그릴 때 입힌다. 렌더러보다 먼저 닫는다."""

    def __init__(self, renderer):
        self.renderer = renderer
        self.textures = {}
        try:
            for action in ICON_SHAPES:
                for size in (ICON_LABEL_PIXELS, ICON_ONLY_PIXELS):
                    self.textures[action, size] = self._create(action, size * ICON_TEXTURE_SCALE)
        except BaseException:
            self.close()
            raise

    def _create(self, action, size):
        pico = self.renderer.pico
        texture = pico.SDL_CreateTexture(
            pico.renderer, pico.SDL_PIXELFORMAT_RGBA32, pico.SDL_TEXTUREACCESS_STATIC, size, size
        )
        if not texture:
            raise RuntimeError("ADV 메뉴 아이콘 텍스처 생성 실패")
        if (pico.SDL_UpdateTexture(texture, None, create_string_buffer(icon_pixels(action, size)), size * 4) != 0
                or pico.SDL_SetTextureBlendMode(texture, pico.SDL_BLENDMODE_BLEND) != 0
                or pico.SDL_SetTextureScaleMode(texture, pico.SDL_ScaleModeLinear) != 0):
            pico.SDL_DestroyTexture(texture)
            raise RuntimeError("ADV 메뉴 아이콘 텍스처 설정 실패")
        return texture

    def draw(self, action, x, y, size, color):
        pico = self.renderer.pico
        texture = self.textures[action, size]
        self.renderer.flush_batch()
        pico.SDL_SetTextureColorMod(texture, *self.renderer.rgba(color)[:3])
        target = pico.SDL_Rect(round(x), round(y), size, size)
        pico.SDL_RenderCopy(pico.renderer, texture, None, byref(target))

    def close(self):
        for texture in self.textures.values():
            self.renderer.pico.SDL_DestroyTexture(texture)
        self.textures.clear()
