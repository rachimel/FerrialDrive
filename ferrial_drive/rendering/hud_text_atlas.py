"""HUD 글자 표면을 공통 텍스처에 배치한다."""

from collections import OrderedDict
from ctypes import byref, c_char_p, string_at


TEXT_MASK_CACHE_BYTES = 512 * 1024


class HudTextAtlas:
    """같은 배치에 단색 도형이 필요하면 마지막 행의 텍셀을 예약한다."""
    def __init__(self, pico, flush, size=1024, *, solid_texel=False):
        self.pico, self.flush, self.size = pico, flush, size
        self.content_height = size - int(solid_texel)
        self.texture = None
        self.entries = {}
        self.masks = OrderedDict()
        self.mask_bytes = 0
        self.mask_hits = 0
        self.x = self.y = self.row_height = 0
        self.hits = self.uploads = self.resets = 0

    def get(self, key, render_surface, *render_args):
        rect = self.entries.get(key)
        if rect is not None:
            self.hits += 1
            return rect
        mask = self.masks.get(key)
        if mask is not None:
            self.mask_hits += 1
            self.masks.move_to_end(key)
        else:
            surface = render_surface(*render_args)
            try:
                width, height = surface.contents.w, surface.contents.h
                if min(width, height) < 1 or width + 2 > self.size or height + 2 > self.content_height:
                    return None
                packed = self._padded_pixels(surface, width, height)
            finally:
                self.pico.SDL_FreeSurface(surface)
            mask = width, height, packed
            if len(packed) <= TEXT_MASK_CACHE_BYTES:
                while self.mask_bytes + len(packed) > TEXT_MASK_CACHE_BYTES:
                    _, (_, _, removed) = self.masks.popitem(last=False)
                    self.mask_bytes -= len(removed)
                self.masks[key] = mask
                self.mask_bytes += len(packed)
        width, height, packed = mask
        if self.texture is None:
            self._allocate()
        span, rows = width + 2, height + 2
        if self.x + span > self.size:
            self.x, self.y, self.row_height = 0, self.y + self.row_height, 0
        if self.y + rows > self.content_height:
            self.flush()
            self.entries.clear()
            self.x = self.y = self.row_height = 0
            self.resets += 1
        self._upload(span, rows, packed)
        rect = self.x + 1, self.y + 1, width, height
        self.entries[key] = rect
        self.x += span
        self.row_height = max(self.row_height, rows)
        self.uploads += 1
        return rect

    def _upload(self, span, rows, packed):
        target = self.pico.SDL_Rect(self.x, self.y, span, rows)
        if self.pico.SDL_UpdateTexture(self.texture, byref(target), c_char_p(packed), span * 4):
            raise RuntimeError("HUD 텍스트 아틀라스 업로드 실패")

    def _allocate(self):
        p = self.pico
        texture = p.SDL_CreateTexture(p.renderer, p.SDL_PIXELFORMAT_RGBA32, p.SDL_TEXTUREACCESS_STATIC,
                                      self.size, self.size)
        if not texture:
            raise RuntimeError("HUD 텍스트 아틀라스 생성 실패")
        if (p.SDL_SetTextureBlendMode(texture, p.SDL_BLENDMODE_BLEND)
                or p.SDL_SetTextureScaleMode(texture, p.SDL_ScaleModeLinear)):
            p.SDL_DestroyTexture(texture)
            raise RuntimeError("HUD 텍스트 아틀라스 필터 설정 실패")
        if self.content_height < self.size:
            texel = p.SDL_Rect(0, self.content_height, 1, 1)
            if p.SDL_UpdateTexture(texture, byref(texel), c_char_p(b"\xff" * 4), 4):
                p.SDL_DestroyTexture(texture)
                raise RuntimeError("아틀라스 단색 텍셀 업로드 실패")
        self.texture = texture

    def solid_uv(self):
        if self.content_height == self.size:
            raise RuntimeError("단색 텍셀을 예약한 아틀라스가 필요하다.")
        if self.texture is None:
            self._allocate()
        return (0.5 / self.size, (self.content_height + 0.5) / self.size)

    def _padded_pixels(self, surface, width, height):
        p = self.pico
        same_format = surface.contents.format.contents.format == p.SDL_PIXELFORMAT_RGBA32
        rgba_surface = surface if same_format else p.SDL_ConvertSurfaceFormat(surface, p.SDL_PIXELFORMAT_RGBA32, 0)
        if not rgba_surface:
            raise RuntimeError("HUD 텍스트 표면 변환 실패")
        try:
            pixels = rgba_surface.contents
            stride = pixels.pitch
            width_bytes = width * 4
            source = string_at(pixels.pixels, stride * (height - 1) + width_bytes)
            rows = []
            for start in range(0, stride * height, stride):
                row = source[start:start + width_bytes]
                rows.append(row[:4] + row + row[-4:])
            return b"".join((rows[0], *rows, rows[-1]))
        finally:
            if not same_format:
                p.SDL_FreeSurface(rgba_surface)

    def close(self):
        if self.texture:
            self.pico.SDL_DestroyTexture(self.texture)
            self.texture = None
        self.entries.clear()
        self.masks.clear()
        self.mask_bytes = 0
        self.x = self.y = self.row_height = 0
