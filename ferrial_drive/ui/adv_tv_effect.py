"""ADV 뉴스 구간의 방송 화면 효과와 TV 끄기 전환을 그린다."""

from contextlib import contextmanager
from ctypes import c_char_p
from math import exp, sin, tau

from ferrial_drive.animation import smooth_step


TV_NEWS_EFFECT = "tv_news"

# 방송 화면: 눈에 부담이 없도록 밝기 변화는 작게 둔다.
SCANLINE_PERIOD_PIXELS = 4
SCANLINE_DARK_PIXELS = 2
SCANLINE_ALPHA = 38
FLICKER_MAX_ALPHA = 8
ROLL_BAND_PIXELS = 220
ROLL_BAND_ALPHA = 11
ROLL_PERIOD_SECONDS = 6.5
GLITCH_FIRST_SECONDS = 3.9
GLITCH_PERIOD_SECONDS = 4.7
GLITCH_SECONDS = 0.14
# (화면 높이에 대한 시작 위치 비율, 높이 px, 가로 이동 px)
GLITCH_STRIPS = ((0.18, 22, 14), (0.43, 8, -9), (0.66, 36, 6))

# TV 끄기: 화면 접기 → 가로선 수축 → 암전 → 다음 배경 페이드인
OFF_COLLAPSE_SECONDS = 0.22
OFF_LINE_SECONDS = 0.20
OFF_BLACK_SECONDS = 0.25
OFF_REVEAL_SECONDS = 0.80
OFF_TOTAL_SECONDS = OFF_COLLAPSE_SECONDS + OFF_LINE_SECONDS + OFF_BLACK_SECONDS + OFF_REVEAL_SECONDS
OFF_LINE_PIXELS = 4
OFF_GLOW_MAX_ALPHA = 130
OFF_LINE_MAX_ALPHA = 220


def flicker_alpha(seconds):
    """느린 두 주기를 겹친 0~FLICKER_MAX_ALPHA의 어두워짐 값."""
    wave = 0.5 + 0.3 * sin(tau * 1.7 * seconds) + 0.2 * sin(tau * 2.9 * seconds + 1.3)
    return round(FLICKER_MAX_ALPHA * min(1.0, max(0.0, wave)))


def glitch_strength(seconds):
    """신호 끊김의 가로 이동 배율. 끊김 구간 밖에서는 0이다."""
    if seconds < GLITCH_FIRST_SECONDS:
        return 0.0
    index, phase = divmod(seconds - GLITCH_FIRST_SECONDS, GLITCH_PERIOD_SECONDS)
    if phase >= GLITCH_SECONDS:
        return 0.0
    direction = -1.0 if int(index) % 2 else 1.0
    return direction * (1.0 if phase < GLITCH_SECONDS / 2 else 0.5)


def power_off_state(seconds):
    """TV 끄기 시작 후 경과 시간(초)의 표시 값. 전환이 끝났으면 None."""
    if seconds >= OFF_TOTAL_SECONDS:
        return None
    if seconds < OFF_COLLAPSE_SECONDS:
        progress = (seconds / OFF_COLLAPSE_SECONDS) ** 2
        return {"phase": "collapse", "progress": progress}
    seconds -= OFF_COLLAPSE_SECONDS
    if seconds < OFF_LINE_SECONDS:
        return {"phase": "line", "progress": smooth_step(seconds / OFF_LINE_SECONDS)}
    seconds -= OFF_LINE_SECONDS
    if seconds < OFF_BLACK_SECONDS:
        return {"phase": "black", "progress": seconds / OFF_BLACK_SECONDS}
    return {"phase": "reveal", "progress": (seconds - OFF_BLACK_SECONDS) / OFF_REVEAL_SECONDS}


