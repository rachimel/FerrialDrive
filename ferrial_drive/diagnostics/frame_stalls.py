"""프레임이 진행되지 않을 때 현재 단계와 전체 스레드 스택을 기록한다."""

from contextlib import contextmanager
from datetime import datetime
import faulthandler
from pathlib import Path
from threading import Event, Thread
from time import perf_counter


def default_stall_log():
    root = Path(__file__).resolve().parents[2] / "output" / "performance" / "combat_hangs"
    return root / f"{datetime.now():%Y%m%d-%H%M%S-%f}.log"


@contextmanager
def record_frame_stalls(path, *, slow_seconds=2., startup_seconds=15.):
    """파일을 열어 둔 채 정지 시점에 바로 기록한다."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    activity = ("startup", None, perf_counter())
    reported = None
    stopped = Event()

    def mark(phase, frame=None):
        nonlocal activity
        now = perf_counter()
        previous = activity
        activity = phase, frame, now
        if previous is reported:
            recovered_phase, recovered_frame, started = previous
            print(f"resume phase={recovered_phase} frame={recovered_frame} elapsed_s={now-started:.3f}", file=log)

    with path.open("a", encoding="utf-8", buffering=1) as log:
        print(f"start {datetime.now().isoformat(timespec='seconds')}", file=log)

        def watch():
            nonlocal reported
            observed = None
            while not stopped.wait(.25):
                current = activity
                phase, frame, started = current
                limit = slow_seconds if frame is not None else startup_seconds
                if current is not observed:
                    # 네이티브 호출이 GIL을 잡아도 faulthandler의 감시 스레드는 출력할 수 있다.
                    faulthandler.dump_traceback_later(limit + 4, file=log)
                    observed = current
                elapsed = perf_counter() - started
                if current is not reported and elapsed >= limit:
                    reported = current
                    print(f"stall phase={phase} frame={frame} elapsed_s={elapsed:.3f}", file=log)
                    faulthandler.dump_traceback(file=log, all_threads=True)

        thread = Thread(target=watch, name="fdrive-frame-stalls", daemon=True)
        faulthandler.dump_traceback_later(startup_seconds + 4, file=log)
        thread.start()
        try:
            yield mark
        finally:
            stopped.set()
            thread.join()
            faulthandler.cancel_dump_traceback_later()
            print(f"stop {datetime.now().isoformat(timespec='seconds')}", file=log)
