"""발표 페이지로 교전 화면을 보내고, 페이지가 고른 연출 입력을 실제 게임에서 재생하는 선택 기능.

--stream-frame·--stream-control을 줄 때만 만든다. 연출은 사전 지정 입력과 같은 항목 목록이며
프레임 시차대로 MovementApplication.apply_input_entry에 넘긴다. 새 연출이 오면 진행 중인 연출을 대체한다.
화면은 별도 스레드에서 축소·JPEG 인코딩한다.
"""

from ctypes import create_string_buffer
import json
from pathlib import Path
import threading
from time import perf_counter

STREAM_SIZE = (960, 540)
STREAM_FRAMES_PER_SECOND = 30
JPEG_QUALITY = 78
ORPHAN_SECONDS = 10  # 서버 생존 신호(입력 파일 갱신)가 끊긴 뒤 게임을 닫을 때까지의 시간

class LiveStream:
    def __init__(self, pico, frame_path, control_path):
        self.pico = pico
        self.frame_path = Path(frame_path) if frame_path else None
        self.control_path = Path(control_path) if control_path else None
        self.control_signature = None
        self.last_event_id = 0
        self.queue = []
        self.last_control_seconds = perf_counter()
        self.next_frame_seconds = 0.0
        self.pixels = None
        self.pending = None
        self.condition = threading.Condition()
        self.closed = False
        self.worker = None
        if self.frame_path is not None:
            self.frame_path.parent.mkdir(parents=True, exist_ok=True)
            self.worker = threading.Thread(target=self._encode_loop, name="live-stream-encode", daemon=True)
            self.worker.start()

    # ---------- 연출 입력 ----------
    def poll_input(self, frame):
        """새 연출 요청을 읽어 현재 프레임 기준으로 예약한다."""
        if self.control_path is None:
            return
        try:
            signature = self.control_path.stat().st_mtime_ns
            if signature == self.control_signature:
                return
            request = json.loads(self.control_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.control_signature = signature
        self.last_control_seconds = perf_counter()
        events = request.get("events", []) if isinstance(request, dict) else []
        for event in events:
            if (not isinstance(event, list) or len(event) != 3 or not isinstance(event[0], int)
                    or event[0] <= self.last_event_id or event[1] != "play" or not isinstance(event[2], list)):
                continue
            self.last_event_id = event[0]
            self.queue = sorted(((frame + int(entry.get("frame", 0)), index, entry)
                                 for index, entry in enumerate(event[2]) if isinstance(entry, dict)),
                                key=lambda item: (item[0], item[1]))

    def orphaned(self):
        """서버가 입력 파일을 주기적으로 갱신하지 않으면 숨긴 창이 남지 않게 종료 대상으로 본다."""
        return self.control_path is not None and perf_counter() - self.last_control_seconds > ORPHAN_SECONDS

    def due_entries(self, frame):
        while self.queue and self.queue[0][0] <= frame:
            entry = dict(self.queue.pop(0)[2])
            entry.pop("frame", None)
            entry.pop("capture", None)  # 실시간 연출에서는 검토 캡처를 쓰지 않는다.
            yield entry

    # ---------- 화면 ----------
    def submit(self, window_size):
        """그리기 직후 화면을 읽어 인코딩 스레드에 넘긴다. 이전 프레임이 밀려 있으면 덮어쓴다."""
        if self.frame_path is None or self.closed:
            return
        now = perf_counter()
        if now < self.next_frame_seconds:
            return
        self.next_frame_seconds = now + 1 / STREAM_FRAMES_PER_SECOND
        p = self.pico
        width, height = window_size
        size = width * height * 4
        if self.pixels is None or len(self.pixels) != size:
            self.pixels = create_string_buffer(size)
        p.SDL_RenderFlush(p.renderer)
        if p.SDL_RenderReadPixels(p.renderer, None, p.SDL_PIXELFORMAT_RGBA32, self.pixels, width * 4) != 0:
            return
        with self.condition:
            self.pending = (width, height, self.pixels.raw)
            self.condition.notify()

    def _encode_loop(self):
        from PIL import Image

        while True:
            with self.condition:
                while self.pending is None and not self.closed:
                    self.condition.wait()
                if self.closed:
                    return
                width, height, data = self.pending
                self.pending = None
            try:
                image = Image.frombuffer("RGBA", (width, height), data, "raw", "RGBA", 0, 1).convert("RGB")
                image = image.resize(STREAM_SIZE, Image.BILINEAR)
                temporary = self.frame_path.with_name(self.frame_path.stem + ".writing.jpg")
                image.save(temporary, "JPEG", quality=JPEG_QUALITY)
                temporary.replace(self.frame_path)
            except (OSError, ValueError):
                continue  # 읽는 쪽이 파일을 잡고 있으면 다음 프레임에 다시 쓴다.

    def close(self):
        with self.condition:
            self.closed = True
            self.condition.notify()
        if self.worker is not None:
            self.worker.join(timeout=1)
