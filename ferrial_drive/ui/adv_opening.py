"""ADV 도입부의 배경과 불티를 대화창 아래에 그린다."""

from ctypes import byref, c_char_p
from math import sin, tau
from random import Random

from ferrial_drive.animation import smooth_step
from ferrial_drive.assets.pico_opacity import shadow_opacity
from ferrial_drive.rendering.bicubic import acquire_sampler
from ferrial_drive.rendering.pico_interpolation import read_rgba_image


OPENING_FADE_SECONDS = 3.0
EMBER_COLORS = ("#F88A44", "#DA542B", "#FFC084")


class AdvOpeningBackground:
    def __init__(self, pico, path):
        self.pico = pico
        self.texture = None
        self.sampler = None
        rng = Random(380)
        self.embers = tuple(
            (rng.uniform(-.18, .97), rng.uniform(.58, 1.05), rng.random(), rng.uniform(2.1, 4.6),
             rng.uniform(.65, 1.65), rng.randrange(len(EMBER_COLORS)))
            for _ in range(74)
        )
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

    def draw(self, renderer, canvas_size, elapsed_seconds):
        opacity = smooth_step(elapsed_seconds / OPENING_FADE_SECONDS)
        if opacity <= 0:
            return
        width, height = canvas_size
        if self.texture:
            pico = self.pico
            image_width, image_height = self.size
            scale = max(width / image_width, height / image_height)
            target_width, target_height = round(image_width * scale), round(image_height * scale)
            target = pico.SDL_Rect((width - target_width) // 2, (height - target_height) // 2,
                                   target_width, target_height)
            with shadow_opacity(pico, self.texture, opacity):
                if self.sampler:
                    self.sampler.draw(self.texture, self.size, self.source, target)
                else:
                    pico.SDL_RenderCopy(pico.renderer, self.texture, byref(self.source), byref(target))
        for x, y, phase, lifetime_seconds, size, color_index in self.embers:
            travel = (phase + elapsed_seconds / lifetime_seconds) % 1
            flutter = sin(tau * (phase + travel * 1.6))
            head_x = width * (x + .36 * travel + .012 * flutter)
            head_y = height * (y - .56 * travel) + 10 * flutter
            alpha = opacity * smooth_step(travel / .10) * smooth_step((1 - travel) / .35)
            renderer.line(head_x - 7 * size, head_y + 5 * size, head_x, head_y,
                          EMBER_COLORS[color_index], .36 * alpha)
            renderer.filled_triangle((head_x - 1.8 * size, head_y), (head_x + size, head_y - 1.5 * size),
                                     (head_x + size, head_y + size), "#FFD7A0", .54 * alpha)
