"""Pico2D가 연 SDL 렌더러에 그리는 어댑터. 라이브러리 원본은 수정하지 않는다."""

from collections import OrderedDict
from contextlib import contextmanager
from ctypes import byref, c_float, c_int, memmove, sizeof as ctypes_size
from functools import lru_cache
from itertools import groupby
from math import ceil, cos, exp, floor, sin, sqrt, tau
from pathlib import Path
import re

import numpy as np

from .components import Rect
from .weapon_icons import weapon_icon_pixels
from ferrial_drive.rendering.effect_shapes import SHAPES, shape_rows
from ferrial_drive.rendering.hud_batch import batch_barrier
from ferrial_drive.rendering.index_buffers import sequential_index_array


FULL_TEXT_UV = ((0, 0), (1, 0), (1, 1), (0, 1))
# SDL_Vertex와 같은 배치. 삼각형 일괄 제출 버퍼가 쓴다.
GEOMETRY_VERTEX_DTYPE = np.dtype({
    "names": ("x", "y", "red", "green", "blue", "alpha", "u", "v"),
    "formats": ("<f4", "<f4", "u1", "u1", "u1", "u1", "<f4", "<f4"),
    "offsets": (0, 4, 8, 9, 10, 11, 12, 16), "itemsize": 20,
})
GEOMETRY_TRIANGLES = 256        # 삼각형 일괄 제출 버퍼의 처음 용량. 넘으면 두 배로 늘린다.


@lru_cache(maxsize=64)
def _rgb(color):
    value = color.removeprefix("#")
    return tuple(int(value[index:index + 2], 16) for index in (0, 2, 4))


@lru_cache(maxsize=16)
def _unit_circle(segments):
    """둘레를 segments등분한 단위원의 (cos, sin) 점. 처음 점을 끝에 반복해 닫는다."""
    return tuple((cos(tau * index / segments), sin(tau * index / segments)) for index in range(segments + 1))


@lru_cache(maxsize=32)
def _ring_spans(radius, thickness, fraction_x, fraction_y):
    """정수 이동과 무관한 픽셀 범위를 저장하고 소수점 중심은 구분한다."""
    outer = radius + thickness / 2
    inner = max(0.0, radius - thickness / 2)
    rows = []
    for pixel_y in range(ceil(fraction_y - outer - 0.5), floor(fraction_y + outer - 0.5) + 1):
        dy = pixel_y + 0.5 - fraction_y
        outer_span = sqrt(max(0.0, outer * outer - dy * dy))
        left = ceil(fraction_x - outer_span - 0.5)
        right = floor(fraction_x + outer_span - 0.5)
        spans = ((left, right),)
        if abs(dy) < inner:
            inner_span = sqrt(inner * inner - dy * dy)
            left_end = floor(fraction_x - inner_span - 0.5)
            right_start = max(left_end + 1, ceil(fraction_x + inner_span - 0.5))
            spans = ((left, left_end), (right_start, right))
        rows.extend((start, pixel_y, end) for start, end in spans if start <= end)
    return tuple(rows)


