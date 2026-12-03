"""대시·부스트 중 월드 화면 가장자리를 어둡게 한다."""

from ctypes import c_char_p
from math import exp, hypot, isfinite

from ferrial_drive.animation import smooth_step


class MovementVignette:
    def __init__(self, settings=None):
        settings = settings or {}
        self.targets = {state: settings.get(f"{state}_opacity", default)
                        for state, default in (("run", .12), ("dash", .22), ("boost", .32))}
        self.attack_seconds = settings.get("attack_seconds", .08)
        self.release_seconds = settings.get("release_seconds", .16)
        if (any(not isfinite(value) or not 0 <= value <= 1 for value in self.targets.values())
                or not isfinite(self.attack_seconds) or self.attack_seconds <= 0
                or not isfinite(self.release_seconds) or self.release_seconds <= 0):
            raise ValueError("이동 비네팅 불투명도는 0~1, 전환 시간은 양수여야 한다.")
        self.texture = None
        self.pico = None
        self.opacity = 0.0
        # 카메라 펀치 같은 순간 연출이 더하는 불투명도. 소유자가 매 프레임 정한다.
        self.kick = 0.0

    def reset(self):
        self.opacity = self.kick = 0.0

    def update(self, delta_seconds, movement_state):
        if not isfinite(delta_seconds) or delta_seconds < 0:
            raise ValueError("비네팅 갱신 시간은 0 이상의 유한한 초 단위여야 한다.")
        target = self.targets.get(movement_state, 0.0)
        duration = self.attack_seconds if target > self.opacity else self.release_seconds
        self.opacity += (target - self.opacity) * (1 - exp(-delta_seconds / duration))

    def _prepare(self, pico):
        width, height = 160, 96
        pixels = bytearray(width * height * 4)
        for row in range(height):
            y = (row / (height - 1) - .5) * 2
            for column in range(width):
                x = (column / (width - 1) - .5) * 2
                radius = hypot(x, y)
                pixels[(row * width + column) * 4 + 3] = round(255 * smooth_step((radius - .45) / .85))
        texture = pico.SDL_CreateTexture(pico.renderer, pico.SDL_PIXELFORMAT_RGBA32,
                                         pico.SDL_TEXTUREACCESS_STATIC, width, height)
        if not texture:
            raise RuntimeError("이동 비네팅 텍스처 생성 실패")
        if (pico.SDL_UpdateTexture(texture, None, c_char_p(bytes(pixels)), width * 4)
                or pico.SDL_SetTextureBlendMode(texture, pico.SDL_BLENDMODE_BLEND)
                or pico.SDL_SetTextureScaleMode(texture, pico.SDL_ScaleModeLinear)):
            pico.SDL_DestroyTexture(texture)
            raise RuntimeError("이동 비네팅 텍스처 준비 실패")
        self.texture = texture
        self.pico = pico

    def draw(self, renderer):
        opacity = min(1., max(self.opacity, self.kick))
        if opacity < 1 / 255:
            return
        pico = renderer.pico
        if self.texture is None:
            self._prepare(pico)
        renderer.flush_batch()
        pico.SDL_SetTextureAlphaMod(self.texture, round(255 * opacity))
        pico.SDL_RenderCopy(pico.renderer, self.texture, None, None)

    def close(self):
        if self.texture is not None:
            self.pico.SDL_DestroyTexture(self.texture)
            self.texture = None
            self.pico = None
