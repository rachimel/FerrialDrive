"""본편·도구·독립 테스트 공통 실행부. 특정 장면이나 도구를 import하지 않는다."""

from ctypes import byref
from math import isfinite
from time import perf_counter, sleep

from .rendering import PicoCanvas


def poll_events(pico, *, accept_text=False):
    """Pico2D 이벤트를 전달하되 FPS 제목 덮어쓰기와 실행기 의존은 피한다."""
    raw = pico.SDL_Event()
    native = getattr(pico, "fdrive_native_gl", None)
    while pico.SDL_PollEvent(byref(raw)):
        event = pico.Event(raw.type)
        if raw.type == pico.SDL_QUIT:
            yield event
        elif raw.type == pico.SDL_WINDOWEVENT:
            event.window_event = raw.window.event
            if native is not None and raw.window.event == pico.SDL_WINDOWEVENT_SIZE_CHANGED:
                native.resize_window()
            yield event
        elif raw.type in (pico.SDL_KEYDOWN, pico.SDL_KEYUP):
            if not raw.key.repeat or accept_text:
                event.key = raw.key.keysym.sym
                event.mod = raw.key.keysym.mod
                event.repeat = bool(raw.key.repeat)
                yield event
        elif accept_text and raw.type in (pico.SDL_TEXTINPUT, pico.SDL_TEXTEDITING):
            event.text = bytes(raw.text.text if raw.type == pico.SDL_TEXTINPUT else raw.edit.text).split(b"\0", 1)[0].decode("utf-8", errors="replace")
            yield event
        elif raw.type == pico.SDL_MOUSEMOTION:
            event.x, event.y = raw.motion.x, raw.motion.y
            if native is not None:
                event.x, event.y = native.window_to_logical(event.x, event.y)
            yield event
        elif raw.type in (pico.SDL_MOUSEBUTTONDOWN, pico.SDL_MOUSEBUTTONUP):
            event.button, event.x, event.y = raw.button.button, raw.button.x, raw.button.y
            if native is not None:
                event.x, event.y = native.window_to_logical(event.x, event.y)
            event.clicks = raw.button.clicks
            yield event
        elif raw.type == pico.SDL_MOUSEWHEEL:
            event.x, event.y = raw.wheel.x, raw.wheel.y
            yield event


def run_application(program, *, width=None, height=None, title, frames_per_second=60, frame_limit=None,
                    timings=None, vsync=None, render_driver=None, record_phase=None):
    """앱 재시작 때 드라이버가 같으면 창을 재사용하고 다르면 캔버스를 다시 연다."""
    if not isfinite(frames_per_second) or frames_per_second <= 0:
        raise ValueError("초당 프레임 수는 양수여야 한다.")
    if frame_limit is not None and (not isinstance(frame_limit, int) or frame_limit <= 0):
        raise ValueError("프레임 제한은 양수 정수여야 한다.")
    import pico2d.pico2d as pico

    factory = program if callable(program) else None
    if factory is not None:
        program = factory()
    requested_width, requested_height = width, height
    while True:
        driver = render_driver if render_driver is not None else getattr(program, 'render_driver', 'opengl')
        sync = getattr(program, "vsync_enabled", False) if vsync is None else vsync
        canvas_width = program.window_size[0] if requested_width is None else requested_width
        canvas_height = program.window_size[1] if requested_height is None else requested_height
        with PicoCanvas(canvas_width, canvas_height, title, driver=driver, vsync=sync) as canvas:
            if getattr(program, "preview_hidden", False):
                pico.SDL_HideWindow(pico.window)
            for event_type in (pico.SDL_DROPBEGIN, pico.SDL_DROPFILE,
                               pico.SDL_DROPTEXT, pico.SDL_DROPCOMPLETE):
                pico.SDL_EventState(event_type, pico.SDL_DISABLE)
            while True:
                prepare_collection = getattr(program, "prepare_combat_collection", None) if factory is not None else None
                collection = prepare_collection() if prepare_collection else None
                del prepare_collection
                try:
                    try:
                        if record_phase is not None:
                            record_phase("enter")
                        program.enter()
                        recorder = getattr(program, "timings", None) if factory is not None and timings is None else timings
                        frames = _run_frames(program, canvas, frames_per_second, frame_limit, recorder,
                                             record_phase=record_phase)
                        reload_requested = factory is not None and getattr(program, "reload_on_exit", False)
                    finally:
                        try:
                            if record_phase is not None:
                                record_phase("exit")
                        finally:
                            try:
                                program.exit()
                            finally:
                                program = None
                    if collection:
                        reload_requested = collection.finish() and reload_requested
                finally:
                    if collection:
                        collection.restore()
                if not reload_requested:
                    return
                if frame_limit is not None:
                    frame_limit -= frames
                    if frame_limit <= 0:
                        return
                program = factory()
                on_reload = getattr(program, "on_reload", None)
                if on_reload:
                    on_reload()
                del on_reload
                next_driver = render_driver if render_driver is not None else getattr(program, 'render_driver', 'opengl')
                if next_driver != driver:
                    break


def _run_frames(program, canvas, frames_per_second, frame_limit, timings, *, record_phase=None):
    pico = canvas.pico
    present, frame_wait = canvas.present, sleep
    if timings is not None and timings.enabled:
        present = timings.wrap(present, name="loop.present")
        frame_wait = timings.wrap(frame_wait, name="loop.frame_wait")
    previous_seconds = perf_counter()
    after_present = getattr(program, "after_present", None)
    frames = 0
    while program.running:
        frame_start = perf_counter()
        delta_seconds = frame_start - previous_seconds
        previous_seconds = frame_start
        if record_phase is not None:
            record_phase("events", frames + 1)
        for event in poll_events(pico, accept_text=getattr(program, "accept_text", False)):
            if event.type == pico.SDL_QUIT:
                program.running = False
            else:
                program.handle_event(event)
            if not program.running:
                break
        if not program.running:
            break
        if record_phase is not None:
            record_phase("update", frames + 1)
        program.update(delta_seconds)
        if not program.running:
            break
        if record_phase is not None:
            record_phase("draw", frames + 1)
        program.draw()
        if record_phase is not None:
            record_phase("present", frames + 1)
        present()
        if record_phase is not None:
            record_phase("after_present", frames + 1)
        if after_present is not None:
            after_present()
        frames += 1
        if frame_limit is not None and frames >= frame_limit:
            break
        frame_rate = getattr(program, 'frame_rate_limit', frames_per_second)
        remaining = 1 / frame_rate - (perf_counter() - frame_start)
        if remaining > 0:
            if record_phase is not None:
                record_phase("frame_wait", frames)
            frame_wait(remaining)
    return frames
