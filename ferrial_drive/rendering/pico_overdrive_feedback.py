"""월드와 HUD를 함께 흔들고 이전 합성 화면을 약하게 겹친다. CPU 픽셀 읽기는 없다."""

from contextlib import contextmanager
from ctypes import byref, c_int, c_ubyte


class PicoOverdriveFeedback:
    def __init__(self, renderer):
        self.renderer = renderer
        self.pico = renderer.pico
        self.textures = []
        self.size = None
        self.history_valid = False

    def prepare(self, size):
        if size == self.size:
            return
        self.close()
        p = self.pico
        try:
            for _ in range(2):
                texture = p.SDL_CreateTexture(p.renderer, p.SDL_PIXELFORMAT_RGBA8888,
                                              p.SDL_TEXTUREACCESS_TARGET, *size)
                if not texture:
                    raise RuntimeError("Overdrive 화면 대상 생성 실패")
                self.textures.append(texture)
                p.SDL_SetTextureScaleMode(texture, p.SDL_ScaleModeLinear)
                p.SDL_SetTextureBlendMode(texture, p.SDL_BLENDMODE_NONE)
        except BaseException:
            self.close()
            raise
        self.size = size

    @contextmanager
    def frame(self, feedback, *, enabled=True):
        if not enabled or not feedback.enabled or feedback.ratio <= 0:
            self.history_valid = False
            yield
            return
        r, p = self.renderer, self.pico
        r.flush_batch()
        scale, viewport_values, size, clipping = r.draw_transform()
        self.prepare(size)
        current, previous = self.textures
        target = p.SDL_GetRenderTarget(p.renderer)
        viewport = p.SDL_Rect(*viewport_values)
        clip = p.SDL_Rect(*clipping) if clipping is not None else None
        blend, rgba = c_int(), [c_ubyte() for _ in range(4)]
        p.SDL_GetRenderDrawBlendMode(p.renderer, byref(blend))
        p.SDL_GetRenderDrawColor(p.renderer, *(byref(v) for v in rgba))

        def restore_transform():
            p.SDL_RenderSetScale(p.renderer, *scale)
            p.SDL_RenderSetViewport(p.renderer, byref(viewport))
            p.SDL_RenderSetClipRect(p.renderer, byref(clip) if clip is not None else None)

        def native_transform():
            p.SDL_RenderSetScale(p.renderer, 1, 1)
            p.SDL_RenderSetViewport(p.renderer, None)
            p.SDL_RenderSetClipRect(p.renderer, None)

        completed = False
        try:
            if p.SDL_SetRenderTarget(p.renderer, current):
                raise RuntimeError("Overdrive 화면 대상 연결 실패")
            restore_transform()
            p.SDL_SetRenderDrawColor(p.renderer, 0, 0, 0, 255)
            p.SDL_RenderClear(p.renderer)
            yield
            r.flush_batch()
            native_transform()
            if self.history_valid and feedback.afterimage_opacity > 0:
                p.SDL_SetTextureBlendMode(previous, p.SDL_BLENDMODE_BLEND)
                p.SDL_SetTextureAlphaMod(previous, round(255 * feedback.history_opacity))
                # 미세 확대된 과거 화면을 겹쳐 정지 중에도 약한 번짐을 준다.
                pad = feedback.ratio * 1.5
                ghost = p.SDL_FRect(-pad, -pad, size[0] + 2 * pad, size[1] + 2 * pad)
                if p.SDL_RenderCopyF(p.renderer, previous, None, byref(ghost)):
                    raise RuntimeError("Overdrive 잔상 합성 실패")
            if p.SDL_SetRenderTarget(p.renderer, target):
                raise RuntimeError("Overdrive 출력 대상 복원 실패")
            native_transform()
            dx, dy = feedback.offset_pixels
            # 가장자리가 진동 중 비지 않도록 최대 진폭만큼 함께 확대한다.
            pad_x, pad_y = ((feedback.shake_pixels + 1) * feedback.ratio * s for s in scale)
            destination = p.SDL_FRect(dx * scale[0] - pad_x, dy * scale[1] - pad_y,
                                     size[0] + 2 * pad_x, size[1] + 2 * pad_y)
            p.SDL_SetTextureBlendMode(current, p.SDL_BLENDMODE_NONE)
            if p.SDL_RenderCopyF(p.renderer, current, None, byref(destination)):
                raise RuntimeError("Overdrive 화면 합성 실패")
            completed = True
        finally:
            try:
                r.flush_batch()
            finally:
                p.SDL_SetRenderTarget(p.renderer, target)
                restore_transform()
                p.SDL_SetRenderDrawBlendMode(p.renderer, blend.value)
                p.SDL_SetRenderDrawColor(p.renderer, *(v.value for v in rgba))
                self.history_valid = completed
        self.textures.reverse()

    def close(self):
        for texture in self.textures:
            self.pico.SDL_DestroyTexture(texture)
        self.textures.clear()
        self.size = None
        self.history_valid = False
