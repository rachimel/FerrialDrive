"""ADV 도입부의 배경과 불티를 대화창 아래에 그린다."""

from ctypes import byref, c_char_p

from ferrial_drive.animation import smooth_step
from ferrial_drive.assets.pico_opacity import shadow_opacity
from ferrial_drive.rendering.bicubic import acquire_sampler
from ferrial_drive.rendering.pico_interpolation import read_rgba_image
from ferrial_drive.ui.adv_fire import AdvFire


OPENING_FADE_SECONDS = 3.0


class AdvOpeningBackground:
    def __init__(self, pico, path, fire_regions=(), *, embers=True):
        self.pico = pico
        self.texture = None
        self.sampler = None
        self.fire = None
        if path is None or not path.is_file():
            if embers:
                self.fire = AdvFire(pico)
            return
        width, height, pixels = read_rgba_image(pico, path)
        self.size = width, height
        self.source = pico.SDL_Rect(0, 0, width, height)
        if embers:
            self.fire = AdvFire(pico, size=self.size, pixels=pixels, regions=fire_regions)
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

    def draw(self, renderer, canvas_size, elapsed_seconds):
        opacity = smooth_step(elapsed_seconds / OPENING_FADE_SECONDS)
        if opacity <= 0:
            return
        width, height = canvas_size
        pico = self.pico
        target = pico.SDL_Rect(0, 0, width, height)
        if self.texture:
            image_width, image_height = self.size
            scale = max(width / image_width, height / image_height)
            target_width, target_height = round(image_width * scale), round(image_height * scale)
            target = pico.SDL_Rect((width - target_width) // 2, (height - target_height) // 2,
                                   target_width, target_height)
            if self.fire is not None and self.fire.patches:
                self.fire.update_texture(self.texture, elapsed_seconds)
            with shadow_opacity(pico, self.texture, opacity):
                if self.sampler:
                    self.sampler.draw(self.texture, self.size, self.source, target)
                else:
                    pico.SDL_RenderCopy(pico.renderer, self.texture, byref(self.source), byref(target))
        if self.fire is not None:
            self.fire.draw_embers(renderer, target, elapsed_seconds, opacity)
