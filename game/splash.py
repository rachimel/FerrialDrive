"""한국공학대학교와 제작자 이름을 표시하는 본편 시작 화면."""

from ctypes import byref, c_char_p, string_at
from math import cos, pi, sin, sqrt
from pathlib import Path
from time import perf_counter, sleep

from PIL import Image

from ferrial_drive.animation import ease_in_out_quint
from ferrial_drive.ui.components import Rect
from ferrial_drive.ui.loading import LoadingCancelled
from ferrial_drive.ui.pico_renderer import PicoRenderer

from .splash_blur import SplashBlur
from .title_intro import PRESS_SECONDS, TRANSITION_SECONDS, open_amount
from .title_transition import draw_glow_line


DATA = Path(__file__).resolve().parents[1] / "data"
# 공식 벡터의 한·영문 가로 시그니처에서 만든 투명 PNG.
# https://www.tukorea.ac.kr/sites/tukorea/files/UI/signature.ai
LOGO = DATA / "runtime/images/ui/tukorea_white_hd.png"
FONT = DATA / "fonts/SUITE-otf/SUITE-Regular.otf"
LIGHT_FONT = FONT.with_name("SUITE-Light.otf")
LOGO_HOLD_SECONDS = 0.15
SLIDE_SECONDS = 0.50
CROSS_FADE_START_SECONDS = 0.18
CROSS_FADE_SECONDS = 0.07
TURN_START_SECONDS = 0.26
# 제작자 이름은 글자별 시차를 두고 아래에서 올라온다. 마지막 글자는 약 1.01초에 도착한다.
NAME_RISE_START_SECONDS = 0.30
NAME_RISE_STAGGER_SECONDS = 0.045
NAME_RISE_SECONDS = 0.40
NAME_RISE_PIXELS = 42
# 흐림 반경은 960×540 기준 px다. 방향 블러의 번짐 길이는 반경에 이 배율을 곱한다.
BLUR_LENGTH_RATIO = 3.5
# 시그니처는 초점이 나가면서 커지고 사라진다.
SIGNATURE_OUT_START_SECONDS = 1.45
SIGNATURE_OUT_SECONDS = 0.55
SIGNATURE_BLUR_PIXELS = 16
SIGNATURE_SOFTEN_PIXELS = 3
SIGNATURE_ZOOM = 0.07
# 문구는 시그니처가 사라지기 직전에 흐린 상태로 나타나 초점이 맞는다.
PROJECT_START_SECONDS = 1.88
# 문구가 보이는 시간. 마지막 구간에서 중앙선으로 눌린다.
PROJECT_SECONDS = 1.43
PROJECT_APPEAR_SECONDS = 0.30
PROJECT_FOCUS_SECONDS = 0.52
PROJECT_BLUR_PIXELS = 10
PROJECT_ZOOM = 0.04
# 눌리는 동안의 세로 번짐(960×540 기준 px)과, 열리는 속도를 번짐 길이로 바꾸는 노출 시간.
PRESS_BLUR_PIXELS = 22
OPENING_SHUTTER_SECONDS = 0.07
OPENING_SPEED_SAMPLE_SECONDS = 0.012
GLYPH_RISE_STAGGER_SECONDS = 0.017
GLYPH_RISE_SECONDS = 0.44
GLYPH_RISE_PIXELS = 30
# 밑줄은 문구와 함께 나타나 길어지기만 한다. 눌리는 동안 중앙으로 올라와 화면 폭의 중앙선이 된다.
UNDERLINE_OFFSET_PIXELS = 28
UNDERLINE_SPREAD_SECONDS = 0.60
UNDERLINE_MARGIN_PIXELS = 34
UNDERLINE_APPEAR_SECONDS = 0.12
UNDERLINE_DIM_START_SECONDS = 0.30
UNDERLINE_DIM_SECONDS = 0.50
UNDERLINE_FADE_PIXELS = 110
TITLE_TRANSITION_START_SECONDS = PROJECT_START_SECONDS + PROJECT_SECONDS
# 타이틀이 다 열리면 본편 루프가 같은 시간축을 이어받는다.
TOTAL_SECONDS = TITLE_TRANSITION_START_SECONDS + TRANSITION_SECONDS
PROJECT_LABEL = "2D Game Programming PROJECT"
CREATOR_NAME = "Rachimel"
# 960×540 캡처에서 측정한 기존 좌우 빈칸 27px와 69px의 평균.
SIGNATURE_GAP = 48
CROSS_RADIUS = 13


