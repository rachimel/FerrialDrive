"""Pico2D의 기존 글자 캐시를 유지하는 v2 전용 사각형 텍스처 투영."""

from contextlib import contextmanager
from collections import OrderedDict
from ctypes import byref, c_float, c_int, c_ubyte, memmove, string_at
from functools import lru_cache
from math import ceil, cos, floor, hypot, isfinite, log2, pi, sin, tau
from random import Random
from struct import Struct

import numpy as np

from ferrial_drive.ui.pico_renderer import PicoRenderer
from .panels import (clip_panel_band, clip_panel_rect, merge_panel_y_ranges, panel_bright_band_top,
                     visible_panel_polygon, visible_panel_y_range)
from .glow_pixels import neon_glow_rgba, soft_line_rgba
from ferrial_drive.rendering.hud_batch import HudBatchQueue, batch_barrier
from ferrial_drive.rendering.hud_mask_pool import HudMaskPool
from ferrial_drive.rendering.hud_panel_atlas import HudPanelAtlas, PanelRegion
from ferrial_drive.rendering.hud_text_atlas import HudTextAtlas


PARTICLE_VERTEX = Struct("=ff4Bff")
FULL_TEXTURE_UV = ((0, 0), (1, 0), (1, 1), (0, 1))
RADAR_SEGMENTS = 128
# 확대 마스크는 패널 크기×배율² RGBA 렌더 타깃이다. 전환 중 한 번 쓰는 형상이 개수 상한까지 쌓이지 않게 한다.
FILTERED_MASK_LIMIT = 128
FILTERED_MASK_CACHE_BYTES = 16 * 1024**2
RADAR_CIRCLE = tuple((cos(tau * index / RADAR_SEGMENTS), sin(tau * index / RADAR_SEGMENTS))
                     for index in range(RADAR_SEGMENTS))
RADAR_RING_INDICES = tuple(index for inner in range(RADAR_SEGMENTS)
                           for outer in ((inner + 1) % RADAR_SEGMENTS,)
                           for index in (2 * inner, 2 * inner + 1, 2 * outer,
                                         2 * outer, 2 * inner + 1, 2 * outer + 1))


class FilterShape:
    """마스크 캐시 키로 쓰는 지역 좌표 도형. 큰 튜플의 해시를 한 번만 계산한다."""
    __slots__ = ("polygons", "_hash")

    def __init__(self, polygons):
        self.polygons = polygons
        self._hash = hash(polygons)

    def __hash__(self):
        return self._hash

    def __eq__(self, other):
        return self is other or (type(other) is FilterShape and self._hash == other._hash
                                 and self.polygons == other.polygons)


def _filtered_geometry(polygons):
    left = floor(min(x for polygon in polygons for x, _ in polygon)) - 1
    top = floor(min(y for polygon in polygons for _, y in polygon)) - 1
    width = ceil(max(x for polygon in polygons for x, _ in polygon)) - left + 1
    height = ceil(max(y for polygon in polygons for _, y in polygon)) - top + 1
    local = tuple(tuple((round(x - left, 6), round(y - top, 6)) for x, y in polygon)
                  for polygon in polygons)
    return left, top, width, height, FilterShape(local)


def filter_geometry(polygons):
    """위치가 고정된 반복 도형의 필터 배치를 호출자가 미리 계산해 둘 때 사용한다."""
    return _filtered_geometry(polygons)

# 재사용하는 모션 블러 대상의 상한
MOTION_TEXTURE_LIMIT = 4