class AdvTvEffect:
    """주사선과 흐르는 밝은 띠 텍스처를 소유한다. 배경 이미지는 호출자가 소유한다."""

    def __init__(self, pico, canvas_height):
        self.pico = pico
        self.scanlines = None
        self.band = None
        try:
            scanlines = bytes(
                value
                for row in range(canvas_height)
                for value in (0, 0, 0, SCANLINE_ALPHA
                              if row % SCANLINE_PERIOD_PIXELS >= SCANLINE_PERIOD_PIXELS - SCANLINE_DARK_PIXELS else 0)
            )
            self.scanlines = self._column(scanlines, canvas_height, pico.SDL_ScaleModeNearest)
            half = (ROLL_BAND_PIXELS - 1) / 2
            band = bytes(
                value
                for row in range(ROLL_BAND_PIXELS)
                for value in (205, 220, 235,
                              round(ROLL_BAND_ALPHA * exp(-((row - half) / (half * 0.45)) ** 2)))
            )
            self.band = self._column(band, ROLL_BAND_PIXELS, pico.SDL_ScaleModeLinear)
        except BaseException:
            self.close()
            raise

    def _column(self, pixels, height, scale_mode):
        pico = self.pico
        texture = pico.SDL_CreateTexture(pico.renderer, pico.SDL_PIXELFORMAT_RGBA32,
                                         pico.SDL_TEXTUREACCESS_STATIC, 1, height)
        if not texture:
            raise RuntimeError("ADV TV 효과 텍스처 생성 실패")
        if (pico.SDL_UpdateTexture(texture, None, c_char_p(pixels), 4)
                or pico.SDL_SetTextureBlendMode(texture, pico.SDL_BLENDMODE_BLEND)
                or pico.SDL_SetTextureScaleMode(texture, scale_mode)):
            pico.SDL_DestroyTexture(texture)
            raise RuntimeError("ADV TV 효과 텍스처 설정 실패")
        return texture

    def close(self):
        for name in ("scanlines", "band"):
            texture = getattr(self, name)
            if texture:
                self.pico.SDL_DestroyTexture(texture)
                setattr(self, name, None)

    @contextmanager
    def _fill(self, color, alpha):
        pico = self.pico
        if pico.SDL_SetRenderDrawBlendMode(pico.renderer, pico.SDL_BLENDMODE_BLEND):
            raise RuntimeError("ADV TV 효과 블렌드 설정 실패")
        pico.SDL_SetRenderDrawColor(pico.renderer, *color, alpha)
        yield

    def _rect(self, color, alpha, x, y, width, height):
        pico = self.pico
        if alpha <= 0 or width <= 0 or height <= 0:
            return
        with self._fill(color, alpha):
            pico.SDL_RenderFillRect(pico.renderer, pico.SDL_Rect(x, y, width, height))

    def draw_broadcast(self, background, canvas_size, seconds, opacity):
        """이미 그린 배경 위에 방송 화면 효과를 얹는다. opacity는 배경 페이드와 맞춘다."""
        if opacity <= 0:
            return
        pico = self.pico
        width, height = canvas_size
        strength = glitch_strength(seconds)
        if strength:
            for top_ratio, strip_height, offset in GLITCH_STRIPS:
                background.draw_strip(canvas_size, round(height * top_ratio), strip_height,
                                      round(offset * strength), opacity)
        travel = height + ROLL_BAND_PIXELS
        band_y = round((seconds / ROLL_PERIOD_SECONDS % 1) * travel) - ROLL_BAND_PIXELS
        pico.SDL_SetTextureAlphaMod(self.band, round(255 * opacity))
        pico.SDL_RenderCopy(pico.renderer, self.band, None,
                            pico.SDL_Rect(0, band_y, width, ROLL_BAND_PIXELS))
        pico.SDL_SetTextureAlphaMod(self.scanlines, round(255 * opacity))
        pico.SDL_RenderCopy(pico.renderer, self.scanlines, None, pico.SDL_Rect(0, 0, width, height))
        self._rect((0, 0, 0), round(flicker_alpha(seconds) * opacity), 0, 0, width, height)

    def draw_power_off(self, background, canvas_size, state):
        """검은 화면 위에 접히는 화면과 가로선을 그린다. reveal 단계는 호출자가 처리한다."""
        width, height = canvas_size
        progress = state["progress"]
        if state["phase"] == "collapse":
            picture_height = max(OFF_LINE_PIXELS, round(height + (OFF_LINE_PIXELS - height) * progress))
            top = (height - picture_height) // 2
            background.draw_into(self.pico.SDL_Rect(0, top, width, picture_height))
            self._rect((226, 236, 255), round(OFF_GLOW_MAX_ALPHA * progress), 0, top, width, picture_height)
        elif state["phase"] == "line":
            line_width = round(width * (1 - progress))
            self._rect((226, 236, 255), round(OFF_LINE_MAX_ALPHA * (1 - progress ** 3)),
                       (width - line_width) // 2, (height - OFF_LINE_PIXELS) // 2, line_width, OFF_LINE_PIXELS)