def smooth(value):
    value = min(1.0, max(0.0, value))
    return value * value * (3 - 2 * value)


def span(seconds, start, duration):
    """start부터 duration 동안의 진행률(0~1)."""
    return min(1.0, max(0.0, (seconds - start) / duration))


def ease_out(value):
    return 1 - (1 - value) ** 3


class GameSplash:
    def __init__(self, pico, window_size, *, draw_title, blur_renderer=None):
        self.pico = pico
        self.draw_title = draw_title
        self.blur = SplashBlur(blur_renderer)
        self.width, self.height = window_size
        self.scale = min(self.width / 960, self.height / 540)
        self.renderer = PicoRenderer({"name": FONT, "project": LIGHT_FONT},
                                    {"name": max(1, round(34 * self.scale)),
                                     "project": max(1, round(24 * self.scale))})
        self.logo_texture = None
        self.project_width, self.project_height = self.renderer.text_size(PROJECT_LABEL, "project")
        self.project_glyphs = self._glyphs(PROJECT_LABEL, "project")
        self.name_glyphs = self._glyphs(CREATOR_NAME, "name")
        self.name_height = self.renderer.text_size(CREATOR_NAME, "name")[1]
        self.name_inset, self.name_width = self._ink_metrics(CREATOR_NAME)
        self.logo_inset = 0
        if LOGO.is_file():
            try:
                self._prepare_logo()
            except Exception:
                self.close()
                raise
        else:
            self.logo_inset, self.logo_width = self._ink_metrics("한국공학대학교")
        self.first_present = None
        self.last_elapsed = 0.0
        self.skip_requested = False

    def _glyphs(self, text, role):
        """공백을 뺀 (순번, 글자, 왼쪽 위치 px)."""
        glyphs = []
        for index, char in enumerate(text):
            if char != " ":
                right = self.renderer.text_size(text[:index + 1], role)[0]
                glyphs.append((index, char, right - self.renderer.text_size(char, role)[0]))
        return glyphs

    def _ink_metrics(self, text):
        """실제 글리프의 왼쪽 여백과 불투명 픽셀이 차지하는 폭을 구한다."""
        p = self.pico
        surface = self.renderer._text_surface(text, "name", "#FFFFFF", False, 0, 0)
        try:
            rgba = p.SDL_ConvertSurfaceFormat(surface, p.SDL_PIXELFORMAT_RGBA32, 0)
            if not rgba:
                raise RuntimeError("스플래시 글자 경계를 읽을 수 없다.")
            try:
                src = rgba.contents
                pixels = string_at(src.pixels, src.pitch * src.h)
                image = Image.frombytes("RGBA", (src.w, src.h), pixels, "raw", "RGBA", src.pitch)
                left, _, right, _ = image.getchannel("A").getbbox()
                return left, right - left
            finally:
                p.SDL_FreeSurface(rgba)
        finally:
            p.SDL_FreeSurface(surface)

    def _prepare_logo(self):
        p = self.pico
        with Image.open(LOGO) as source:
            self.logo_width = max(1, round(240 * self.scale))
            self.logo_height = max(1, round(self.logo_width * source.height / source.width))
            size = (self.logo_width, self.logo_height)
            alpha = source.getchannel("A").resize(size, Image.Resampling.LANCZOS)
        image = Image.new("RGBA", size, "white")
        image.putalpha(alpha)
        self.logo_texture = p.SDL_CreateTexture(p.renderer, p.SDL_PIXELFORMAT_RGBA32,
                                                p.SDL_TEXTUREACCESS_STATIC, *size)
        if not self.logo_texture:
            raise RuntimeError("스플래시 로고 텍스처를 만들 수 없다.")
        if (p.SDL_UpdateTexture(self.logo_texture, None, c_char_p(image.tobytes()), self.logo_width * 4)
                or p.SDL_SetTextureBlendMode(self.logo_texture, p.SDL_BLENDMODE_BLEND)):
            raise RuntimeError("스플래시 로고를 업로드할 수 없다.")

    def poll(self):
        event = self.pico.SDL_Event()
        while self.pico.SDL_PollEvent(byref(event)):
            if (event.type == self.pico.SDL_QUIT or
                    (event.type == self.pico.SDL_KEYDOWN and event.key.keysym.sym == self.pico.SDLK_F10)):
                raise LoadingCancelled()
            if ((event.type == self.pico.SDL_KEYDOWN and not event.key.repeat)
                    or event.type == self.pico.SDL_MOUSEBUTTONDOWN):
                self.skip_requested = True
            if (event.type == self.pico.SDL_WINDOWEVENT
                    and event.window.event == self.pico.SDL_WINDOWEVENT_SIZE_CHANGED):
                native = getattr(self.pico, "fdrive_native_gl", None)
                if native:
                    native.resize_window()

    def draw(self, elapsed_seconds):
        self.last_elapsed = elapsed_seconds
        transition = elapsed_seconds - TITLE_TRANSITION_START_SECONDS
        screen = Rect(0, 0, self.width, self.height)
        length = self._opening_blur_length(transition)
        if length > 0:
            # 번짐이 화면 밖을 읽는 가장자리에 이전 프레임이 남지 않게 먼저 지운다.
            self.renderer.clear("#000000")
        with self.blur.vertical(screen, length):
            if transition >= 0:
                self.draw_title(transition)
            else:
                self._draw_before_title(elapsed_seconds, transition)

    def _opening_blur_length(self, transition):
        """문구가 눌리는 동안과 화면이 열리는 속도에 맞춘 세로 번짐 길이(px)."""
        if transition < 0:
            return PRESS_BLUR_PIXELS * self.scale * sin(pi * span(transition, -PRESS_SECONDS, PRESS_SECONDS))
        half = OPENING_SPEED_SAMPLE_SECONDS
        speed = (open_amount(transition + half) - open_amount(transition - half)) / (2 * half)
        return speed * self.height / 2 * OPENING_SHUTTER_SECONDS

    def _draw_before_title(self, elapsed_seconds, transition):
        self.renderer.clear("#000000")
        if elapsed_seconds < SIGNATURE_OUT_START_SECONDS + SIGNATURE_OUT_SECONDS:
            self._draw_leaving_signature(elapsed_seconds)
        if elapsed_seconds >= PROJECT_START_SECONDS:
            self._draw_project(elapsed_seconds - PROJECT_START_SECONDS, transition)

    def _draw_leaving_signature(self, elapsed_seconds):
        s = self.scale
        cx, cy = self.width / 2, self.height / 2
        # 조합의 바깥 경계가 화면 중심을 기준으로 대칭이 되도록 기호를 배치한다.
        # 기호의 중심 픽셀도 한 칸을 차지한다.
        final_cross_x = round(cx + (self.logo_width - self.name_width - 1) / 2)
        leave = span(elapsed_seconds, SIGNATURE_OUT_START_SECONDS, SIGNATURE_OUT_SECONDS)
        radius = SIGNATURE_BLUR_PIXELS * leave ** 3 + SIGNATURE_SOFTEN_PIXELS * leave
        bounds = Rect(cx - 300 * s, cy - 50 * s, 600 * s, 100 * s)
        with self.blur.soft(bounds, radius * BLUR_LENGTH_RATIO * s):
            self._draw_signature(elapsed_seconds, final_cross_x, 1 - smooth(leave),
                                 1 + SIGNATURE_ZOOM * leave)

    def _draw_project(self, elapsed, transition):
        r, s = self.renderer, self.scale
        cx, cy = self.width / 2, self.height / 2
        press = min(1.0, max(0.0, 1 + transition / PRESS_SECONDS)) ** 3
        squeeze = 1 - .97 * press
        focus = ease_out(span(elapsed, 0, PROJECT_FOCUS_SECONDS))
        zoom = 1 - PROJECT_ZOOM * (1 - focus)
        opacity = min(1.0, -transition / .05) * smooth(elapsed / PROJECT_APPEAR_SECONDS)
        tracking = (2 + 9 * ease_in_out_quint(elapsed / PROJECT_SECONDS)) * s
        total_width = self.project_width + (len(PROJECT_LABEL) - 1) * tracking
        left = cx - total_width / 2

        def label():
            for order, (index, char, offset) in enumerate(self.project_glyphs):
                amount = ease_out(span(elapsed, order * GLYPH_RISE_STAGGER_SECONDS, GLYPH_RISE_SECONDS))
                if amount > 0:
                    top = cy - self.project_height * squeeze * zoom / 2 + (1 - amount) * GLYPH_RISE_PIXELS * s
                    r.text(char, cx + (left + offset + index * tracking - cx) * zoom, top,
                           "project", "#FFFFFF", opacity * min(1.0, amount * 1.5),
                           scale_x=zoom, scale_y=squeeze * zoom)

        bounds = Rect(left - 20 * s, cy - 30 * s, total_width + 40 * s, 60 * s)
        with self.blur.soft(bounds, PROJECT_BLUR_PIXELS * (1 - focus) * BLUR_LENGTH_RATIO * s):
            if elapsed >= (len(self.project_glyphs) - 1) * GLYPH_RISE_STAGGER_SECONDS + GLYPH_RISE_SECONDS:
                label()
            else:
                # 글자는 밑줄 쪽에서 올라온다.
                with r.clip(Rect(0, cy - 19 * s, self.width, 36 * s)):
                    label()
        self._draw_underline(elapsed, total_width, press)

    def _draw_underline(self, elapsed, total_width, press):
        """밑줄은 짧아지거나 끊기지 않는다. press가 1이면 타이틀이 열리기 시작하는 중앙선과 같다."""
        r, s = self.renderer, self.scale
        cx, cy = self.width / 2, self.height / 2
        full = total_width / 2 + UNDERLINE_MARGIN_PIXELS * s
        reach = full * ease_out(span(elapsed, 0, UNDERLINE_SPREAD_SECONDS))
        reach += (cx - reach) * press
        opacity = span(elapsed, 0, UNDERLINE_APPEAR_SECONDS)
        opacity *= .9 - .3 * span(elapsed, UNDERLINE_DIM_START_SECONDS, UNDERLINE_DIM_SECONDS)
        opacity += (1 - opacity) * press
        if reach > 0 and opacity > 0:
            draw_glow_line(r, self.height, cx - reach, cx + reach,
                           cy + UNDERLINE_OFFSET_PIXELS * s * (1 - press), opacity,
                           UNDERLINE_FADE_PIXELS * s * (1 - press))

    def _draw_signature(self, elapsed_seconds, final_cross_x, opacity, zoom=1.0):
        r, s = self.renderer, self.scale
        cx, cy = self.width / 2, self.height / 2
        slide = smooth(elapsed_seconds / SLIDE_SECONDS)
        thickness = max(1, round(2 * s))
        cross_half = round((CROSS_RADIUS * s + (thickness - 1) / 2) / sqrt(2))
        gap = round(SIGNATURE_GAP * s)
        cross_x = round(cx + slide * (final_cross_x - cx))
        start_left = cx - self.logo_width / 2
        end_left = final_cross_x - cross_half - gap - self.logo_width
        left = start_left + slide * (end_left - start_left)
        def zoomed(x, y):
            """화면 중앙을 기준으로 위치를 넓힌다."""
            return cx + (x - cx) * zoom, cy + (y - cy) * zoom

        if self.logo_texture:
            self.pico.SDL_SetTextureAlphaMod(self.logo_texture, round(255 * opacity))
            x, y = zoomed(left, cy - self.logo_height / 2)
            target = self.pico.SDL_Rect(round(x), round(y),
                                        round(self.logo_width * zoom), round(self.logo_height * zoom))
            self.pico.SDL_RenderCopy(self.pico.renderer, self.logo_texture, None, byref(target))
        else:
            r.text("한국공학대학교", *zoomed(left - self.logo_inset, cy - self.name_height / 2), "name", "#FFFFFF",
                   opacity, scale_x=zoom, scale_y=zoom)
        turn = smooth((elapsed_seconds - TURN_START_SECONDS) / (SLIDE_SECONDS - TURN_START_SECONDS))
        cross_opacity = smooth((elapsed_seconds - CROSS_FADE_START_SECONDS) / CROSS_FADE_SECONDS)
        start_name = cx - self.name_width / 2
        end_name = final_cross_x + cross_half + 1 + gap
        name_left = start_name + slide * (end_name - start_name) - self.name_inset
        self._draw_name(elapsed_seconds, zoomed(name_left, cy)[0], opacity, zoom)
        if cross_opacity == 0:
            return
        for angle in (turn * pi / 4, turn * pi / 4 + pi / 2):
            dx, dy = cos(angle), sin(angle)
            for i in range(thickness):
                offset = i - (thickness - 1) / 2
                x, y = cross_x - dy * offset, cy + dx * offset
                r.line(*zoomed(x - dx * CROSS_RADIUS * s, y - dy * CROSS_RADIUS * s),
                       *zoomed(x + dx * CROSS_RADIUS * s, y + dy * CROSS_RADIUS * s),
                       "#FFFFFF", cross_opacity * opacity)

    def _draw_name(self, elapsed_seconds, left, opacity, zoom):
        """확대는 이름이 모두 올라온 뒤의 퇴장 구간에만 적용된다."""
        r, s = self.renderer, self.scale
        cy = self.height / 2
        top = cy - self.name_height * zoom / 2
        last_start = NAME_RISE_START_SECONDS + (len(CREATOR_NAME) - 1) * NAME_RISE_STAGGER_SECONDS
        if elapsed_seconds >= last_start + NAME_RISE_SECONDS:
            r.text(CREATOR_NAME, left, top, "name", "#FFFFFF", opacity, scale_x=zoom, scale_y=zoom)
            return
        with r.clip(Rect(0, cy - 25 * s, self.width, 48 * s)):
            for index, char, offset in self.name_glyphs:
                start = NAME_RISE_START_SECONDS + index * NAME_RISE_STAGGER_SECONDS
                amount = ease_out(span(elapsed_seconds, start, NAME_RISE_SECONDS))
                r.text(char, left + offset, top + (1 - amount) * NAME_RISE_PIXELS * s, "name", "#FFFFFF",
                       opacity * min(1.0, amount * 1.6))

    def draw_last(self):
        self.draw(self.last_elapsed)

    def show(self, progress, label, *, before_present=None):
        self.poll()
        if self.first_present is None:
            self.draw(0)
            self.pico.SDL_RenderPresent(self.pico.renderer)
            self.first_present = perf_counter()
        if progress < 1:
            return
        self.blur.prepare()
        start = max(perf_counter(), self.first_present + LOGO_HOLD_SECONDS)
        # 로딩 중에 누른 입력으로는 건너뛰지 않는다.
        self.skip_requested = False
        while True:
            self.poll()
            elapsed = perf_counter() - start
            if self.skip_requested:
                # 타이틀 등장이 끝난 상태로 넘긴다.
                elapsed = TOTAL_SECONDS
                self.draw_title(None)
            else:
                self.draw(elapsed)
            done = elapsed >= TOTAL_SECONDS
            if done and before_present:
                before_present()
            self.pico.SDL_RenderPresent(self.pico.renderer)
            if done:
                return
            sleep(1 / 60)

    def close(self):
        if self.logo_texture:
            self.pico.SDL_DestroyTexture(self.logo_texture)
            self.logo_texture = None
        self.renderer.close()
