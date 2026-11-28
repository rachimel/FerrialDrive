"""생성된 HUD 마스크를 블렌드별 고정 크기 페이지로 복사한다."""

from ctypes import byref, c_float, c_int
from dataclasses import dataclass


@dataclass(frozen=True)
class PanelRegion:
    texture: object
    rect: object
    uv: tuple
    blend: int


class HudPanelAtlas:
    """사용 중인 슬롯은 보존하고 한도 밖의 입력은 개별 텍스처로 남긴다."""
    def __init__(self, pico, flush, *, size=1024):
        self.pico, self.flush, self.size = pico, flush, size
        self.pages = {}
        self.available = {}
        self.reuses = 0
        self.copies = self.fallbacks = 0
        self.packed_pixels = 0

    @property
    def storage_bytes(self):
        return len(self.pages) * self.size * self.size * 4

    def pack(self, texture, width, height, blend):
        p, size = self.pico, self.size
        if blend not in (p.SDL_BLENDMODE_BLEND, p.SDL_BLENDMODE_ADD):
            raise ValueError('패널 아틀라스는 일반 알파와 가산 합성만 지원한다.')
        if width + 2 > size or height + 2 > size:
            self.fallbacks += 1
            return None
        key = blend, width, height
        free = self.available.get(key)
        if free:
            region = free[-1]
            self._copy(texture, region.texture, region.rect.x, region.rect.y, width, height)
            free.pop()
            if not free:
                del self.available[key]
            self.copies += 1
            self.reuses += 1
            return region
        page = self.pages.get(blend)
        if page is None:
            self.flush()
            handle = p.SDL_CreateTexture(p.renderer, p.SDL_PIXELFORMAT_RGBA8888,
                                         p.SDL_TEXTUREACCESS_TARGET, size, size)
            if not handle:
                raise RuntimeError('패널 아틀라스 생성 실패')
            if (p.SDL_SetTextureBlendMode(handle, blend)
                    or p.SDL_SetTextureScaleMode(handle, p.SDL_ScaleModeLinear)):
                p.SDL_DestroyTexture(handle)
                raise RuntimeError('패널 아틀라스 상태 설정 실패')
            page = [handle, 0, 0, 0]
            self.pages[blend] = page
        handle, x, y, row_height = page
        if x + width + 2 > size:
            x, y, row_height = 0, y + row_height, 0
        if y + height + 2 > size:
            self.fallbacks += 1
            return None
        # 선형 보간이 이웃 타일을 읽지 않도록 가장자리 텍셀을 한 칸 복제한다.
        self._copy(texture, handle, x + 1, y + 1, width, height)
        page[1:] = [x + width + 2, y, max(row_height, height + 2)]
        self.copies += 1
        self.packed_pixels += (width + 2) * (height + 2)
        left, top, right, bottom = (x + 1) / size, (y + 1) / size, (x + 1 + width) / size, (y + 1 + height) / size
        return PanelRegion(handle, p.SDL_Rect(x + 1, y + 1, width, height),
                           ((left, top), (right, top), (right, bottom), (left, bottom)), blend)

    def release(self, region):
        """캐시에서 빠진 슬롯은 같은 크기의 새 마스크에만 재사용한다."""
        self.available.setdefault((region.blend, region.rect.w, region.rect.h), []).append(region)

    def _copy(self, source, destination, x, y, width, height):
        p = self.pico
        self.flush()
        target = p.SDL_GetRenderTarget(p.renderer)
        sx, sy, blend = c_float(), c_float(), c_int()
        viewport, clip = p.SDL_Rect(), p.SDL_Rect()
        p.SDL_RenderGetScale(p.renderer, byref(sx), byref(sy))
        p.SDL_RenderGetViewport(p.renderer, byref(viewport))
        clipped = p.SDL_RenderIsClipEnabled(p.renderer)
        p.SDL_RenderGetClipRect(p.renderer, byref(clip))
        p.SDL_GetTextureBlendMode(source, byref(blend))
        try:
            if p.SDL_SetRenderTarget(p.renderer, destination):
                raise RuntimeError('패널 아틀라스 타깃 설정 실패')
            p.SDL_RenderSetScale(p.renderer, 1, 1)
            p.SDL_RenderSetViewport(p.renderer, None)
            p.SDL_RenderSetClipRect(p.renderer, None)
            p.SDL_SetTextureBlendMode(source, p.SDL_BLENDMODE_NONE)
            p.SDL_SetTextureScaleMode(source, p.SDL_ScaleModeNearest)
            horizontal = ((0, 1, x - 1, 1), (0, width, x, width), (width - 1, 1, x + width, 1))
            vertical = ((0, 1, y - 1, 1), (0, height, y, height), (height - 1, 1, y + height, 1))
            for sy0, sh, dy, dh in vertical:
                for sx0, sw, dx, dw in horizontal:
                    src, dst = p.SDL_Rect(sx0, sy0, sw, sh), p.SDL_Rect(dx, dy, dw, dh)
                    if p.SDL_RenderCopy(p.renderer, source, byref(src), byref(dst)):
                        raise RuntimeError('패널 마스크 복사 실패')
        finally:
            p.SDL_SetTextureBlendMode(source, blend.value)
            p.SDL_SetTextureScaleMode(source, p.SDL_ScaleModeLinear)
            p.SDL_SetRenderTarget(p.renderer, target)
            p.SDL_RenderSetScale(p.renderer, sx.value, sy.value)
            p.SDL_RenderSetViewport(p.renderer, byref(viewport))
            p.SDL_RenderSetClipRect(p.renderer, byref(clip) if clipped else None)

    def close(self):
        self.flush()
        for texture, *_ in self.pages.values():
            self.pico.SDL_DestroyTexture(texture)
        self.pages.clear()
        self.available.clear()