class PicoV2Renderer(PicoRenderer):
    def __init__(self, font_paths, font_sizes):
        self.ink_bottoms = {}
        self.counter_metrics = {}
        self.filtered_textures = OrderedDict()
        self.filtered_texture_bytes = {}
        self.filtered_polygons_batch_enabled = True
        self._filtered_geometry_cache = lru_cache(maxsize=128)(_filtered_geometry)
        self.scanline_textures = OrderedDict()
        self._deferred_scanlines = None
        self._scanline_layout = None
        self._blur_available = None
        self.grain_textures = OrderedDict()
        self.neon_textures = OrderedDict()
        self.soft_line_textures = OrderedDict()
        self.neon_font_sizes = dict(font_sizes)
        self.motion_texture = None
        self.motion_size = None
        self.motion_textures = OrderedDict()
        # 블러 안에서 다시 블러를 걸 때(월드 블러 속의 돌진 잔상) 바깥 대상을 지우지 않게 깊이를 센다.
        self.motion_depth = 0
        self.motion_sampler = None
        self.particle_texture = None
        self.particle_indices = None
        self.particle_instances = None
        self.compute_particles = None
        self.particle_instancing_supported = None
        super().__init__(font_paths, font_sizes)
        self.batch_queue = HudBatchQueue(self.pico)
        self.mask_pool = HudMaskPool(self.pico)
        self.panel_atlas = HudPanelAtlas(self.pico, self.flush_batch)
        # 공용 페이지는 제출 수만 감소했고 시간 이득은 불확실하다. 첫 draw 전 선택한다.
        self.panel_atlas_enabled = False
        solid = getattr(self.pico, "fdrive_native_gl", None) is not None
        self.text_atlas = HudTextAtlas(self.pico, self.flush_batch, solid_texel=solid)
        self.damage_text_atlas = HudTextAtlas(self.pico, self.flush_batch, size=512, solid_texel=solid)
        self.dynamic_text_atlas = HudTextAtlas(self.pico, self.flush_batch, size=512, solid_texel=solid)

    def _geometry_polygon(self, points, rgba, *, texture=None, uv=None, colors=None, separate_triangles=False):
        if self.batch_queue.active:
            self.batch_queue.polygon(points, rgba, texture=texture, uv=uv, colors=colors,
                                     separate_triangles=separate_triangles)
            return
        p = self.pico
        fan = tuple(value for index in range(1, len(points) - 1) for value in (0, index, index + 1))
        order = fan if separate_triangles else range(len(points))
        vertices = (p.SDL_Vertex * len(order))(*(
            p.SDL_Vertex(p.SDL_FPoint(*points[index]), p.SDL_Color(*(rgba if colors is None else colors[index])),
                         p.SDL_FPoint(*(uv[index] if uv is not None else (0, 0)))) for index in order))
        indices = tuple(range(len(order))) if separate_triangles else fan
        faces = (c_int * len(indices))(*indices)
        if p.SDL_RenderGeometry(p.renderer, texture, vertices, len(order), faces, len(indices)):
            raise RuntimeError('HUD 도형 제출 실패: ' + p.SDL_GetError().decode('utf-8', errors='replace'))

    def panel_y_range(self, surface):
        return visible_panel_y_range(surface, self.draw_transform())

    @property
    def blur_available(self):
        if self._blur_available is None:
            from ferrial_drive.rendering.canvas import renderer_info
            self._blur_available = renderer_info(self.pico).name == "opengl"
        return self._blur_available

    @contextmanager
    def scanline_batch(self, *, derive_ranges=False):
        """한 타깃의 패널 마스크를 화면 좌표로 모아 배경 뒤에 제출한다."""
        if self._deferred_scanlines is not None or not self.mask_tint_cache or not self.batch_queue.enabled:
            yield
            return
        transform = self.draw_transform()
        requests = []
        self._deferred_scanlines = transform, requests
        collected = None
        if derive_ranges:
            collected = []
            self._scanline_layout = collected, []
        try:
            yield collected
            if collected is not None:
                _, layers = self._scanline_layout
                merged = merge_panel_y_ranges(collected)
                collected[:] = merged
                for travel, layer in layers:
                    self._paint_scanline_layer(*layer, travel_ranges=(merged, travel))
        finally:
            self._scanline_layout = None
            self._deferred_scanlines = None
        if requests:
            with self.hud_batch():
                for polygon, rgba, texture, uv in requests:
                    self._geometry_polygon(polygon, rgba, texture=texture, uv=uv, separate_triangles=True)
                self.flush_batch()

    def include_scanline_panel(self, surface):
        if self._scanline_layout is not None:
            bounds = self.panel_y_range(surface)
            if bounds is not None:
                self._scanline_layout[0].append(bounds)

    def _grain_texture(self, cells, seed, frame_index):
        p = self.pico
        key = (cells, seed, frame_index)
        if key not in self.grain_textures:
            surface = p.SDL_CreateRGBSurfaceWithFormat(0, cells, cells, 32, p.SDL_PIXELFORMAT_RGBA32)
            if not surface:
                raise RuntimeError("Film grain surface 생성 실패")
            try:
                if p.SDL_LockSurface(surface) != 0:
                    raise RuntimeError("Film grain surface 잠금 실패")
                try:
                    random = Random(seed + frame_index * 104729)
                    for y in range(cells):
                        row = bytearray()
                        for _ in range(cells):
                            shade = random.randrange(256)
                            row.extend((shade, shade, shade, 255))
                        memmove(surface.contents.pixels + y * surface.contents.pitch, bytes(row), cells * 4)
                finally:
                    p.SDL_UnlockSurface(surface)
                texture = p.SDL_CreateTextureFromSurface(p.renderer, surface)
            finally:
                p.SDL_FreeSurface(surface)
            if not texture:
                raise RuntimeError("Film grain 텍스처 생성 실패")
            if (p.SDL_SetTextureBlendMode(texture, p.SDL_BLENDMODE_BLEND) != 0
                    or p.SDL_SetTextureScaleMode(texture, p.SDL_ScaleModeLinear) != 0):
                p.SDL_DestroyTexture(texture)
                raise RuntimeError("Film grain 필터 설정 실패")
            self.grain_textures[key] = texture
            if len(self.grain_textures) > 16:
                _, old = self.grain_textures.popitem(last=False)
                self.flush_batch()
                p.SDL_DestroyTexture(old)
        self.grain_textures.move_to_end(key)
        return self.grain_textures[key]

    def film_grain(self, surface, opacity, frame_index, *, tile_pixels=64, cell_pixels=1.25, seed=173,
                   tint="#FFFFFF"):
        """화면 좌표의 작은 흑백 타일을 패널 면 안에서만 반복한다."""
        if opacity <= 0:
            return
        if not all(map(isfinite, (tile_pixels, cell_pixels))) or not 0 < cell_pixels <= tile_pixels:
            raise ValueError("Film grain 입자·타일 크기는 양수이며 입자가 타일보다 클 수 없다.")
        p = self.pico
        sx, sy = c_float(), c_float()
        viewport, output_width, output_height = p.SDL_Rect(), c_int(), c_int()
        p.SDL_RenderGetScale(p.renderer, byref(sx), byref(sy))
        p.SDL_RenderGetViewport(p.renderer, byref(viewport))
        p.SDL_GetRendererOutputSize(p.renderer, byref(output_width), byref(output_height))
        screen = tuple(((x + viewport.x) * sx.value, (y + viewport.y) * sy.value) for x, y in surface)
        screen = clip_panel_rect(screen, 0, 0, output_width.value, output_height.value)
        if len(screen) < 3:
            return
        texture = self._grain_texture(ceil(tile_pixels / cell_pixels), seed, frame_index)
        rgba = self.rgba(tint, opacity)
        for row in range(floor(min(y for _, y in screen) / tile_pixels), ceil(max(y for _, y in screen) / tile_pixels)):
            for column in range(floor(min(x for x, _ in screen) / tile_pixels), ceil(max(x for x, _ in screen) / tile_pixels)):
                left, top = column * tile_pixels, row * tile_pixels
                polygon = clip_panel_rect(screen, left, top, tile_pixels, tile_pixels)
                if len(polygon) < 3:
                    continue
                points = tuple((x / sx.value - viewport.x, y / sy.value - viewport.y) for x, y in polygon)
                uv = tuple(((x - left) / tile_pixels, (y - top) / tile_pixels) for x, y in polygon)
                self._geometry_polygon(points, rgba, texture=texture, uv=uv, separate_triangles=True)

    @batch_barrier
    def soft_line(self, first, last, color, opacity=1, width_pixels=1):
        """선분에서 멀어질수록 투명해지는 둥근 빛띠를 캐시해 합성한다."""
        dx, dy = last[0] - first[0], last[1] - first[1]
        length = hypot(dx, dy)
        if opacity <= 0 or length <= 0 or width_pixels <= 0:
            return
        # 이동·회전·색·맥동은 정점에만 적용하고 같은 마스크를 재사용한다.
        key = round(length, 6), round(width_pixels, 6)
        radius = max(1.0, width_pixels / 2)
        pad = radius + 1
        width, height = ceil(length + pad * 2), ceil(pad * 2)
        p = self.pico
        if key not in self.soft_line_textures:
            pixels = soft_line_rgba(length, width_pixels)
            pixel_height, pixel_width = pixels.shape[:2]
            surface = p.SDL_CreateRGBSurfaceWithFormat(
                0, pixel_width, pixel_height, 32, p.SDL_PIXELFORMAT_RGBA32)
            if not surface:
                raise RuntimeError("빛띠 surface 생성 실패")
            try:
                if p.SDL_LockSurface(surface) != 0:
                    raise RuntimeError("빛띠 surface 잠금 실패")
                try:
                    for y in range(pixel_height):
                        memmove(surface.contents.pixels + y * surface.contents.pitch,
                                pixels[y].ctypes.data, pixel_width * 4)
                finally:
                    p.SDL_UnlockSurface(surface)
                texture = p.SDL_CreateTextureFromSurface(p.renderer, surface)
            finally:
                p.SDL_FreeSurface(surface)
            if not texture:
                raise RuntimeError("빛띠 텍스처 생성 실패")
            if (p.SDL_SetTextureBlendMode(texture, p.SDL_BLENDMODE_BLEND) != 0
                    or p.SDL_SetTextureScaleMode(texture, p.SDL_ScaleModeLinear) != 0):
                p.SDL_DestroyTexture(texture)
                raise RuntimeError("빛띠 합성·필터 설정 실패")
            self.soft_line_textures[key] = texture
            if len(self.soft_line_textures) > 64:
                _, old = self.soft_line_textures.popitem(last=False)
                p.SDL_DestroyTexture(old)
        self.soft_line_textures.move_to_end(key)
        ux, uy = dx / length, dy / length
        points = tuple((first[0] + ux * x - uy * y, first[1] + uy * x + ux * y)
                       for x, y in ((-pad, -height / 2), (width - pad, -height / 2),
                                    (width - pad, height / 2), (-pad, height / 2)))
        self._geometry_polygon(points, self.rgba(color, opacity), texture=self.soft_line_textures[key],
                               uv=((0, 0), (1, 0), (1, 1), (0, 1)), separate_triangles=True)

    def _neon_glow_surface(self, text, role, color, radius, bold):
        p = self.pico
        with self._font_style(role, bold) as font:
            original = p.TTF_RenderUTF8_Blended(font, text.encode("utf-8"), p.SDL_Color(255, 255, 255, 255))
        if not original:
            raise RuntimeError("네온 글자 마스크 생성 실패")
        try:
            source = p.SDL_ConvertSurfaceFormat(original, p.SDL_PIXELFORMAT_RGBA32, 0)
        finally:
            p.SDL_FreeSurface(original)
        if not source:
            raise RuntimeError("네온 글자 마스크 변환 실패")
        try:
            if p.SDL_LockSurface(source) != 0:
                raise RuntimeError("네온 글자 마스크 잠금 실패")
            try:
                width, height, pitch = source.contents.w, source.contents.h, source.contents.pitch
                data = string_at(source.contents.pixels, pitch * height)
                alpha = np.frombuffer(data, dtype=np.uint8).reshape(height, pitch)[:, 3:width * 4:4]
            finally:
                p.SDL_UnlockSurface(source)
        finally:
            p.SDL_FreeSurface(source)
        pixels = neon_glow_rgba(alpha, radius, self.rgba(color)[:3])
        height, width = pixels.shape[:2]
        surface = p.SDL_CreateRGBSurfaceWithFormat(0, width, height, 32, p.SDL_PIXELFORMAT_RGBA32)
        if not surface:
            raise RuntimeError("네온 광 surface 생성 실패")
        try:
            if p.SDL_LockSurface(surface) != 0:
                raise RuntimeError("네온 광 surface 잠금 실패")
            try:
                for y in range(height):
                    memmove(surface.contents.pixels + y * surface.contents.pitch,
                            pixels[y].ctypes.data, width * 4)
            finally:
                p.SDL_UnlockSurface(surface)
        except BaseException:
            p.SDL_FreeSurface(surface)
            raise
        return surface

    def _neon_texture(self, text, role, color, radius, *, bold=False):
        p = self.pico
        key = (text, role, color, radius, bold)
        if key not in self.neon_textures:
            surface = self._neon_glow_surface(*key)
            try:
                width, height = surface.contents.w, surface.contents.h
                texture = p.SDL_CreateTextureFromSurface(p.renderer, surface)
            finally:
                p.SDL_FreeSurface(surface)
            if not texture:
                raise RuntimeError("네온 광 텍스처 생성 실패")
            if (p.SDL_SetTextureBlendMode(texture, p.SDL_BLENDMODE_BLEND)
                    or p.SDL_SetTextureScaleMode(texture, p.SDL_ScaleModeLinear)):
                p.SDL_DestroyTexture(texture)
                raise RuntimeError("네온 광 필터 설정 실패")
            self.neon_textures[key] = (texture, width, height, ceil(radius))
            if len(self.neon_textures) > 64:
                _, (old, _, _, _) = self.neon_textures.popitem(last=False)
                p.SDL_DestroyTexture(old)
        self.neon_textures.move_to_end(key)
        return self.neon_textures[key]

    def _draw_neon_glow(self, text, x, y, role, color, opacity, radius, *, bold=False):
        mask_color = "#FFFFFF" if self.mask_tint_cache else color
        key = (text, role, mask_color, radius, bold)
        atlas = self._atlas_for_role(role)
        if atlas is not None and self.batch_queue.active:
            rect = atlas.get(("glow", *key), lambda: self._neon_glow_surface(*key))
            if rect is not None:
                pad = ceil(radius)
                self._submit_atlas_quad(rect, x - pad, y - pad, *rect[2:], color, opacity, atlas)
                return
        self.flush_batch()
        texture, width, height, pad = self._neon_texture(text, role, mask_color, radius, bold=bold)
        self.pico.SDL_SetTextureColorMod(texture, *(self.rgba(color)[:3] if self.mask_tint_cache else (255, 255, 255)))
        self.pico.SDL_SetTextureAlphaMod(texture, self.rgba(color, opacity)[3])
        destination = self.pico.SDL_FRect(x - pad, y - pad, width, height)
        if self.pico.SDL_RenderCopyF(self.pico.renderer, texture, None, byref(destination)) != 0:
            raise RuntimeError("네온 광 표시 실패")

    def _submit_atlas_quad(self, rect, x, y, width, height, color, opacity, atlas):
        self._submit_atlas_text(rect, ((x, y), (x + width, y), (x + width, y + height), (x, y + height)),
                                ((0, 0), (1, 0), (1, 1), (0, 1)),
                                self.rgba(color if self.mask_tint_cache else "#FFFFFF", opacity), atlas=atlas)

    def _neon_core_surface(self, text, role, mask_color, bold, gradient_bottom_ratio, resolution_scale):
        p = self.pico
        size = self.neon_font_sizes[role]
        surface = None
        with self._font_style(role, bold) as font:
            if p.TTF_SetFontSize(font, max(1, round(size * resolution_scale))) != 0:
                raise RuntimeError("네온 본문 확대 실패")
            try:
                if gradient_bottom_ratio < 1:
                    from ferrial_drive.ui.text_style import styled_text_surface

                    surface = styled_text_surface(p, font, text, p.SDL_Color(*self.rgba(mask_color)), 0, 0,
                                                  gradient_bottom_ratio)
                else:
                    surface = p.TTF_RenderUTF8_Blended(font, text.encode("utf-8"), p.SDL_Color(*self.rgba(mask_color)))
            finally:
                if p.TTF_SetFontSize(font, size) != 0:
                    if surface:
                        p.SDL_FreeSurface(surface)
                    raise RuntimeError("네온 본문 글꼴 크기 복원 실패")
        if not surface:
            raise RuntimeError("네온 본문 생성 실패")
        return surface

    def _draw_neon_core(self, text, x, y, role, color, opacity, *, bold=False, gradient_bottom_ratio=1):
        """탄약은 1배, 나머지는 3배 해상도로 만들고 같은 표시 크기를 쓴다."""
        p = self.pico
        resolution_scale = 1 if role == "v2_ammo" else 3
        mask_color = "#FFFFFF" if self.mask_tint_cache else color
        params = text, role, mask_color, bold, gradient_bottom_ratio, resolution_scale
        key = ("neon_core", *params)
        atlas = self._atlas_for_role(role)
        if atlas is not None and self.batch_queue.active:
            rect = atlas.get(key, lambda: self._neon_core_surface(*params))
            if rect is not None:
                width, height = self.text_size(text, role, bold=bold)
                self._submit_atlas_quad(rect, x, y, width, height, color, opacity, atlas)
                return
        self.flush_batch()
        if key not in self.textures:
            width, height = self.text_size(text, role, bold=bold)
            surface = self._neon_core_surface(*params)
            try:
                texture = p.SDL_CreateTextureFromSurface(p.renderer, surface)
            finally:
                p.SDL_FreeSurface(surface)
            if not texture:
                raise RuntimeError("네온 본문 텍스처 생성 실패")
            if p.SDL_SetTextureScaleMode(texture, p.SDL_ScaleModeLinear) != 0:
                p.SDL_DestroyTexture(texture)
                raise RuntimeError("네온 본문 필터 설정 실패")
            self.textures[key] = (texture, width, height)
            if len(self.textures) > 256:
                _, (old, _, _) = self.textures.popitem(last=False)
                p.SDL_DestroyTexture(old)
        self.textures.move_to_end(key)
        texture, width, height = self.textures[key]
        p.SDL_SetTextureColorMod(texture, *(self.rgba(color)[:3] if self.mask_tint_cache else (255, 255, 255)))
        p.SDL_SetTextureAlphaMod(texture, self.rgba(color, opacity)[3])
        destination = p.SDL_FRect(x, y, width, height)
        if p.SDL_RenderCopyF(p.renderer, texture, None, byref(destination)) != 0:
            raise RuntimeError("네온 본문 표시 실패")

    def gradient_text(self, text, x, y, role, color, opacity=1, *, gradient_bottom_ratio=1):
        """글자 내부에만 세로 밝기 변화를 적용한다."""
        if opacity > 0 and text:
            self._draw_neon_core(text, x, y, role, color, opacity, gradient_bottom_ratio=gradient_bottom_ratio)

    def neon_text(self, text, x, y, role, color, opacity=1, *, glow_color, radius_pixels=4, glow_opacity=0.12,
                  glow_passes=1, bold=False, gradient_bottom_ratio=1):
        """캐시한 가우시안 광을 먼저 그리고 원래 글자를 같은 위치에 겹친다."""
        if opacity <= 0 or not text:
            return
        if glow_opacity > 0 and radius_pixels > 0:
            for _ in range(glow_passes):
                self._draw_neon_glow(text, x, y, role, glow_color, opacity * glow_opacity, radius_pixels, bold=bold)
        self._draw_neon_core(text, x, y, role, color, opacity, bold=bold, gradient_bottom_ratio=gradient_bottom_ratio)

    def _scanline_texture(self, height, spacing, thickness, color, band_height):
        """줄무늬와 부드러운 띠를 같은 텍스처의 두 열에 캐시한다."""
        p = self.pico
        if self.mask_tint_cache:
            color = "#FFFFFF"
        span = 1 << max(6, ceil(log2(height + max(spacing, band_height) + 1)))
        logical_height = span * 2 if band_height else span
        key = (span, spacing, thickness, color, band_height)
        if key not in self.scanline_textures:
            rows = logical_height * 2
            surface = p.SDL_CreateRGBSurfaceWithFormat(0, 2, rows, 32, p.SDL_PIXELFORMAT_RGBA32)
            if not surface:
                raise RuntimeError("Scanline 패턴 surface 생성 실패")
            try:
                if p.SDL_LockSurface(surface) != 0:
                    raise RuntimeError("Scanline 패턴 surface 잠금 실패")
                try:
                    rgb = self.rgba(color)[:3]
                    stripe = bytes((*rgb, 255))
                    gap = bytes((*rgb, 0))
                    transparent = bytes((255, 255, 255, 0))
                    pixels = bytearray()
                    for index in range(rows):
                        position = (index + .5) / 2
                        offset = position % spacing
                        pixels.extend(stripe if (offset - spacing / 2) % spacing < thickness else gap)
                        distance = position - span
                        if 0 < distance < band_height:
                            alpha = round(255 * (.5 - .5 * cos(2 * pi * distance / band_height)))
                            pixels.extend((255, 255, 255, alpha))
                        else:
                            pixels.extend(transparent)
                    target, pitch = surface.contents.pixels, surface.contents.pitch
                    if pitch == 8:
                        memmove(target, bytes(pixels), len(pixels))
                    else:
                        for index in range(rows):
                            memmove(target + index * pitch, bytes(pixels[index * 8:index * 8 + 8]), 8)
                finally:
                    p.SDL_UnlockSurface(surface)
                texture = p.SDL_CreateTextureFromSurface(p.renderer, surface)
            finally:
                p.SDL_FreeSurface(surface)
            if not texture:
                raise RuntimeError("Scanline 패턴 텍스처 생성 실패")
            if (p.SDL_SetTextureBlendMode(texture, p.SDL_BLENDMODE_BLEND) != 0
                    or p.SDL_SetTextureScaleMode(texture, p.SDL_ScaleModeLinear) != 0):
                p.SDL_DestroyTexture(texture)
                raise RuntimeError("Scanline 패턴 필터 설정 실패")
            self.scanline_textures[key] = texture
            if len(self.scanline_textures) > 8:
                _, old = self.scanline_textures.popitem(last=False)
                self.flush_batch()
                p.SDL_DestroyTexture(old)
        self.scanline_textures.move_to_end(key)
        return self.scanline_textures[key], logical_height, span

    def scanline_layer(self, surface, color, opacity, spacing_pixels, thickness_pixels, offset_pixels, *,
                       bright_band=None, highlight_color=None, highlight_opacity=0, travel_ranges=None):
        """같은 패널 외곽 위로 반복 줄무늬와 부드러운 밝기 띠를 합성한다."""
        if bright_band is not None and highlight_color is None:
            highlight_color, highlight_opacity, opacity = color, opacity, 0
        if opacity <= 0 and highlight_opacity <= 0:
            return
        transform = self.draw_transform()
        (_, scale_y), (_, viewport_y, _, _), (_, height), _ = transform
        batch = self._deferred_scanlines
        if batch is None:
            top, bottom = -viewport_y, height / scale_y - viewport_y
            panel_top, panel_bottom = min(y for _, y in surface), max(y for _, y in surface)
            if panel_bottom <= top or panel_top >= bottom:
                return
            polygon = (clip_panel_band(surface, top, bottom - top)
                       if panel_top < top or panel_bottom > bottom else surface)
            if len(polygon) < 3:
                return
            rows = tuple((y + viewport_y) * scale_y for _, y in polygon)
        else:
            screen = visible_panel_polygon(surface, transform)
            if len(screen) < 3:
                return
            base_transform, _ = batch
            _, _, (_, height), _ = base_transform
            polygon = self._scanline_batch_polygon(screen, transform, base_transform)
            rows = tuple(y for _, y in screen)
        if self._scanline_layout is not None and travel_ranges is not None and travel_ranges[0] is None:
            ranges, layers = self._scanline_layout
            bounds = min(rows), max(rows)
            ranges.append(bounds)
            layers.append((travel_ranges[1], (polygon, rows, height, color, opacity, spacing_pixels,
                           thickness_pixels, offset_pixels, bright_band, highlight_color, highlight_opacity, bounds)))
            return
        bounds = min(rows), max(rows)
        if batch is None and travel_ranges is not None and travel_ranges[0] is not None:
            bounds = visible_panel_y_range(surface, transform)
        self._paint_scanline_layer(polygon, rows, height, color, opacity, spacing_pixels, thickness_pixels,
                                   offset_pixels, bright_band, highlight_color, highlight_opacity, bounds,
                                   travel_ranges=travel_ranges)

    def _paint_scanline_layer(self, polygon, rows, height, color, opacity, spacing_pixels, thickness_pixels,
                              offset_pixels, bright_band, highlight_color, highlight_opacity, bounds, *, travel_ranges):
        band_top, band_height = bright_band if bright_band is not None else (None, 0)
        screen_top, screen_bottom = min(rows), max(rows)
        if band_height and highlight_opacity > 0 and travel_ranges is not None and travel_ranges[0] is not None:
            ranges, travel = travel_ranges
            band_top = None if bounds is None else panel_bright_band_top(ranges, travel, band_height, sum(bounds) / 2)
        show_band = (band_top is not None and band_height > 0 and highlight_opacity > 0
                     and band_top < screen_bottom and band_top + band_height > screen_top)
        if opacity <= 0 and not show_band:
            return
        texture, logical_height, span = self._scanline_texture(height, spacing_pixels, thickness_pixels,
                                                             color, band_height)
        if opacity > 0:
            offset = spacing_pixels - offset_pixels % spacing_pixels
            rgba = self.rgba(color if self.mask_tint_cache else "#FFFFFF", opacity)
            uv = tuple((.25, (y + offset) / logical_height) for y in rows)
            self._submit_panel_scanline(polygon, rgba, texture, uv)
        if show_band:
            rgba = self.rgba(highlight_color, highlight_opacity)
            uv = tuple((.75, (y - band_top + span) / logical_height) for y in rows)
            self._submit_panel_scanline(polygon, rgba, texture, uv)

    def _submit_panel_scanline(self, polygon, rgba, texture, uv):
        if self._deferred_scanlines is None:
            self._geometry_polygon(polygon, rgba, texture=texture, uv=uv, separate_triangles=True)
        else:
            self._deferred_scanlines[1].append((polygon, rgba, texture, uv))

    def _scanline_batch_polygon(self, screen, transform, base_transform):
        source_scale, source_origin = self._raster_transform(transform)
        base_scale, base_origin = self._raster_transform(base_transform)
        (sx, sy), (vx, vy, _, _), _, _ = transform
        ax, ay = source_scale[0] / sx, source_scale[1] / sy
        bx = source_origin[0] - vx * source_scale[0] - base_origin[0]
        by = source_origin[1] - vy * source_scale[1] - base_origin[1]
        return tuple(((x * ax + bx) / base_scale[0], (y * ay + by) / base_scale[1]) for x, y in screen)

    def _raster_transform(self, transform):
        (sx, sy), (vx, vy, width, height), _, _ = transform
        if getattr(self.pico, "fdrive_native_gl", None) is None:
            return (sx, sy), (vx * sx, vy * sy)
        # 직접 OpenGL은 정수 뷰포트에 논리 좌표를 투영한다.
        return (int(width * sx) / width, int(height * sy) / height), (int(vx * sx), int(vy * sy))

    def filtered_polygons(self, polygons, color, opacity=1, samples=2, *, grain=None, geometry=None):
        """확대 렌더를 선형 축소하고 이동·투명도와 무관한 도형 텍스처를 재사용한다."""
        if opacity <= 0:
            return
        if type(samples) is not int or not 2 <= samples <= 4:
            raise ValueError("도형 필터 배율은 2~4의 정수여야 한다.")
        if geometry is not None:
            left, top, width, height, local = geometry
        elif self.filtered_polygons_batch_enabled:
            try:
                left, top, width, height, local = self._filtered_geometry_cache(polygons)
            except TypeError:
                left, top, width, height, local = _filtered_geometry(polygons)
        else:
            left, top, width, height, local = _filtered_geometry(polygons)
        paired = grain is not None and self.mask_tint_cache
        mask_color = "#FFFFFF" if self.mask_tint_cache else color
        key_color = "grain_tint_masks" if paired else mask_color
        key = (local, key_color, samples) if grain is None else (local, key_color, samples, grain)
        p = self.pico
        if key not in self.filtered_textures:
            if paired:
                base = self._filtered_texture(local.polygons, "#FFFFFF", width, height, samples, grain=grain, grain_color="#000000")
                base = self._pack_panel_mask(base, width * samples, height * samples, p.SDL_BLENDMODE_BLEND)
                try:
                    noise = self._filtered_texture(local.polygons, "#000000", width, height, samples, grain=grain)
                    if p.SDL_SetTextureBlendMode(noise, p.SDL_BLENDMODE_ADD) != 0:
                        p.SDL_DestroyTexture(noise)
                        raise RuntimeError("패널 노이즈 마스크 합성 설정 실패")
                    noise = self._pack_panel_mask(noise, width * samples, height * samples, p.SDL_BLENDMODE_ADD)
                except BaseException:
                    self._release_panel_mask(base)
                    raise
                self.filtered_textures[key] = base, noise
            else:
                mask = self._filtered_texture(local.polygons, mask_color, width, height, samples, grain=grain)
                self.filtered_textures[key] = self._pack_panel_mask(mask, width * samples, height * samples, p.SDL_BLENDMODE_BLEND)
            self._account_filtered_mask(key, width * samples * height * samples * 4)
        self.filtered_textures.move_to_end(key)
        entry = self.filtered_textures[key]
        texture = entry[0] if paired else entry
        rgba = self.rgba(color if self.mask_tint_cache else "#FFFFFF", opacity)
        queue = self.batch_queue
        # SDL은 배율이 바뀌면 텍스처 복사와 꼭짓점의 위치를 다르게 반올림한다.
        if self.filtered_polygons_batch_enabled and queue.active and queue.unit_scale():
            queue.texture_rect(left, top, width, height, rgba,
                               texture.texture if isinstance(texture, PanelRegion) else texture,
                               texture.uv if isinstance(texture, PanelRegion) else FULL_TEXTURE_UV)
            if paired:
                noise = entry[1]
                queue.texture_rect(left, top, width, height, (255, 255, 255, rgba[3]),
                                   noise.texture if isinstance(noise, PanelRegion) else noise,
                                   noise.uv if isinstance(noise, PanelRegion) else FULL_TEXTURE_UV)
            return
        self.flush_batch()
        source = byref(texture.rect) if isinstance(texture, PanelRegion) else None
        texture = texture.texture if isinstance(texture, PanelRegion) else texture
        p.SDL_SetTextureColorMod(texture, *rgba[:3])
        p.SDL_SetTextureAlphaMod(texture, rgba[3])
        destination = p.SDL_FRect(left, top, width, height)
        if p.SDL_RenderCopyF(p.renderer, texture, source, byref(destination)) != 0:
            raise RuntimeError("필터 도형 표시 실패")
        if paired:
            # 바탕은 표준 알파, 회색 성분은 가산 합성해 원래 노이즈의 밝기를 보존한다.
            noise = entry[1]
            source = byref(noise.rect) if isinstance(noise, PanelRegion) else None
            noise = noise.texture if isinstance(noise, PanelRegion) else noise
            p.SDL_SetTextureAlphaMod(noise, rgba[3])
            if p.SDL_RenderCopyF(p.renderer, noise, source, byref(destination)) != 0:
                raise RuntimeError("패널 노이즈 마스크 표시 실패")

    def _account_filtered_mask(self, key, texel_bytes):
        """개별 렌더 타깃의 바이트를 세고 오래된 마스크부터 반납한다. 공용 아틀라스 영역은 따로 세지 않는다."""
        entry = self.filtered_textures[key]
        cost = sum(texel_bytes for texture in (entry if isinstance(entry, tuple) else (entry,))
                   if not isinstance(texture, PanelRegion))
        sizes = self.filtered_texture_bytes
        sizes[key] = cost
        # 삽입은 새 마스크를 그릴 때만 일어난다. 외부에서 비운 캐시와도 어긋나지 않게 현재 항목으로 합산한다.
        total = sum(sizes.get(name, 0) for name in self.filtered_textures)
        while len(self.filtered_textures) > 1 and (len(self.filtered_textures) > FILTERED_MASK_LIMIT
                                                   or total > FILTERED_MASK_CACHE_BYTES):
            self.flush_batch()
            old_key, old = self.filtered_textures.popitem(last=False)
            total -= sizes.pop(old_key, 0)
            for texture in old if isinstance(old, tuple) else (old,):
                self._release_panel_mask(texture, pooled=True)
        for name in [name for name in sizes if name not in self.filtered_textures]:
            del sizes[name]

    def _pack_panel_mask(self, texture, width, height, blend):
        if not self.panel_atlas_enabled or getattr(self.pico, 'fdrive_native_gl', None) is None:
            return texture
        try:
            region = self.panel_atlas.pack(texture, width, height, blend)
        except BaseException:
            self.pico.SDL_DestroyTexture(texture)
            raise
        if region is not None:
            self.pico.SDL_DestroyTexture(texture)
            return region
        return texture

    def _release_panel_mask(self, mask, *, pooled=False):
        if isinstance(mask, PanelRegion):
            self.panel_atlas.release(mask)
        else:
            if pooled:
                self.mask_pool.store(mask)
            else:
                self.pico.SDL_DestroyTexture(mask)

    @batch_barrier
    def _filtered_texture(self, polygons, color, width, height, samples, *, grain=None, grain_color="#FFFFFF"):
        p = self.pico
        texture = self.mask_pool.take(width * samples, height * samples)
        if not texture:
            raise RuntimeError("필터 도형 텍스처 생성 실패")
        target = p.SDL_GetRenderTarget(p.renderer)
        sx, sy, blend = c_float(), c_float(), c_int()
        viewport, clip = p.SDL_Rect(), p.SDL_Rect()
        rgba = [c_ubyte() for _ in range(4)]
        p.SDL_RenderGetScale(p.renderer, byref(sx), byref(sy))
        p.SDL_RenderGetViewport(p.renderer, byref(viewport))
        clipped = p.SDL_RenderIsClipEnabled(p.renderer)
        p.SDL_RenderGetClipRect(p.renderer, byref(clip))
        p.SDL_GetRenderDrawBlendMode(p.renderer, byref(blend))
        p.SDL_GetRenderDrawColor(p.renderer, *(byref(value) for value in rgba))
        try:
            try:
                if p.SDL_SetRenderTarget(p.renderer, texture) != 0:
                    raise RuntimeError("필터 도형 렌더 대상 설정 실패")
                p.SDL_RenderSetScale(p.renderer, 1, 1)
                p.SDL_RenderSetViewport(p.renderer, None)
                p.SDL_RenderSetClipRect(p.renderer, None)
                # 투명 여백도 같은 RGB로 채워 선형 필터의 검은 가장자리를 방지한다.
                p.SDL_SetRenderDrawColor(p.renderer, *self.rgba(color)[:3], 0)
                p.SDL_RenderClear(p.renderer)
                p.SDL_SetRenderDrawBlendMode(p.renderer, p.SDL_BLENDMODE_NONE)
                for polygon in polygons:
                    points = tuple((x * samples, y * samples) for x, y in polygon)
                    for index in range(1, len(points) - 1):
                        self.filled_triangle(points[0], points[index], points[index + 1], color)
                if grain is not None:
                    opacity, tile, cell, seed = grain
                    p.SDL_SetRenderDrawBlendMode(p.renderer, p.SDL_BLENDMODE_BLEND)
                    for polygon in polygons:
                        points = tuple((x * samples, y * samples) for x, y in polygon)
                        self.film_grain(points, opacity, 0, tile_pixels=tile * samples,
                                        cell_pixels=cell * samples, seed=seed, tint=grain_color)
            finally:
                try:
                    self.flush_batch()
                finally:
                    p.SDL_SetRenderTarget(p.renderer, target)
                    p.SDL_RenderSetScale(p.renderer, sx.value, sy.value)
                    p.SDL_RenderSetViewport(p.renderer, byref(viewport))
                    p.SDL_RenderSetClipRect(p.renderer, byref(clip) if clipped else None)
                    p.SDL_SetRenderDrawBlendMode(p.renderer, blend.value)
                    p.SDL_SetRenderDrawColor(p.renderer, *(value.value for value in rgba))
            if (p.SDL_SetTextureBlendMode(texture, p.SDL_BLENDMODE_BLEND) != 0
                    or p.SDL_SetTextureScaleMode(texture, p.SDL_ScaleModeLinear) != 0):
                raise RuntimeError("도형 축소 필터 설정 실패")
        except BaseException:
            p.SDL_DestroyTexture(texture)
            raise
        return texture

    def prepare_directional_blur(self):
        """방향 블러 프로그램을 가진 객체를 만든다. 블러를 쓸 수 없는 렌더러에서는 아무것도 하지 않는다."""
        if self.motion_sampler is None and self.blur_available:
            from ferrial_drive.rendering.directional_blur import DirectionalBlurSampler
            self.motion_sampler = DirectionalBlurSampler(self.pico)

    @contextmanager
    def directional_blur(self, bounds, displacement, strength, samples=33, *, forward_bias=0,
                         resolution_scale=1, warp_amount=0, zoom_amount=0, zoom_center=None):
        """UI 레이어를 같은 화면 좌표에 렌더한 뒤 방향성 필터로 합성한다."""
        queue = self.batch_queue
        if queue is not None and queue.kind is not None:
            self.flush_batch()
        if not isfinite(resolution_scale) or not 0 < resolution_scale <= 1:
            raise ValueError("블러 해상도 배율은 0 초과 1 이하여야 한다.")
        if strength <= 0 or not self.blur_available:
            yield
            return
        p = self.pico
        native = getattr(p, "fdrive_native_gl", None)
        scale, viewport_values, output_size, clipping = self.draw_transform()
        texture_size = tuple(max(1, round(value * resolution_scale)) for value in output_size)
        fx, fy = (value / original for value, original in zip(texture_size, output_size))
        self.prepare_directional_blur()
        key = texture_size, self.motion_depth
        if key not in self.motion_textures:
            texture = p.SDL_CreateTexture(p.renderer, p.SDL_PIXELFORMAT_RGBA8888,
                                          p.SDL_TEXTUREACCESS_TARGET, *texture_size)
            if not texture:
                raise RuntimeError('모션 블러 대상 텍스처 생성 실패')
            p.SDL_SetTextureScaleMode(texture, p.SDL_ScaleModeLinear)
            self.motion_textures[key] = texture
            # 바깥과 중첩 대상, 해상도가 다른 대상까지 남긴다. 방금 만든 것과 사용 중인 바깥 대상은 최근 항목이다.
            if len(self.motion_textures) > MOTION_TEXTURE_LIMIT:
                _, old = self.motion_textures.popitem(last=False)
                p.SDL_DestroyTexture(old)
        self.motion_textures.move_to_end(key)
        texture = self.motion_texture = self.motion_textures[key]
        self.motion_size = texture_size
        render_scale = scale[0] * fx, scale[1] * fy
        if native is None:
            viewport = p.SDL_Rect(*viewport_values)
            clip = byref(p.SDL_Rect(*clipping)) if clipping is not None else None
            blend = c_int()
            rgba = [c_ubyte() for _ in range(4)]
            p.SDL_GetRenderDrawBlendMode(p.renderer, byref(blend))
            p.SDL_GetRenderDrawColor(p.renderer, *(byref(value) for value in rgba))
            draw_blend, draw_color = blend.value, tuple(value.value for value in rgba)
            scope = self._sdl_blur_target(texture, render_scale, scale, viewport, clip)
        else:
            draw_blend, draw_color = native.draw_blend, native.draw_color
            scope = native.canvas_target(texture, render_scale, (scale, viewport_values, clipping))
        try:
            with scope:
                p.SDL_SetRenderDrawColor(p.renderer, 0, 0, 0, 0)
                p.SDL_RenderClear(p.renderer)
                self.motion_depth += 1
                try:
                    yield
                finally:
                    self.motion_depth -= 1
                    if queue is not None and queue.kind is not None:
                        self.flush_batch()
        finally:
            p.SDL_SetRenderDrawBlendMode(p.renderer, draw_blend)
            p.SDL_SetRenderDrawColor(p.renderer, *draw_color)
        sx, sy = scale
        vx, vy, _, _ = viewport_values
        warp_pad = hypot(bounds.width, bounds.height) * .425 * warp_amount
        pad_x, pad_y = (abs(value) + warp_pad + 8 for value in displacement)
        left = max(0, floor((bounds.x - pad_x + vx) * sx))
        top = max(0, floor((bounds.y - pad_y + vy) * sy))
        right = min(output_size[0], ceil((bounds.x + bounds.width + pad_x + vx) * sx))
        bottom = min(output_size[1], ceil((bounds.y + bounds.height + pad_y + vy) * sy))
        if right <= left or bottom <= top:
            return
        source_left, source_top = floor(left * fx), floor(top * fy)
        source_right, source_bottom = ceil(right * fx), ceil(bottom * fy)
        source = p.SDL_Rect(source_left, source_top, source_right - source_left, source_bottom - source_top)
        # 축소 텍스처의 경계를 원래 화면 픽셀로 환산한다.
        # 논리 좌표로 되돌리지 않아 viewport 반올림에 따른 위치 흔들림을 피한다.
        destination = p.SDL_FRect(source.x / fx, source.y / fy, source.w / fx, source.h / fy)
        center = ((bounds.x + bounds.width * .5 + vx) * sx * fx,
                  (bounds.y + bounds.height * .5 + vy) * sy * fy)
        radial_center = center if zoom_center is None else ((zoom_center[0] + vx) * sx * fx,
                                                            (zoom_center[1] + vy) * sy * fy)
        screen_clip = None
        if clipping is not None:
            cx, cy, cw, ch = clipping
            screen_clip = (round((cx + vx) * sx), round((cy + vy) * sy), round(cw * sx), round(ch * sy))
        try:
            if native is None:
                p.SDL_RenderSetScale(p.renderer, 1, 1)
                p.SDL_RenderSetViewport(p.renderer, None)
                p.SDL_RenderSetClipRect(p.renderer, byref(p.SDL_Rect(*screen_clip)) if screen_clip else None)
            self.motion_sampler.draw_blurred(texture, texture_size, source, destination,
                                             (displacement[0] * sx * fx, displacement[1] * sy * fy), strength, samples,
                                             forward_bias=forward_bias, warp_amount=warp_amount, warp_center=center,
                                             zoom_amount=zoom_amount, zoom_center=radial_center,
                                             clamp_edges=zoom_center is not None,
                                             pixel_clip=(screen_clip or (0, 0, *output_size)) if native else None)
        finally:
            if native is None:
                p.SDL_RenderSetScale(p.renderer, *scale)
                p.SDL_RenderSetViewport(p.renderer, byref(viewport))
                p.SDL_RenderSetClipRect(p.renderer, clip)

    @contextmanager
    def _sdl_blur_target(self, texture, render_scale, scale, viewport, clip):
        p = self.pico
        target = p.SDL_GetRenderTarget(p.renderer)
        try:
            if p.SDL_SetRenderTarget(p.renderer, texture) != 0:
                raise RuntimeError('모션 블러 대상 연결 실패')
            p.SDL_RenderSetScale(p.renderer, *render_scale)
            p.SDL_RenderSetViewport(p.renderer, byref(viewport))
            p.SDL_RenderSetClipRect(p.renderer, clip)
            yield
        finally:
            p.SDL_SetRenderTarget(p.renderer, target)
            p.SDL_RenderSetScale(p.renderer, *scale)
            p.SDL_RenderSetViewport(p.renderer, byref(viewport))
            p.SDL_RenderSetClipRect(p.renderer, clip)

    def prepare_compute_particles(self, system, *, profiling=False):
        if self.compute_particles is not None and self.compute_particles.system is system:
            if profiling:
                self.compute_particles.profiling = True
            return self.compute_particles
        import ctypes as ct
        from ferrial_drive.diagnostics.gpu_profile import bind_gl
        from ferrial_drive.rendering.canvas import renderer_info
        if renderer_info(self.pico).name != 'opengl':
            raise RuntimeError('Compute 파티클은 OpenGL 4.3 이상이 필요하다.')
        query = bind_gl(self.pico, 'glGetString', ct.c_char_p, [ct.c_uint])
        version = query(0x1F02).decode().split()[0].split('.')
        if not all(v.isdigit() for v in version[:2]) or tuple(map(int, version[:2])) < (4, 3):
            raise RuntimeError('Compute 파티클은 OpenGL 4.3 이상이 필요하다.')
        if self.compute_particles is not None and self.compute_particles.system is not system:
            self.compute_particles.close()
            self.compute_particles = None
        if self.compute_particles is None:
            from ferrial_drive.rendering.compute_particles import ComputeParticles
            self.compute_particles = ComputeParticles(self.pico, system, profiling=profiling)
        return self.compute_particles

    @batch_barrier
    def draw_compute_particles(self, system, settings, color, core_color, opacity):
        backend = self.prepare_compute_particles(system)
        scale, _, _, _ = self.draw_transform()
        backend.render(settings, tuple(v / 255 for v in self.rgba(color, opacity)),
                       tuple(v / 255 for v in self.rgba(core_color, opacity)), scale)

    @batch_barrier
    def draw_instanced_particles(self, trails, settings, color, core_color, opacity):
        from ferrial_drive.rendering.canvas import renderer_info
        if settings.get("renderer") != "instanced" or renderer_info(self.pico).name != "opengl":
            return False
        if self.particle_instancing_supported is None:
            import ctypes as ct
            from ferrial_drive.diagnostics.gpu_profile import bind_gl
            query = bind_gl(self.pico, "glGetString", ct.c_char_p, [ct.c_uint])
            version = query(0x1F02).decode().split()[0].split(".")
            self.particle_instancing_supported = (len(version) >= 2 and all(v.isdigit() for v in version[:2])
                                                  and tuple(map(int, version[:2])) >= (3, 3))
        if not self.particle_instancing_supported:
            return False
        if not trails:
            if self.particle_instances is not None:
                self.particle_instances.slots.clear()
            return True
        if self.particle_instances is None:
            from ferrial_drive.rendering.instanced_particles import InstancedParticles
            self.particle_instances = InstancedParticles(self.pico)
        scale, _, _, _ = self.draw_transform()
        base = tuple(value / 255 for value in self.rgba(color, opacity))
        core = tuple(value / 255 for value in self.rgba(core_color, opacity))
        self.particle_instances.render(trails, settings, base, core, scale)
        return True

    @batch_barrier
    def particle_quads(self, quads):
        """공용 오브/Trail 텍스처 하나로 모든 파티클의 사각형을 한 번에 그린다."""
        if not quads:
            return
        p = self.pico
        from .particle_texture import ATLAS_SIZE, CELL_SIZE, build_particle_atlas
        if self.particle_texture is None:
            width, height = ATLAS_SIZE
            surface = p.SDL_CreateRGBSurfaceWithFormat(0, width, height, 32, p.SDL_PIXELFORMAT_RGBA32)
            if not surface:
                raise RuntimeError("파티클 아틀라스 surface 생성 실패")
            try:
                pixels = build_particle_atlas()
                if p.SDL_LockSurface(surface) != 0:
                    raise RuntimeError("파티클 아틀라스 surface 잠금 실패")
                try:
                    for row in range(height):
                        memmove(surface.contents.pixels + row * surface.contents.pitch,
                                pixels[row * width * 4:(row + 1) * width * 4], width * 4)
                finally:
                    p.SDL_UnlockSurface(surface)
                texture = p.SDL_CreateTextureFromSurface(p.renderer, surface)
            finally:
                p.SDL_FreeSurface(surface)
            if not texture:
                raise RuntimeError("파티클 아틀라스 GPU 업로드 실패")
            if (p.SDL_SetTextureBlendMode(texture, p.SDL_BLENDMODE_BLEND) != 0
                    or p.SDL_SetTextureScaleMode(texture, p.SDL_ScaleModeLinear) != 0):
                p.SDL_DestroyTexture(texture)
                raise RuntimeError("파티클 텍스처 필터 설정 실패")
            self.particle_texture = texture
        # SDL 구조체 객체를 꼭짓점마다 여러 개 만들지 않고 연속 버퍼에 채운다.
        data = bytearray(len(quads) * 4 * PARTICLE_VERTEX.size)
        vertices = (p.SDL_Vertex * (len(quads) * 4)).from_buffer(data)
        index_count = len(quads) * 6
        if self.particle_indices is None or len(self.particle_indices) < index_count:
            self.particle_indices = (c_int * index_count)(*(index * 4 + corner
                                      for index in range(len(quads)) for corner in (0, 1, 2, 0, 2, 3)))
        uv_regions = []
        for region in (0, 1):
            u0, u1 = (region * CELL_SIZE + 0.5) / ATLAS_SIZE[0], ((region + 1) * CELL_SIZE - 0.5) / ATLAS_SIZE[0]
            v0, v1 = 0.5 / CELL_SIZE, 1 - 0.5 / CELL_SIZE
            uv_regions.append(((u0, v0), (u1, v0), (u1, v1), (u0, v1)))
        for index, (points, colors, region) in enumerate(quads):
            # 셀 가장자리의 반 texel을 안쪽으로 옮겨 인접 셀 혼입을 막는다.
            for corner, (point, color, uv) in enumerate(zip(points, colors, uv_regions[region])):
                PARTICLE_VERTEX.pack_into(data, (index * 4 + corner) * PARTICLE_VERTEX.size, *point, *color, *uv)
        if p.SDL_RenderGeometry(p.renderer, self.particle_texture, vertices, len(vertices), self.particle_indices, index_count) != 0:
            raise RuntimeError("파티클 묶음 렌더 실패: " + p.SDL_GetError().decode("utf-8", errors="replace"))

    @batch_barrier
    def close(self):
        queue = getattr(self, 'batch_queue', None)
        if queue is not None:
            queue.close()
        if self.compute_particles is not None:
            self.compute_particles.close()
            self.compute_particles = None
        if self.particle_instances is not None:
            self.particle_instances.close()
            self.particle_instances = None
        self.particle_indices = None
        if self.particle_texture:
            self.pico.SDL_DestroyTexture(self.particle_texture)
            self.particle_texture = None
        if self.motion_sampler is not None:
            self.motion_sampler.close()
            self.motion_sampler = None
        for texture in self.motion_textures.values():
            self.pico.SDL_DestroyTexture(texture)
        self.motion_textures.clear()
        self.motion_texture = None
        self.motion_size = None
        for texture, _, _, _ in self.neon_textures.values():
            self.pico.SDL_DestroyTexture(texture)
        self.neon_textures.clear()
        for texture in self.soft_line_textures.values():
            self.pico.SDL_DestroyTexture(texture)
        self.soft_line_textures.clear()
        for texture in self.grain_textures.values():
            self.pico.SDL_DestroyTexture(texture)
        self.grain_textures.clear()
        for texture in self.scanline_textures.values():
            self.pico.SDL_DestroyTexture(texture)
        self.scanline_textures.clear()
        for entry in self.filtered_textures.values():
            for texture in entry if isinstance(entry, tuple) else (entry,):
                self._release_panel_mask(texture)
        self.filtered_textures.clear()
        self.filtered_texture_bytes.clear()
        self.panel_atlas.close()
        self.mask_pool.close()
        self._filtered_geometry_cache.cache_clear()
        self.ink_bottoms.clear()
        super().close()

    def digit_ink_bottom(self, role):
        """글꼴의 빈 하단 여백을 제외한 숫자 기준선을 캐시한다."""
        if role not in self.ink_bottoms:
            ascent = self.text_ascent(role)
            bottoms = []
            for digit in "0123456789":
                metrics = [c_int() for _ in range(5)]
                result = self.pico.TTF_GlyphMetrics(self.fonts[role].font, ord(digit),
                                                   *(byref(value) for value in metrics))
                if result != 0:
                    raise RuntimeError("숫자 기준선 측정 실패")
                bottoms.append(ascent - metrics[2].value)
            self.ink_bottoms[role] = min(self.text_size("0", role)[1], max(bottoms))
        return self.ink_bottoms[role]

    @contextmanager
    def translated(self, dx, dy):
        self.flush_batch()
        p = self.pico
        native = getattr(p, "fdrive_native_gl", None)
        if native is not None:
            viewport = native.viewport()
            x, y, width, height = viewport
            scale = native.state.scale
            with self._native_canvas_scope(native, scale, (x + round(dx), y + round(dy), width, height),
                                           scale, viewport):
                yield
            return
        viewport = p.SDL_Rect()
        p.SDL_RenderGetViewport(p.renderer, byref(viewport))
        target = p.SDL_Rect(viewport.x + round(dx), viewport.y + round(dy), viewport.w, viewport.h)
        try:
            p.SDL_RenderSetViewport(p.renderer, byref(target))
            yield
        finally:
            try:
                self.flush_batch()
            finally:
                p.SDL_RenderSetViewport(p.renderer, byref(viewport))

    @contextmanager
    def scaled(self, amount, anchor):
        """HUD 묶음의 앵커를 유지하며 크기만 조절하고 SDL 상태를 복원한다."""
        if not isfinite(amount) or amount <= 0:
            raise ValueError("HUD 크기 배율은 양수여야 한다.")
        p = self.pico
        native = getattr(p, "fdrive_native_gl", None)
        if native is not None:
            sx, sy = (c_float(value).value for value in native.state.scale)
            if amount == 1 and sx == sy == 1:
                yield
                return
            viewport = native.viewport()
            x, y, width, height = viewport
            offset_x = round((x + (1 - amount) * anchor[0]) / amount)
            offset_y = round((y + (1 - amount) * anchor[1]) / amount)
            self.flush_batch()
            with self._native_canvas_scope(native, (sx * amount, sy * amount),
                                           (offset_x, offset_y, width, height), (sx, sy), viewport):
                yield
            return
        sx, sy = c_float(), c_float()
        p.SDL_RenderGetScale(p.renderer, byref(sx), byref(sy))
        # 분수 배율에서는 viewport의 정수 왕복이 기존 클립 위치에 영향을 줄 수 있다.
        if amount == 1 and sx.value == sy.value == 1:
            yield
            return
        self.flush_batch()
        viewport = p.SDL_Rect()
        p.SDL_RenderGetViewport(p.renderer, byref(viewport))
        # SDL의 viewport 원점도 배율을 받으므로 보상값은 새 배율로 나눈다.
        offset_x = round((viewport.x + (1 - amount) * anchor[0]) / amount)
        offset_y = round((viewport.y + (1 - amount) * anchor[1]) / amount)
        target = p.SDL_Rect(offset_x, offset_y, viewport.w, viewport.h)
        try:
            p.SDL_RenderSetScale(p.renderer, sx.value * amount, sy.value * amount)
            p.SDL_RenderSetViewport(p.renderer, byref(target))
            yield
        finally:
            try:
                self.flush_batch()
            finally:
                p.SDL_RenderSetScale(p.renderer, sx.value, sy.value)
                p.SDL_RenderSetViewport(p.renderer, byref(viewport))

    @contextmanager
    def _native_canvas_scope(self, native, scale, viewport, previous_scale, previous_viewport):
        try:
            native.set_canvas_transform(scale, viewport)
            yield
        finally:
            try:
                self.flush_batch()
            finally:
                native.set_canvas_transform(previous_scale, previous_viewport)

    def filled_triangle(self, first, second, third, color, opacity=1):
        """축소 후에도 면 사이 틈이 생기지 않게 SDL의 삼각형 채움을 사용한다."""
        if opacity <= 0:
            return
        self._geometry_polygon((first, second, third), self.rgba(color, opacity))

    def filled_quad(self, points, color, opacity=1):
        """두 삼각형의 합성 순서를 유지하며 색을 한 번만 변환한다."""
        if opacity <= 0:
            return
        if self.batch_queue.active:
            self.batch_queue.solid_quad(points, self.rgba(color, opacity))
        else:
            first, second, third, fourth = points
            self.filled_triangle(first, second, third, color, opacity)
            self.filled_triangle(first, third, fourth, color, opacity)

    def counter_font_metrics(self, role):
        """같은 글꼴의 숫자 폭과 기준선을 패널 조사와 실제 그리기에서 공유한다."""
        metrics = self.counter_metrics.get(role)
        if metrics is None:
            digit_width = max(self.text_size(str(digit), role)[0] for digit in range(10))
            height = self.text_size("0", role)[1]
            comma_width = self.text_size(",", role)[0]
            metrics = digit_width, comma_width, height, self.digit_ink_bottom(role)
            self.counter_metrics[role] = metrics
        return metrics

    def radar_geometry(self, x, y, radius, thickness, color, opacity, arrows):
        """원형 띠와 적 표식을 하나의 SDL 메시로 제출한다."""
        vertices, faces = [], []
        if opacity > 0 and radius > 0 and thickness > 0:
            rgba = self.rgba(color, opacity)
            inner, outer = max(0, radius - thickness / 2), radius + thickness / 2
            vertices.extend((x + dx * edge, y + dy * edge, rgba)
                            for dx, dy in RADAR_CIRCLE for edge in (inner, outer))
            faces.extend(RADAR_RING_INDICES)
        for triangle, arrow_opacity in arrows:
            if arrow_opacity <= 0:
                continue
            first = len(vertices)
            rgba = self.rgba(color, arrow_opacity)
            vertices.extend((px, py, rgba) for px, py in triangle)
            faces.extend((first, first + 1, first + 2))
        if vertices:
            self.batch_queue.colored_mesh(vertices, faces)

    def warped_text(self, text, x, y, role, color, project, opacity=1, *,
                    scale_x=1, scale_y=1, clip_rect=None, bold=False):
        """평면에서 글자를 자른 뒤 투영해 회전 카운터의 경계를 유지한다."""
        if not text or opacity <= 0 or scale_x <= 0 or scale_y <= 0:
            return
        atlas = self._atlas_for_role(role)
        atlas_rect = self._atlas_text(text, role, color, bold, atlas=atlas)
        if atlas_rect is None:
            texture, width, height = self._text_texture(text, role, color, bold=bold)
        else:
            width, height = atlas_rect[2:]
        draw_width, draw_height = width * scale_x, height * scale_y
        cached_geometry = getattr(type(project), "text_geometry", None)
        if cached_geometry is not None:
            clip = ((clip_rect.x, clip_rect.y, clip_rect.width, clip_rect.height)
                    if clip_rect is not None else None)
            geometry = cached_geometry(project, x, y, draw_width, draw_height, clip)
            if geometry is None:
                return
            points, uv = geometry
        else:
            left, top, right, bottom = x, y, x + draw_width, y + draw_height
            if clip_rect is not None:
                left, top = max(left, clip_rect.x), max(top, clip_rect.y)
                right = min(right, clip_rect.x + clip_rect.width)
                bottom = min(bottom, clip_rect.y + clip_rect.height)
            if right <= left or bottom <= top:
                return
            points = (project(left, top), project(right, top), project(right, bottom), project(left, bottom))
            u0, v0 = (left - x) / draw_width, (top - y) / draw_height
            u1, v1 = (right - x) / draw_width, (bottom - y) / draw_height
            uv = ((u0, v0), (u1, v0), (u1, v1), (u0, v1))
        rgba = self.rgba(color if self.mask_tint_cache else "#FFFFFF", opacity)
        if atlas_rect is not None:
            self._submit_atlas_text(atlas_rect, points, uv, rgba, atlas=atlas)
            return
        self.flush_batch()
        self.pico.SDL_SetTextureColorMod(texture, 255, 255, 255)
        self.pico.SDL_SetTextureAlphaMod(texture, 255)
        self.pico.SDL_SetTextureScaleMode(texture, self.pico.SDL_ScaleModeLinear)
        self._geometry_polygon(points, rgba, texture=texture, uv=uv)