class PicoRenderer:
    def __init__(self, font_paths: dict[str, Path], font_sizes: dict[str, int]):
        import pico2d.pico2d as pico

        self.pico = pico
        self.batch_queue = None
        self.text_atlas = None
        self.damage_text_atlas = None
        self.dynamic_text_atlas = None
        self.mask_tint_cache = True
        self.fonts = {}
        self.textures = OrderedDict()
        self.panel_textures = OrderedDict()
        self.effect_textures = {}
        self.images = OrderedDict()
        self.image_paths = OrderedDict()
        self.pinned_images = set()
        self.weapon_icons = {}
        self.measurements = OrderedDict()
        self.rich_layout = lru_cache(maxsize=128)(self._rich_layout)
        self.ascents = {}
        self.geometry_vertices = self.geometry_indices = None
        self.geometry_capacity = 0
        try:
            for role, size in font_sizes.items():
                self.fonts[role] = pico.load_font(str(font_paths[role]), size)
        except BaseException:
            self.close()
            raise
        pico.SDL_SetRenderDrawBlendMode(pico.renderer, pico.SDL_BLENDMODE_BLEND)

    @staticmethod
    def rgba(color: str, opacity: float = 1) -> tuple[int, int, int, int]:
        return (*_rgb(color), round(max(0.0, min(1.0, opacity)) * 255))

    def draw_transform(self):
        p = self.pico
        native = getattr(p, "fdrive_native_gl", None)
        if native is not None:
            scale = tuple(c_float(value).value for value in native.state.scale)
            return scale, native.viewport(), native.target_size(), native.state.clip
        sx, sy = c_float(), c_float()
        viewport, clipping = p.SDL_Rect(), p.SDL_Rect()
        width, height = c_int(), c_int()
        p.SDL_RenderGetScale(p.renderer, byref(sx), byref(sy))
        p.SDL_RenderGetViewport(p.renderer, byref(viewport))
        p.SDL_GetRendererOutputSize(p.renderer, byref(width), byref(height))
        p.SDL_RenderGetClipRect(p.renderer, byref(clipping))
        clip = tuple(getattr(clipping, key) for key in ("x", "y", "w", "h")) if p.SDL_RenderIsClipEnabled(p.renderer) else None
        return ((sx.value, sy.value), tuple(getattr(viewport, key) for key in ("x", "y", "w", "h")),
                (width.value, height.value), clip)

    def flush_batch(self):
        queue = getattr(self, 'batch_queue', None)
        if queue is not None and queue.kind is not None:
            queue.flush()

    @contextmanager
    def hud_batch(self, *, text_atlas=None):
        queue = getattr(self, 'batch_queue', None)
        if queue is None:
            yield
        else:
            previous, atlases = self.text_atlas, queue.solid_atlases
            if text_atlas is not None:
                self.text_atlas = text_atlas
            if getattr(self.pico, "fdrive_native_gl", None) is not None:
                queue.solid_atlases = tuple(
                    atlas for atlas in (self.text_atlas, self.dynamic_text_atlas, self.damage_text_atlas)
                    if atlas is not None and atlas.content_height < atlas.size)
            try:
                with queue.frame():
                    yield
            finally:
                self.text_atlas, queue.solid_atlases = previous, atlases

    @batch_barrier
    def clear(self, color: str):
        self.pico.SDL_SetRenderDrawColor(self.pico.renderer, *self.rgba(color))
        self.pico.SDL_RenderClear(self.pico.renderer)

    def rect(self, rect: Rect, color: str, opacity: float = 1, filled: bool = True):
        queue = getattr(self, 'batch_queue', None)
        if filled and queue is not None and queue.active:
            queue.rectangles(((round(rect.x), round(rect.y), round(rect.width), round(rect.height)),),
                             self.rgba(color, opacity))
            return
        self.flush_batch()
        pico = self.pico
        pico.SDL_SetRenderDrawColor(pico.renderer, *self.rgba(color, opacity))
        target = pico.SDL_Rect(round(rect.x), round(rect.y), round(rect.width), round(rect.height))
        draw = pico.SDL_RenderFillRect if filled else pico.SDL_RenderDrawRect
        draw(pico.renderer, byref(target))

    def colored_rects(self, rectangles, opacity=1):
        """입력 순서대로 같은 색의 연속 사각형을 준비하고 함께 기록한다."""
        queue = self.batch_queue
        if queue is None or not queue.active:
            for x, y, width, height, color in rectangles:
                self.rect(Rect(x, y, width, height), color, opacity)
            return
        for color, group in groupby(rectangles, key=lambda rect: rect[4]):
            queue.solid_rectangles(((round(x), round(y), round(width), round(height))
                                    for x, y, width, height, _ in group), self.rgba(color, opacity))

    @batch_barrier
    def line(self, x1: float, y1: float, x2: float, y2: float,
             color: str, opacity: float = 1):
        pico = self.pico
        pico.SDL_SetRenderDrawColor(pico.renderer, *self.rgba(color, opacity))
        pico.SDL_RenderDrawLine(pico.renderer, round(x1), round(y1), round(x2), round(y2))

    def _reserve_geometry(self, vertex_count):
        if vertex_count <= self.geometry_capacity:
            return
        pico = self.pico
        capacity = max(vertex_count, self.geometry_capacity * 2, GEOMETRY_TRIANGLES * 3)
        if ctypes_size(pico.SDL_Vertex) != GEOMETRY_VERTEX_DTYPE.itemsize:
            raise RuntimeError("삼각형 일괄 제출의 정점 배치가 SDL_Vertex와 다르다.")
        self.geometry_vertices = (pico.SDL_Vertex * capacity)()
        self.geometry_indices = sequential_index_array(capacity)
        self.geometry_capacity = capacity

    @batch_barrier
    def triangles(self, triangles):
        """(첫째, 둘째, 셋째 꼭짓점, 색, 불투명도) 삼각형을 SDL_RenderGeometry 한 번으로 제출한다.

        입력 순서가 겹침 순서다. 블렌드 모드는 렌더러의 현재 상태를 따른다."""
        rows = []
        for first, second, third, color, opacity in triangles:
            if opacity <= 0:
                continue
            rgba = self.rgba(color, opacity)
            rows.extend((x, y, *rgba, 0., 0.) for x, y in (first, second, third))
        self._submit_geometry(rows)

    @batch_barrier
    def vertex_triangles(self, vertices):
        """(x, y, 색, 불투명도) 꼭짓점 셋씩을 한 번에 제출한다. 불투명도는 삼각형 안에서 보간한다."""
        self._submit_geometry([(x, y, *self.rgba(color, opacity), 0., 0.) for x, y, color, opacity in vertices])

    def _submit_geometry(self, rows):
        if not rows:
            return
        count = len(rows)
        self._reserve_geometry(count)
        np.ndarray((count,), dtype=GEOMETRY_VERTEX_DTYPE, buffer=self.geometry_vertices)[:] = np.array(
            rows, dtype=GEOMETRY_VERTEX_DTYPE)
        pico = self.pico
        if pico.SDL_RenderGeometry(pico.renderer, None, self.geometry_vertices, count,
                                   self.geometry_indices, count):
            raise RuntimeError("삼각형 일괄 그리기 실패")

    @contextmanager
    def clip(self, rect):
        """패널 경계에서 그리기를 잘라내고 중첩·예외 시에도 이전 영역을 복원한다."""
        self.flush_batch()
        pico = self.pico
        native = getattr(pico, "fdrive_native_gl", None)
        left, top = ceil(rect.x), ceil(rect.y)
        right, bottom = floor(rect.x + rect.width), floor(rect.y + rect.height)
        if native is not None:
            previous = native.state.clip
        else:
            saved = pico.SDL_Rect()
            pico.SDL_RenderGetClipRect(pico.renderer, byref(saved))
            previous = (saved.x, saved.y, saved.w, saved.h) if pico.SDL_RenderIsClipEnabled(pico.renderer) else None
        if previous is not None:
            x, y, width, height = previous
            left, top = max(left, x), max(top, y)
            right, bottom = min(right, x + width), min(bottom, y + height)
        target = left, top, max(0, right - left), max(0, bottom - top)
        if native is not None:
            native.set_canvas_clip(target)
        elif pico.SDL_RenderSetClipRect(pico.renderer, byref(pico.SDL_Rect(*target))) != 0:
            raise RuntimeError("패널 클리핑 영역 설정 실패")
        try:
            yield
        finally:
            try:
                self.flush_batch()
            finally:
                if native is not None:
                    native.set_canvas_clip(previous)
                else:
                    pico.SDL_RenderSetClipRect(pico.renderer, byref(saved) if previous is not None else None)

    @batch_barrier
    def metallic_rect(self, rect: Rect, color: str, opacity: float = 1, *,
                      contrast: float = 0.28, highlight_center=(0.5, 1.15),
                      highlight_radius=(1.25, 1.3), corner_cut_ratio=(0.0, 0.0)):
        """넓은 방사형 광택을 저장해 패널마다 한 번의 복사로 그린다."""
        if opacity <= 0 or rect.width <= 0 or rect.height <= 0:
            return
        center_x, center_y = highlight_center
        radius_x, radius_y = highlight_radius
        cut_x, cut_y = corner_cut_ratio
        key = (color, contrast, center_x, center_y, radius_x, radius_y, cut_x, cut_y)
        pico = self.pico
        if key not in self.panel_textures:
            width, height = 128, 256
            surface = pico.SDL_CreateRGBSurfaceWithFormat(
                0, width, height, 32, pico.SDL_PIXELFORMAT_RGBA32)
            if not surface:
                raise RuntimeError("금속 패널 surface 생성 실패")
            try:
                if pico.SDL_LockSurface(surface) != 0:
                    raise RuntimeError("금속 패널 surface 잠금 실패")
                try:
                    base = _rgb(color)
                    horizontal = tuple(((x / (width - 1) - center_x) / radius_x) ** 2
                                       for x in range(width))
                    for y in range(height):
                        # 왼쪽 위와 오른쪽 아래 모서리를 같은 비율로 자른다.
                        left_edge = (cut_x * width * max(0.0, 1 - (y + 0.5) / (cut_y * height))
                                     if cut_y > 0 else 0.0)
                        right_edge = width - (cut_x * width * max(
                            0.0, 1 - (height - y - 0.5) / (cut_y * height)) if cut_y > 0 else 0.0)
                        vertical = ((y / (height - 1) - center_y) / radius_y) ** 2
                        row = bytearray()
                        for x, distance_x in enumerate(horizontal):
                            # 아래쪽 중심에서 부드럽게 어두워지는 넓은 광택을 만든다.
                            light = exp(-2 * (distance_x + vertical))
                            shade = 1 + contrast * (2 * light - 1)
                            row.extend(max(0, min(255, round(channel * shade))) for channel in base)
                            coverage = max(0.0, min(1.0, x + 1 - left_edge, right_edge - x))
                            row.append(round(255 * coverage))
                        memmove(surface.contents.pixels + y * surface.contents.pitch,
                                bytes(row), width * 4)
                finally:
                    pico.SDL_UnlockSurface(surface)
                texture = pico.SDL_CreateTextureFromSurface(pico.renderer, surface)
            finally:
                pico.SDL_FreeSurface(surface)
            if not texture:
                raise RuntimeError("금속 패널 텍스처 생성 실패")
            pico.SDL_SetTextureBlendMode(texture, pico.SDL_BLENDMODE_BLEND)
            self.panel_textures[key] = texture
            if len(self.panel_textures) > 8:
                _, old_texture = self.panel_textures.popitem(last=False)
                pico.SDL_DestroyTexture(old_texture)
        self.panel_textures.move_to_end(key)
        texture = self.panel_textures[key]
        pico.SDL_SetTextureAlphaMod(texture, self.rgba(color, opacity)[3])
        destination = pico.SDL_Rect(round(rect.x), round(rect.y), round(rect.width), round(rect.height))
        pico.SDL_RenderCopy(pico.renderer, texture, None, byref(destination))

    def _effect_texture(self, name):
        texture = self.effect_textures.get(name)
        if texture is not None:
            return texture
        pico = self.pico
        width, height, rows = shape_rows(name)
        surface = pico.SDL_CreateRGBSurfaceWithFormat(0, width, height, 32, pico.SDL_PIXELFORMAT_RGBA32)
        if not surface:
            raise RuntimeError("효과 도형 surface 생성 실패")
        try:
            if pico.SDL_LockSurface(surface) != 0:
                raise RuntimeError("효과 도형 surface 잠금 실패")
            try:
                for y, row in enumerate(rows):
                    memmove(surface.contents.pixels + y * surface.contents.pitch, row, width * 4)
            finally:
                pico.SDL_UnlockSurface(surface)
            texture = pico.SDL_CreateTextureFromSurface(pico.renderer, surface)
        finally:
            pico.SDL_FreeSurface(surface)
        if not texture:
            raise RuntimeError("효과 도형 텍스처 생성 실패")
        pico.SDL_SetTextureBlendMode(texture, pico.SDL_BLENDMODE_BLEND)
        self.effect_textures[name] = texture
        return texture

    def prepare_effect_shapes(self):
        """교전 중 첫 효과에서 텍스처를 만들지 않도록 로딩에서 모두 만든다."""
        for name in SHAPES:
            self._effect_texture(name)

    @batch_barrier
    def effect_shape(self, name, x, y, width, height, color, opacity=1, degrees=0):
        """중심 (x, y)의 도형 하나를 늘이고 돌려 한 번에 그린다."""
        if opacity <= 0 or width <= 0 or height <= 0:
            return
        pico = self.pico
        texture = self._effect_texture(name)
        red, green, blue, alpha = self.rgba(color, opacity)
        pico.SDL_SetTextureColorMod(texture, red, green, blue)
        pico.SDL_SetTextureAlphaMod(texture, alpha)
        wide, tall = max(1, round(width)), max(1, round(height))
        target = pico.SDL_Rect(round(x - wide / 2), round(y - tall / 2), wide, tall)
        pico.SDL_RenderCopyEx(pico.renderer, texture, None, byref(target), degrees, None, 0)

    def circle(self, x: float, y: float, radius: float, color: str, opacity: float = 1):
        segments = max(24, round(radius * 2))
        for index in range(segments):
            first, second = tau * index / segments, tau * (index + 1) / segments
            self.line(x + cos(first) * radius, y + sin(first) * radius,
                      x + cos(second) * radius, y + sin(second) * radius, color, opacity)

    @batch_barrier
    def polyline(self, points, color: str, opacity: float = 1):
        """연결된 선분 하나로 이어 그린다. 점은 (x, y) 열이며 끝점은 한 번만 찍힌다."""
        if opacity <= 0 or len(points) < 2:
            return
        pico = self.pico
        array = (pico.SDL_Point * len(points))(*(pico.SDL_Point(round(x), round(y)) for x, y in points))
        pico.SDL_SetRenderDrawColor(pico.renderer, *self.rgba(color, opacity))
        pico.SDL_RenderDrawLines(pico.renderer, array, len(points))

    def circle_outline(self, x: float, y: float, radius: float, color: str, opacity: float = 1):
        """circle과 같은 분할의 둘레를 연결선 한 번으로 그린다."""
        unit = _unit_circle(max(24, round(radius * 2)))
        self.polyline([(x + cos_ * radius, y + sin_ * radius) for cos_, sin_ in unit], color, opacity)

    def ring(self, x, y, radius, thickness, color, opacity=1):
        """동심원 띠를 한 번씩 채워 두꺼운 링의 알파 중첩을 막는다."""
        if opacity <= 0:
            return
        base_x, base_y = floor(x), floor(y)
        spans = _ring_spans(radius, thickness, x - base_x, y - base_y)
        queue = getattr(self, 'batch_queue', None)
        if queue is not None and queue.active and queue.unit_scale():
            queue.rectangles(((base_x + start, base_y + pixel_y, end - start + 1, 1)
                              for start, pixel_y, end in spans), self.rgba(color, opacity))
            return
        self.flush_batch()
        pico = self.pico
        pico.SDL_SetRenderDrawColor(pico.renderer, *self.rgba(color, opacity))
        for start, pixel_y, end in spans:
            pico.SDL_RenderDrawLine(pico.renderer, base_x + start, base_y + pixel_y,
                                    base_x + end, base_y + pixel_y)

    @batch_barrier
    def filled_triangle(self, first, second, third, color: str, opacity: float = 1):
        """픽셀 중심을 기준으로 내부를 한 번씩 채워 전환 중 알파 중첩을 막는다."""
        if opacity <= 0:
            return
        pico = self.pico
        vertices = (first, second, third)
        edges = tuple(zip(vertices, vertices[1:] + vertices[:1]))
        top = max(0, ceil(min(point[1] for point in vertices) - 0.5))
        bottom = min(pico.get_canvas_height() - 1, floor(max(point[1] for point in vertices) - 0.5))
        pico.SDL_SetRenderDrawColor(pico.renderer, *self.rgba(color, opacity))
        for pixel_y in range(top, bottom + 1):
            scan_y = pixel_y + 0.5
            intersections = []
            for (x1, y1), (x2, y2) in edges:
                if min(y1, y2) <= scan_y < max(y1, y2):
                    intersections.append(x1 + (scan_y - y1) * (x2 - x1) / (y2 - y1))
            if len(intersections) < 2:
                continue
            left = max(0, ceil(min(intersections) - 0.5))
            right = min(pico.get_canvas_width() - 1, floor(max(intersections) - 0.5))
            if left <= right:
                pico.SDL_RenderDrawLine(pico.renderer, left, pixel_y, right, pixel_y)

    @contextmanager
    def _font_style(self, role, bold=False):
        font = self.fonts[role].font
        original = self.pico.TTF_GetFontStyle(font)
        style = original | self.pico.TTF_STYLE_BOLD if bold else original & ~self.pico.TTF_STYLE_BOLD
        if style != original:
            self.pico.TTF_SetFontStyle(font, style)
        try:
            yield font
        finally:
            if style != original:
                self.pico.TTF_SetFontStyle(font, original)

    def _measure(self, text: str, role: str, *, bold=False) -> tuple[int, int]:
        key = (text, role, bold)
        if key in self.measurements:
            self.measurements.move_to_end(key)
            return self.measurements[key]
        width, height = c_int(), c_int()
        with self._font_style(role, bold) as font:
            if self.pico.TTF_SizeUTF8(font, text.encode("utf-8"), byref(width), byref(height)) != 0:
                raise RuntimeError("텍스트 크기를 계산할 수 없다.")
        size = (width.value, height.value)
        self.measurements[key] = size
        if len(self.measurements) > 512:
            self.measurements.popitem(last=False)
        return size

    def text_size(self, text: str, role: str, *, bold=False, letter_spacing_pixels=0) -> tuple[int, int]:
        if letter_spacing_pixels:
            from .text_style import validate_text_style

            validate_text_style(letter_spacing_pixels)
            width, height = self._measure(text, role, bold=bold)
            return ceil(width + max(0, len(text) - 1) * letter_spacing_pixels), height
        return self._measure(text, role, bold=bold)

    def text_ascent(self, role: str, *, bold=False) -> int:
        key = (role, bold)
        if key not in self.ascents:
            with self._font_style(role, bold) as font:
                self.ascents[key] = self.pico.TTF_FontAscent(font)
        return self.ascents[key]

    @staticmethod
    @lru_cache(maxsize=128)
    def _bold_runs(text):
        """**표기** 구간만 굵게 해석한다. 닫히지 않은 표기는 원문으로 둔다."""
        return tuple((part[2:-2], True) if len(part) > 4 and part.startswith("**") and part.endswith("**") else (part, False)
                     for part in re.split(r"(\*\*[^*]+\*\*)", text) if part)

    def rich_text_size(self, text, role):
        sizes = [self.text_size(part, role, bold=bold) for part, bold in self._bold_runs(text)]
        return sum(width for width, _ in sizes), max((height for _, height in sizes), default=0)

    def _rich_layout(self, text, role):
        ascent = self.text_ascent(role)
        return tuple((part, bold, self.text_size(part, role, bold=bold)[0],
                      ascent - self.text_ascent(role, bold=bold)) for part, bold in self._bold_runs(text))

    def rich_text(self, text, x, y, role, color, opacity=1, *, max_width=None,
                  bold_color=None, regular_opacity=1, dynamic_prefix=False):
        """한 줄의 일반/볼드 구간을 같은 기준선에 배치한다. 초과 구간은 말줄임한다."""
        if opacity <= 0 or not text:
            return
        cursor = x
        for index, (part, bold, width, dy) in enumerate(self.rich_layout(text, role)):
            remaining = None if max_width is None else max_width - (cursor - x)
            if remaining is not None and remaining <= 0:
                break
            run_color = bold_color if bold and bold_color is not None else color
            run_opacity = opacity * (1 if bold else regular_opacity)
            clipped = remaining is not None and width > remaining
            if run_opacity > 0:
                atlas = self._atlas_for_role(role, dynamic_prefix and index == 0)
                entry = None if clipped else self._atlas_text(part, role, run_color, bold, atlas=atlas)
                if entry is not None:
                    # 아틀라스 위치는 매번 조회해 페이지 초기화·교체 뒤에도 유효하게 유지한다.
                    self._queue_damage_quad(atlas, entry, round(cursor), round(y + dy),
                                            round(entry[2]), round(entry[3]), run_color, run_opacity)
                else:
                    self.text(part, cursor, y + dy, role, run_color, run_opacity,
                              max_width=remaining if clipped else None,
                              bold=bold, dynamic=dynamic_prefix and index == 0)
            if remaining is not None and width > remaining:
                break
            cursor += width

    def text(self, text: str, x: float, y: float, role: str, color: str,
             opacity: float = 1, max_width: float | None = None, align: str = "left",
             scale_x: float = 1, scale_y: float = 1, clip_rect: Rect | None = None, *, bold=False,
             letter_spacing_pixels=0, stroke_inset_pixels=0, dynamic=False):
        if opacity <= 0 or not text or scale_x <= 0 or scale_y <= 0:
            return
        if max_width is not None:
            def measure(value):
                return self.text_size(value, role, bold=bold, letter_spacing_pixels=letter_spacing_pixels)[0]

            if measure(text) > max_width:
                while text and measure(text + "…") > max_width:
                    text = text[:-1]
                if not text:
                    return
                text += "…"
        atlas = self._atlas_for_role(role, dynamic)
        atlas_rect = self._atlas_text(text, role, color, bold, letter_spacing_pixels, stroke_inset_pixels, atlas=atlas)
        if atlas_rect is None:
            texture, width, height = self._text_texture(text, role, color, bold=bold,
                                                      letter_spacing_pixels=letter_spacing_pixels,
                                                      stroke_inset_pixels=stroke_inset_pixels)
        else:
            width, height = atlas_rect[2:]
        pico = self.pico
        draw_width, draw_height = round(width * scale_x), round(height * scale_y)
        if draw_width <= 0 or draw_height <= 0:
            return
        if align == "right":
            x -= draw_width
        elif align == "center":
            x -= draw_width / 2
        if clip_rect is None and atlas_rect is not None:
            self._queue_damage_quad(atlas, atlas_rect, round(x), round(y), draw_width, draw_height, color, opacity)
            return
        destination = pico.SDL_Rect(round(x), round(y), draw_width, draw_height)
        source = None
        if clip_rect is not None:
            left = max(destination.x, ceil(clip_rect.x))
            top = max(destination.y, ceil(clip_rect.y))
            right = min(destination.x + draw_width, floor(clip_rect.x + clip_rect.width))
            bottom = min(destination.y + draw_height, floor(clip_rect.y + clip_rect.height))
            if right <= left or bottom <= top:
                return
            source_left = max(0, floor((left - destination.x) * width / draw_width))
            source_top = max(0, floor((top - destination.y) * height / draw_height))
            source_right = min(width, ceil((right - destination.x) * width / draw_width))
            source_bottom = min(height, ceil((bottom - destination.y) * height / draw_height))
            source = pico.SDL_Rect(source_left, source_top, source_right - source_left,
                                   source_bottom - source_top)
            destination = pico.SDL_Rect(left, top, right - left, bottom - top)
        if atlas_rect is not None:
            left, top, right, bottom = ((source.x / width, source.y / height,
                                         (source.x + source.w) / width, (source.y + source.h) / height)
                                        if source is not None else (0, 0, 1, 1))
            x, y, w, h = destination.x, destination.y, destination.w, destination.h
            self._submit_atlas_text(atlas_rect, ((x, y), (x + w, y), (x + w, y + h), (x, y + h)),
                                    ((left, top), (right, top), (right, bottom), (left, bottom)),
                                    self.rgba(color if self.mask_tint_cache else "#FFFFFF", opacity), atlas=atlas)
            return
        self.flush_batch()
        pico.SDL_SetTextureColorMod(texture, *(self.rgba(color)[:3] if self.mask_tint_cache else (255, 255, 255)))
        pico.SDL_SetTextureAlphaMod(texture, self.rgba(color, opacity)[3])
        pico.SDL_RenderCopy(pico.renderer, texture, byref(source) if source is not None else None,
                            byref(destination))

    def _atlas_for_role(self, role, dynamic=False):
        if role == "damage_number" and self.damage_text_atlas is not None:
            return self.damage_text_atlas
        if dynamic or role in ("v2_hp", "v2_ammo", "damage_total"):
            return self.dynamic_text_atlas or self.text_atlas
        return self.text_atlas

    def _atlas_text(self, text, role, color, bold=False, letter_spacing_pixels=0, stroke_inset_pixels=0, *, atlas=None):
        atlas = self.text_atlas if atlas is None else atlas
        if atlas is None or not self.batch_queue.active:
            return None
        color = "#FFFFFF" if self.mask_tint_cache else color
        key = text, role, color, bold, letter_spacing_pixels, stroke_inset_pixels
        return atlas.get(key, self._text_surface, *key)

    def _submit_atlas_text(self, rect, points, uv, rgba, *, atlas=None):
        atlas = self.text_atlas if atlas is None else atlas
        coordinates = self._atlas_uv(rect, uv, atlas.size)
        self.batch_queue.text_quad(points, rgba, atlas.texture, coordinates)

    def _queue_damage_quad(self, atlas, rect, x, y, width, height, color, opacity):
        uv = self._atlas_uv(rect, FULL_TEXT_UV, atlas.size)
        rgba = self.rgba(color if self.mask_tint_cache else "#FFFFFF", opacity)
        self.batch_queue.damage_quad(x, y, width, height, rgba, atlas.texture, uv)

    @staticmethod
    @lru_cache(maxsize=512)
    def _atlas_uv(rect, uv, size):
        x, y, w, h = rect
        return tuple(((x + u * w) / size, (y + v * h) / size) for u, v in uv)

    def _text_surface(self, text, role, color, bold, letter_spacing_pixels, stroke_inset_pixels):
        pico = self.pico
        with self._font_style(role, bold) as font:
            color_mod = pico.SDL_Color(*self.rgba(color))
            if letter_spacing_pixels or stroke_inset_pixels:
                from .text_style import styled_text_surface

                surface = styled_text_surface(pico, font, text, color_mod, letter_spacing_pixels, stroke_inset_pixels)
            else:
                surface = pico.TTF_RenderUTF8_Blended(font, text.encode("utf-8"), color_mod)
        if not surface:
            raise RuntimeError(f"텍스트 렌더링 실패: {text}")
        return surface

    def _text_texture(self, text: str, role: str, color: str, *, bold=False,
                      letter_spacing_pixels=0, stroke_inset_pixels=0):
        color = "#FFFFFF" if self.mask_tint_cache else color
        key = ((text, role, color, bold, letter_spacing_pixels, stroke_inset_pixels)
               if letter_spacing_pixels or stroke_inset_pixels else (text, role, color, bold))
        pico = self.pico
        if key not in self.textures:
            surface = self._text_surface(text, role, color, bold, letter_spacing_pixels, stroke_inset_pixels)
            try:
                width, height = surface.contents.w, surface.contents.h
                texture = pico.SDL_CreateTextureFromSurface(pico.renderer, surface)
            finally:
                pico.SDL_FreeSurface(surface)
            if not texture:
                raise RuntimeError("텍스트 텍스처 생성 실패")
            self.textures[key] = (texture, width, height)
            if len(self.textures) > 256:
                _, (old_texture, _, _) = self.textures.popitem(last=False)
                self.flush_batch()
                pico.SDL_DestroyTexture(old_texture)
        self.textures.move_to_end(key)
        return self.textures[key]

    def _image_entry(self, path, *, pin=False):
        pico = self.pico
        absolute = Path(path).absolute()
        key = self.image_paths.get(absolute)
        if key is None:
            key = str(absolute.resolve())
            self.image_paths[absolute] = key
            if len(self.image_paths) > 64:
                self.image_paths.popitem(last=False)
        self.image_paths.move_to_end(absolute)
        if key not in self.images:
            surface = pico.IMG_Load(key.encode("utf-8"))
            if not surface:
                raise RuntimeError(f"무기 이미지 로드 실패: {key}")
            try:
                width, height = surface.contents.w, surface.contents.h
                texture = pico.SDL_CreateTextureFromSurface(pico.renderer, surface)
            finally:
                pico.SDL_FreeSurface(surface)
            if not texture:
                raise RuntimeError(f"무기 이미지 텍스처 생성 실패: {key}")
            pico.SDL_SetTextureBlendMode(texture, pico.SDL_BLENDMODE_BLEND)
            self.images[key] = (texture, width, height)
        if pin:
            self.pinned_images.add(key)
        if len(self.images) > max(8, len(self.pinned_images) + 1):
            old_key = next((name for name in self.images if name != key and name not in self.pinned_images), None)
            if old_key is not None:
                old_texture, _, _ = self.images.pop(old_key)
                pico.SDL_DestroyTexture(old_texture)
        self.images.move_to_end(key)
        return self.images[key]

    @batch_barrier
    def preload_image(self, path):
        """첫 표시 전에 이미지와 GPU 텍스처를 준비하고 렌더러 수명 동안 유지한다."""
        self._image_entry(path, pin=True)

    @batch_barrier
    def release_image(self, path):
        """고정해 둔 이미지를 렌더러 종료 전에 내린다. 올리지 않은 이미지는 무시한다."""
        key = str(Path(path).absolute().resolve())
        self.pinned_images.discard(key)
        entry = self.images.pop(key, None)
        if entry is not None:
            self.flush_batch()
            self.pico.SDL_DestroyTexture(entry[0])

    @batch_barrier
    def image(self, path, rect, opacity=1, *, vertical_scale=1.0, tint="#FFFFFF",
              source_rect=None, preserve_aspect=True):
        """이미지 또는 원본의 선택 영역을 표시한다. 기본은 비율 유지다."""
        pico = self.pico
        texture, width, height = self._image_entry(path)
        source = None
        if source_rect is not None:
            source = pico.SDL_Rect(round(source_rect.x), round(source_rect.y),
                                   round(source_rect.width), round(source_rect.height))
            if (min(source.x, source.y) < 0 or min(source.w, source.h) <= 0
                    or source.x + source.w > width or source.y + source.h > height):
                raise ValueError("이미지 선택 영역은 원본 범위 안의 양수 크기여야 한다.")
            width, height = source.w, source.h
            pico.SDL_SetTextureScaleMode(texture, pico.SDL_ScaleModeLinear)
        if vertical_scale <= 0:
            return
        if preserve_aspect:
            scale = min(rect.width / width, rect.height / vertical_scale / height)
            draw_height = height * scale * vertical_scale
            destination = pico.SDL_Rect(round(rect.x + (rect.width - width * scale) / 2),
                                        round(rect.y + (rect.height - draw_height) / 2),
                                        round(width * scale), round(draw_height))
        else:
            destination = pico.SDL_Rect(round(rect.x), round(rect.y), round(rect.width), round(rect.height))
        pico.SDL_SetTextureAlphaMod(texture, self.rgba("#FFFFFF", opacity)[3])
        pico.SDL_SetTextureColorMod(texture, *self.rgba(tint)[:3])
        pico.SDL_RenderCopy(pico.renderer, texture, byref(source) if source is not None else None, byref(destination))

    @batch_barrier
    def weapon_silhouette(self, kind, rect, color, opacity, outline_color, outline_width):
        """부품별 반올림 대신 합쳐 둔 원본을 일정 비율로 그린다."""
        pico = self.pico
        key = ((kind, "tint_masks", outline_width) if self.mask_tint_cache
               else (kind, color, outline_color, outline_width))
        if key not in self.weapon_icons:
            if self.mask_tint_cache:
                base = self._weapon_texture(kind, (255, 255, 255), (0, 0, 0), outline_width)
                try:
                    outline = self._weapon_texture(kind, (0, 0, 0), (255, 255, 255), outline_width)
                    if pico.SDL_SetTextureBlendMode(outline, pico.SDL_BLENDMODE_ADD) != 0:
                        pico.SDL_DestroyTexture(outline)
                        raise RuntimeError("무기 외곽 마스크 합성 설정 실패")
                except BaseException:
                    pico.SDL_DestroyTexture(base)
                    raise
                self.weapon_icons[key] = base, outline
            else:
                self.weapon_icons[key] = self._weapon_texture(kind, _rgb(color), _rgb(outline_color), outline_width)
        entry = self.weapon_icons[key]
        texture = entry[0] if self.mask_tint_cache else entry
        pico.SDL_SetTextureAlphaMod(texture, self.rgba(color, opacity)[3])
        pico.SDL_SetTextureColorMod(texture, *(self.rgba(color)[:3] if self.mask_tint_cache else (255, 255, 255)))
        target = pico.SDL_Rect(round(rect.x), round(rect.y), round(rect.width), round(rect.height))
        pico.SDL_RenderCopy(pico.renderer, texture, None, byref(target))
        if self.mask_tint_cache:
            outline = entry[1]
            pico.SDL_SetTextureColorMod(outline, *self.rgba(outline_color)[:3])
            pico.SDL_SetTextureAlphaMod(outline, self.rgba(color, opacity)[3])
            pico.SDL_RenderCopy(pico.renderer, outline, None, byref(target))

    def _weapon_texture(self, kind, fill_rgb, outline_rgb, outline_width):
        pico = self.pico
        width, height, pixels = weapon_icon_pixels(kind, fill_rgb, outline_rgb, outline_width)
        surface = pico.SDL_CreateRGBSurfaceWithFormat(0, width, height, 32, pico.SDL_PIXELFORMAT_RGBA32)
        if not surface:
            raise RuntimeError("무기 실루엣 surface 생성 실패")
        try:
            if pico.SDL_LockSurface(surface) != 0:
                raise RuntimeError("무기 실루엣 surface 잠금 실패")
            try:
                for y in range(height):
                    row = bytes(pixels[y * width * 4:(y + 1) * width * 4])
                    memmove(surface.contents.pixels + y * surface.contents.pitch, row, width * 4)
            finally:
                pico.SDL_UnlockSurface(surface)
            texture = pico.SDL_CreateTextureFromSurface(pico.renderer, surface)
        finally:
            pico.SDL_FreeSurface(surface)
        if not texture:
            raise RuntimeError("무기 실루엣 텍스처 생성 실패")
        try:
            if (pico.SDL_SetTextureBlendMode(texture, pico.SDL_BLENDMODE_BLEND) != 0
                    or pico.SDL_SetTextureScaleMode(texture, pico.SDL_ScaleModeLinear) != 0):
                raise RuntimeError("무기 실루엣 합성·필터 설정 실패")
        except BaseException:
            pico.SDL_DestroyTexture(texture)
            raise
        return texture

    @batch_barrier
    def save_frame(self, path: Path, width: int, height: int):
        """자동 실행 확인용 PNG. 프레젠트하기 전의 현재 화면을 저장한다."""
        pico = self.pico
        output_width, output_height = c_int(), c_int()
        if pico.SDL_GetRendererOutputSize(pico.renderer, byref(output_width), byref(output_height)) != 0:
            raise RuntimeError("화면 저장 크기 조회 실패")
        width, height = output_width.value, output_height.value
        surface = pico.SDL_CreateRGBSurfaceWithFormat(0, width, height, 32,
                                                      pico.SDL_PIXELFORMAT_RGBA32)
        if not surface:
            raise RuntimeError("화면 저장용 surface 생성 실패")
        try:
            if pico.SDL_RenderReadPixels(pico.renderer, None, pico.SDL_PIXELFORMAT_RGBA32,
                                         surface.contents.pixels, surface.contents.pitch) != 0:
                raise RuntimeError("화면 읽기 실패")
            path.parent.mkdir(parents=True, exist_ok=True)
            if pico.IMG_SavePNG(surface, str(path).encode("utf-8")) != 0:
                raise RuntimeError("PNG 저장 실패")
        finally:
            pico.SDL_FreeSurface(surface)

    @batch_barrier
    def close(self):
        if self.text_atlas is not None:
            self.text_atlas.close()
        if self.damage_text_atlas is not None:
            self.damage_text_atlas.close()
        if self.dynamic_text_atlas is not None:
            self.dynamic_text_atlas.close()
        for entry in self.weapon_icons.values():
            for texture in entry if isinstance(entry, tuple) else (entry,):
                self.pico.SDL_DestroyTexture(texture)
        self.weapon_icons.clear()
        for texture, _, _ in self.images.values():
            self.pico.SDL_DestroyTexture(texture)
        self.images.clear()
        self.image_paths.clear()
        self.pinned_images.clear()
        for texture in self.panel_textures.values():
            self.pico.SDL_DestroyTexture(texture)
        self.panel_textures.clear()
        for texture in self.effect_textures.values():
            self.pico.SDL_DestroyTexture(texture)
        self.effect_textures.clear()
        for texture, _, _ in self.textures.values():
            self.pico.SDL_DestroyTexture(texture)
        self.textures.clear()
        for font in self.fonts.values():
            self.pico.TTF_CloseFont(font.font)
        self.fonts.clear()
        self.measurements.clear()
        if layout := self.__dict__.pop("rich_layout", None):
            layout.cache_clear()
        self.ascents.clear()
        self.geometry_vertices = self.geometry_indices = None
        self.geometry_capacity = 0
