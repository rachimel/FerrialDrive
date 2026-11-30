"""ADV의 정적 배경을 대화창 아래에 그린다."""

from ctypes import byref, c_char_p

from ferrial_drive.animation import smooth_step
from ferrial_drive.assets.pico_opacity import shadow_opacity
from ferrial_drive.rendering.bicubic import acquire_sampler
from ferrial_drive.rendering.pico_interpolation import read_rgba_image


OPENING_FADE_SECONDS = 3.0


class AdvOpeningBackground:
    def __init__(self, pico, path):
        self.pico = pico
        self.texture = None
        self.sampler = None
        if path is None or not path.is_file():
            return
        width, height, pixels = read_rgba_image(pico, path)
        self.size = width, height
        self.source = pico.SDL_Rect(0, 0, width, height)
        self.texture = pico.SDL_CreateTexture(pico.renderer, pico.SDL_PIXELFORMAT_RGBA32,
                                              pico.SDL_TEXTUREACCESS_STATIC, width, height)
        if not self.texture:
            raise RuntimeError("ADV 배경 텍스처 생성 실패")
        try:
            self.sampler = acquire_sampler(pico)
            scale_mode = pico.SDL_ScaleModeNearest if self.sampler else pico.SDL_ScaleModeLinear
            if (pico.SDL_UpdateTexture(self.texture, None, c_char_p(pixels), width * 4)
                    or pico.SDL_SetTextureBlendMode(self.texture, pico.SDL_BLENDMODE_BLEND)
                    or pico.SDL_SetTextureScaleMode(self.texture, scale_mode)):
                raise RuntimeError("ADV 배경 텍스처 준비 실패")
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.texture:
            self.pico.SDL_DestroyTexture(self.texture)
            self.texture = None
        if self.sampler:
            self.sampler.release()
            self.sampler = None

    def _cover(self, canvas_size):
        """비율을 유지해 화면을 채우는 대상 사각형."""
        width, height = canvas_size
        image_width, image_height = self.size
        scale = max(width / image_width, height / image_height)
        target_width, target_height = round(image_width * scale), round(image_height * scale)
        return self.pico.SDL_Rect((width - target_width) // 2, (height - target_height) // 2,
                                  target_width, target_height)

    def draw_into(self, target, source=None, opacity=1.0):
        """원본의 source 영역(기본 전체)을 화면의 target 영역에 그린다."""
        if not self.texture:
            return
        pico = self.pico
        source = source or self.source
        with shadow_opacity(pico, self.texture, opacity):
            if self.sampler:
                self.sampler.draw(self.texture, self.size, source, target)
            else:
                pico.SDL_RenderCopy(pico.renderer, self.texture, byref(source), byref(target))

    def draw_strip(self, canvas_size, top, height, offset_x, opacity):
        """화면의 가로 띠 한 줄을 옆으로 밀어 다시 그린다."""
        if not self.texture:
            return
        cover = self._cover(canvas_size)
        image_width, image_height = self.size
        ratio = image_height / cover.h
        source_top = max(0, min(image_height - 1, round((top - cover.y) * ratio)))
        source_height = max(1, min(image_height - source_top, round(height * ratio)))
        source = self.pico.SDL_Rect(0, source_top, image_width, source_height)
        self.draw_into(self.pico.SDL_Rect(cover.x + offset_x, top, cover.w, height), source, opacity)

    def draw(self, renderer, canvas_size, elapsed_seconds):
        opacity = smooth_step(elapsed_seconds / OPENING_FADE_SECONDS)
        if opacity <= 0 or not self.texture:
            return
        self.draw_into(self._cover(canvas_size), opacity=opacity)
