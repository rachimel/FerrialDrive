"""전용 렌더 스레드로 재생하는 교전 로딩화면.

로딩(파일 읽기·GL 업로드)은 메인 스레드에 남고, 입장·로딩 중·퇴장 그리기만 두 번째 GL 컨텍스트를 가진
스레드가 맡는다. 두 스레드는 같은 창의 화면 버퍼를 쓰므로 렌더 스레드가 도는 동안 메인은 화면에 그리지 않는다.
메인이 화면을 그려야 할 때(첫 교전 화면 읽기)는 스레드를 잠시 세운다.

SDL 이벤트는 메인 스레드만 읽는다. 창·실행 루프는 소유하지 않으며 `native_gl` 렌더러에서만 만든다.
"""

import ctypes as ct
import json
from pathlib import Path
from threading import Event, Lock, Thread
from time import perf_counter, sleep

import numpy as np

from ferrial_drive.runtime import poll_events
from ferrial_drive.ui.loading import LoadingCancelled

from .assets import Baker
from .gl_canvas import GlCanvas
from .scene import (CANCEL_SECONDS, ENTER_SECONDS, EXIT_SECONDS, HEIGHT, HOLD_SECONDS, WIDTH, GridExit,
                    State, boot_screen, enter_screen, exit_screen, rgb)


SETTINGS = Path(__file__).with_name("settings.json")
MIN_FRAME_SECONDS = 1 / 144
PROGRESS_RATE = 10.0
READY_TIMEOUT_SECONDS = 5.0
STOP_TIMEOUT_SECONDS = 10.0


