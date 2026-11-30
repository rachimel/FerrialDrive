"""본편 타이틀의 전술 지도·구름·안개·메뉴 음영·호버 파동을 그린다."""

from ctypes import c_char_p
from math import exp, hypot, sin, tau

from ferrial_drive.ui.components import Rect
from .splash import smooth
from .title_intro import DONE_SECONDS
from .title_map import TitleMap
from .title_ripple import ScanRipples
from .title_stage import TitleStage
from .title_transition import TitleEntrance
from .title_weather import TitleWeather

# 타이틀로 돌아올 때는 같은 등장을 빠르게 재생한다.
RETURN_INTRO_RATE = 2.4
# 파문이 시작하는 곳. 메뉴 버튼의 왼쪽 끝에서 글자 쪽으로 들어온 거리(px)다.
RIPPLE_ORIGIN_X = 110


class TitleBackground:
    def __init__(self):
        self.map = TitleMap()
        self.weather = TitleWeather()
        self.stage = TitleStage()
        self.elapsed = 0.0
        self.ripples = ScanRipples()
        self.hovered = None
        self.hover_glow = 0.0
        self.bar_pulse = 1.0
        self.bar_button = None
        self.shade = None
        self.intro = TitleEntrance()
        self.restart_intro()

    def restart_intro(self, rate=1.0):
        """배경 시간과 등장을 처음으로 되돌린다."""
        self.ripples.clear()
        self.elapsed = 0.0
        self.intro_rate = rate
        self.intro_skip_seconds = 0.0
        self.intro.seconds = 0.0

    def finish_intro(self):
        """배경의 흐름은 유지하고 등장만 완료 상태로 넘긴다."""
        self.intro_skip_seconds = DONE_SECONDS
        self.intro.seconds = DONE_SECONDS

    def advance_to(self, seconds):
        """스플래시가 타이틀을 여는 동안 같은 시간축을 진행한다."""
        self.update(max(0.0, seconds - self.elapsed), None)

    def update(self, dt, button):
        hovered = button.button_id if button else None
        self.ripples.update(dt)
        if hovered and hovered != self.hovered:
            self.ripples.spawn(button.rect.x + RIPPLE_ORIGIN_X, button.rect.y + button.rect.height / 2)
            self.bar_button = hovered
            self.bar_pulse = 0.0
        self.hovered = hovered
        glow_rate = 5 if hovered else 3
        self.hover_glow += (float(bool(hovered)) - self.hover_glow) * (1 - exp(-glow_rate * dt))
        self.bar_pulse = min(1, self.bar_pulse + dt / .40)
        self.elapsed += dt
        self.intro.seconds = min(DONE_SECONDS, self.elapsed * self.intro_rate + self.intro_skip_seconds)

    def _prepare_shade(self, p):
        # 정규화된 화면 좌표로 한 번 만들고 창 크기에 맞춰 선형 보간한다.
        width, height = 160, 96
        pixels = bytearray(width * height * 4)
        for row in range(height):
            y = row / (height - 1)
            for col in range(width):
                x = col / (width - 1)
                bar = .67 * (1 - smooth((x - .13) / .35))
                radius = hypot((x - .5) * 2, (y - .5) * 2)
                vignette = .44 * smooth((radius - .36) / 1.05)
                pixels[(row * width + col) * 4 + 3] = round(255 * (bar + (1 - bar) * vignette))
        texture = p.SDL_CreateTexture(p.renderer, p.SDL_PIXELFORMAT_RGBA32, p.SDL_TEXTUREACCESS_STATIC, width, height)
        if not texture:
            raise RuntimeError("타이틀 음영 텍스처 생성 실패")
        if (p.SDL_UpdateTexture(texture, None, c_char_p(bytes(pixels)), width * 4)
                or p.SDL_SetTextureBlendMode(texture, p.SDL_BLENDMODE_BLEND)
                or p.SDL_SetTextureScaleMode(texture, p.SDL_ScaleModeLinear)):
            p.SDL_DestroyTexture(texture)
            raise RuntimeError("타이틀 음영 텍스처 준비 실패")
        self.shade = texture

    def close(self, pico):
        """GPU 자원을 반환한다. 다시 그리면 필요한 것만 새로 만든다."""
        self.map.close(pico)
        self.weather.close(pico)
        if self.shade:
            pico.SDL_DestroyTexture(self.shade)
            self.shade = None

    def draw(self, view, width, height):
        r = view.renderer
        scan = view.style["panel_scanlines"]
        colors = view.config.colors
        r.clear("#050709")
        with view.draw_batch():
            self.map.draw(r, width, height, self.elapsed, self.intro.grid_zoom(),
                          wire=colors.get("title_block", "#8AC7DC"), glow=colors.get("title_spark", "#B5EBF4"),
                          block=colors.get("title_spark_soft", "#D8E0E7"), ripples=self.ripples)
            self.weather.draw(r, width, height, self.elapsed, soft=colors.get("title_spark_soft", "#D8E0E7"),
                              block=colors.get("title_block", "#8AC7DC"), hover=self.hover_glow)
            self.stage.draw_figure(r, width, height, self.elapsed,
                                   tint=colors.get("title_spark_soft", "#D8E0E7"))
            self.ripples.draw_rings(r, width, height, colors.get("title_spark", "#B5EBF4"))
            surface = ((0, 0), (width, 0), (width, height), (0, height))
            r.scanline_layer(surface, "#000000", .08, scan["spacing_pixels"], scan["thickness_pixels"], 0)
        if self.bar_pulse < 1:
            button = next((b for b in view.config.buttons["menu"] if b.button_id == self.bar_button), None)
            if button:
                box = button.rect
                y = box.y + box.height / 2
                reach = box.width * (0.12 + .96 * smooth(self.bar_pulse))
                strength = round(52 * sin(self.bar_pulse * tau / 2))
                left = box.x - box.height * .65
                top, bottom = y - box.height * .44, y + box.height * .44
                points = ((left, top), (left + reach, top), (left + reach, bottom), (left, bottom))
                color = (175, 199, 213, strength)
                clear = (*color[:3], 0)
                with view.draw_batch():
                    r._geometry_polygon(points, color, colors=(color, clear, clear, color))
                    r.scanline_layer(points, "#DBEAF1", strength / 360,
                                     scan["spacing_pixels"], scan["thickness_pixels"],
                                     round(self.bar_pulse * scan["spacing_pixels"]))
        p = r.pico
        if self.shade is None:
            self._prepare_shade(p)
        p.SDL_RenderCopy(p.renderer, self.shade, None, None)
