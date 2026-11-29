"""Combat Test 창의 CPU·GPU 모델과 실시간 프로세스 자원 표시."""

import ctypes as ct
import os
import platform
from time import perf_counter

from ferrial_drive.ui.components import Rect

from .dxgi_memory import DxgiProcessMemory
from .texture_metrics import ProcessGpuMemory, bind_gl, process_memory


def processor_name():
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                return winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
        except OSError:
            pass
    return platform.processor() or "CPU 미측정"


def memory_labels(ram, vram, dxgi):
    working_set = ram.get("working_set_bytes")
    labels = [f"RAM {working_set / 2**20:.0f} MiB" if working_set is not None else "RAM 미측정"]
    for key, label in (("dedicated_bytes", "GPU 전용"), ("shared_bytes", "GPU 공유")):
        value = vram.get(key)
        if value is not None:
            labels.append(f"{label} {value / 2**20:.0f} MiB")
    if len(labels) == 1:
        value = dxgi.get("local_bytes")
        labels.append(f"GPU 로컬 {value / 2**20:.0f} MiB" if value is not None else "GPU 메모리 미측정")
    return labels


class LiveSystemStatus:
    def __init__(self, pico, title):
        self.pico, self.title = pico, title
        self.cpu = processor_name()
        query = bind_gl(pico, "glGetString", ct.c_char_p, [ct.c_uint])
        vendor = (query(0x1F00) or b"").decode(errors="replace")
        self.gpu = (query(0x1F01) or b"").decode(errors="replace") or "GPU 미측정"
        self.gpu_memory = ProcessGpuMemory()
        self.dxgi_memory = DxgiProcessMemory(vendor)
        self.started = perf_counter()
        self.frames = 0
        self.fps = None
        self.labels = ["RAM 준비 중", "GPU 메모리 준비 중"]
        self.refresh()

    def refresh(self):
        vram = self.gpu_memory.sample()
        # DXGI 값은 PDH가 비었을 때만 표시한다. 조회가 메인 스레드를 막을 수 있어 필요할 때만 부른다.
        needs_dxgi = vram.get("dedicated_bytes") is None and vram.get("shared_bytes") is None
        self.labels = memory_labels(process_memory(), vram, self.dxgi_memory.sample() if needs_dxgi else {})
        fps = f"{self.fps:.1f} FPS" if self.fps is not None else "FPS 준비 중"
        title = " | ".join((self.title, fps, *self.labels, f"CPU {self.cpu}", f"GPU {self.gpu}"))
        self.pico.SDL_SetWindowTitle(self.pico.window, title.encode("utf-8"))

    def after_present(self):
        self.frames += 1
        now = perf_counter()
        elapsed = now - self.started
        if elapsed >= .5:
            self.fps = self.frames / elapsed
            self.frames = 0
            self.started = now
            self.refresh()

    def draw(self, renderer, window_size):
        width = min(650, window_size[0] - 40)
        left = window_size[0] - width - 20
        top = 20
        renderer.rect(Rect(left, top, width, 104), "#101D2B", .86)
        lines = (f"CPU  {self.cpu}", f"GPU  {self.gpu}",
                 "  |  ".join((f"{self.fps:.1f} FPS" if self.fps is not None else "FPS 준비 중", *self.labels)))
        for index, line in enumerate(lines):
            renderer.text(line[:84], left + 12, top + 13 + index * 28, "small", "#D5E3EF")

    def close(self):
        self.gpu_memory.close()
        self.dxgi_memory.close()