class BootLoading:
    """`show(progress, label)`로 진행을 알리고 `finish(draw_first_frame)`로 퇴장한 뒤 `close()`한다."""

    def __init__(self, pico, *, previous=None, settings_path=SETTINGS, probe=None):
        """`previous`는 `capture_screen()`의 결과다. `probe(phase, seconds)`가 이름을 돌려주면 그 프레임을 남긴다."""
        native = getattr(pico, "fdrive_native_gl", None)
        if native is None:
            raise RuntimeError("로딩 렌더 스레드는 native_gl 렌더러가 필요하다.")
        self.pico, self.native, self.probe = pico, native, probe
        self.window = native.window
        settings_path = Path(settings_path)
        self.settings = json.loads(settings_path.read_text(encoding="utf-8"))
        self.size = tuple(native.drawable_size)
        scale = min(self.size[0] / WIDTH, self.size[1] / HEIGHT)
        self.ui_scale = self.settings.get("ui_scale", 1.0)
        # 글자·이미지는 줄여 표시하는 크기에 맞춰 굽는다.
        self.baker = Baker(self.settings, settings_path.parent, scale * self.ui_scale)
        self.sprites = self.baker.sprites()
        self.tips = self.baker.tips()
        self.previous = previous
        self.captures, self.frame_stamps = {}, []
        self.failure = None
        self.gl_errors = 0
        self.progress = 0.0
        self.label = None
        self._labels = 0
        self._uploads, self._lock = {}, Lock()
        self._ready, self._park, self._parked, self._resume = Event(), Event(), Event(), Event()
        self._finish, self._cancel, self._stop = Event(), Event(), Event()
        self._behind = None
        self._context = pico.SDL_GL_CreateContext(self.window)
        if not self._context:
            raise RuntimeError("로딩 화면용 OpenGL 컨텍스트를 만들 수 없다.")
        self._thread = Thread(target=self._run, name="boot-loading", daemon=True)
        try:
            if pico.SDL_GL_MakeCurrent(self.window, native.context):
                raise RuntimeError("본편 OpenGL 컨텍스트를 되돌릴 수 없다.")
            self._thread.start()
            if not self._ready.wait(READY_TIMEOUT_SECONDS) or self.failure:
                raise RuntimeError(f"로딩 렌더 스레드를 시작할 수 없다: {self.failure}")
        except BaseException:
            self.close()
            raise

    # 메인 스레드 -------------------------------------------------------

    def show(self, progress, label, *, before_present=None):
        """진행 알림. `before_present` 화면 저장은 메인 화면을 그리지 않으므로 지원하지 않는다."""
        for event in poll_events(self.pico):
            if (event.type == self.pico.SDL_QUIT
                    or (event.type == self.pico.SDL_KEYDOWN and event.key == self.pico.SDLK_F10)):
                self._cancel.set()
                self.close()
                raise LoadingCancelled()
        self.size = tuple(self.native.drawable_size)
        self.progress = max(self.progress, min(1.0, max(0.0, progress)))
        if label != self.label:
            self.label = label
            self._labels += 1
            key = f"label{self._labels % 2}"
            sprite = self.baker.text(key, label, "body", 14)
            with self._lock:
                self._uploads["label"] = sprite, self.baker.pixels[key]

    def finish(self, draw_first_frame):
        """첫 교전 화면을 메인에서 한 번 그려 넘기고 퇴장이 끝날 때까지 이벤트를 돌리며 기다린다."""
        if not self._thread.is_alive():
            return
        self.show(1.0, "준비 완료")
        self._park.set()
        deadline = perf_counter() + STOP_TIMEOUT_SECONDS
        while not self._parked.wait(.005):
            self.pico.SDL_PumpEvents()
            if not self._thread.is_alive() or perf_counter() > deadline:
                return
        try:
            self._behind = capture_screen(self.pico, draw_first_frame)
        finally:
            self._park.clear()
            self._finish.set()
            self._resume.set()
        deadline = perf_counter() + HOLD_SECONDS + ENTER_SECONDS + EXIT_SECONDS + STOP_TIMEOUT_SECONDS
        while self._thread.is_alive() and perf_counter() < deadline:
            self.show(1.0, "준비 완료")
            self._thread.join(.01)

    def close(self):
        """렌더 스레드를 끝내고 본편 컨텍스트와 수직 동기화 설정을 되돌린다. 여러 번 불러도 된다."""
        if self._context is None:
            return
        if not self._cancel.is_set():
            self._stop.set()
        self._resume.set()
        deadline = perf_counter() + STOP_TIMEOUT_SECONDS
        while self._thread.is_alive() and perf_counter() < deadline:
            # 창을 소유한 스레드가 메시지를 돌려야 다른 스레드의 화면 표시가 막히지 않는다.
            self.pico.SDL_PumpEvents()
            self._thread.join(.01)
        if self._thread.is_alive():
            self._context = None  # 사용 중인 컨텍스트는 지우지 않는다.
            print("로딩 렌더 스레드가 끝나지 않았다.")
            return
        self.pico.SDL_GL_DeleteContext(self._context)
        self._context = None
        self.pico.SDL_GL_MakeCurrent(self.window, self.native.context)
        self.pico.SDL_GL_SetSwapInterval(int(self.native.vsync))
        if self.failure:
            print(f"로딩 렌더 스레드 오류: {self.failure}")

    # 렌더 스레드 -------------------------------------------------------

    def _run(self):
        pico, canvas = self.pico, None
        try:
            if pico.SDL_GL_MakeCurrent(self.window, self._context):
                raise RuntimeError("렌더 스레드에서 OpenGL 컨텍스트를 선택할 수 없다.")
            pico.SDL_GL_SetSwapInterval(1)
            canvas = GlCanvas(pico, self.size)
            for key, (width, height, data) in tuple(self.baker.pixels.items()):
                if not key.startswith("label"):
                    canvas.upload(key, width, height, data)
            if self.previous is not None:
                canvas.upload("previous", *self.previous)
            self._ready.set()
            self._play(canvas)
        except BaseException as error:
            self.failure = repr(error)
        finally:
            self._ready.set()
            try:
                if canvas is not None:
                    canvas.close()
            finally:
                pico.SDL_GL_MakeCurrent(self.window, None)

    def _play(self, canvas):
        theme = self.settings["theme"]
        state = State()
        started = last = perf_counter()
        full_at = exit_at = cancel_at = None
        grid = None
        previous = "previous" if self.previous is not None else None
        while not self._stop.is_set():
            if self._park.is_set():
                self._parked.set()
                self._resume.wait()
                self._resume.clear()
                continue
            now = perf_counter()
            delta, last = min(.25, now - last), now
            seconds = now - started
            if tuple(self.size) != canvas.size and exit_at is None:
                canvas.resize(tuple(self.size))
            with self._lock:
                uploads, self._uploads = self._uploads, {}
            for sprite, pixels in uploads.values():
                canvas.upload(sprite.key, *pixels)
                state.label = sprite
            state.progress += (self.progress - state.progress) * min(1.0, delta * PROGRESS_RATE)
            if self.progress - state.progress < .002:
                state.progress = self.progress
            state.seconds = seconds
            tip_seconds = self.settings["tip_seconds"]
            state.tip = self.tips[int(seconds / tip_seconds) % len(self.tips)]
            state.tip_age = seconds % tip_seconds
            if self._cancel.is_set() and cancel_at is None:
                cancel_at = now
            if self._finish.is_set() and exit_at is None and seconds >= ENTER_SECONDS and state.progress >= 1:
                full_at = full_at or now
                if now - full_at >= HOLD_SECONDS:
                    canvas.upload("behind", *self._behind)
                    boot_screen(canvas, theme, self.sprites, state, ui_scale=self.ui_scale)
                    canvas.flush()
                    canvas.grab("front")
                    grid = GridExit(canvas.area, theme["exit_glow"])
                    exit_at = perf_counter()
                    now = exit_at
            canvas.Disable(0x0C11)
            canvas.ClearColor(*rgb(theme["background"]), 1)
            canvas.Clear(0x4000)
            if exit_at is not None:
                phase, local = "exit", now - exit_at
                exit_screen(canvas, grid, local, "front", "behind")
            elif seconds < ENTER_SECONDS:
                phase, local = "enter", seconds
                enter_screen(canvas, theme, self.sprites, state, seconds, previous, self.ui_scale)
            else:
                phase, local = "load", seconds - ENTER_SECONDS
                boot_screen(canvas, theme, self.sprites, state, ui_scale=self.ui_scale)
            faded = 0.0
            if cancel_at is not None:
                faded = min(1.0, (now - cancel_at) / CANCEL_SECONDS)
                left, top, width, height = canvas.area
                canvas.rect(left, top, width, height, (0, 0, 0), faded)
            canvas.flush()
            if self.probe is not None:
                name = self.probe(phase, local)
                if name:
                    self.captures[name] = canvas.read_frame()
            self.pico.SDL_GL_SwapWindow(self.window)
            if canvas.GetError():
                self.gl_errors += 1
            self.frame_stamps.append((perf_counter(), phase))
            if faded >= 1 or (exit_at is not None and local >= EXIT_SECONDS):
                return
            rest = MIN_FRAME_SECONDS - (perf_counter() - now)
            if rest > 0:
                sleep(rest)


def capture_screen(pico, draw):
    """`draw()`를 본편 화면 버퍼에 그리고 표시하지 않은 채 `(폭, 높이, 불투명 RGBA)`로 읽는다."""
    native = pico.fdrive_native_gl
    draw()
    width, height = native.drawable_size
    data = np.zeros((height, width, 4), np.uint8)
    if pico.SDL_RenderReadPixels(pico.renderer, None, pico.SDL_PIXELFORMAT_RGBA32,
                                 data.ctypes.data_as(ct.c_void_p), width * 4):
        raise RuntimeError("화면을 읽을 수 없다.")
    data[:, :, 3] = 255
    return width, height, data.tobytes()
