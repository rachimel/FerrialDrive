"""Private Bytes Probe · 첫 프레임 커밋 추적
OpenGL 창의 단계별(창 생성·첫 clear·첫 present·반복 present) 프로세스 커밋, 작업 집합, 스레드 수,
Python 힙과 새로 커밋된 사설 메모리 영역을 기록한다. 게임 렌더러(native_gl)와 게임 코드를 뺀 순수 SDL+GL 창을 비교한다.
"""

import argparse
import ctypes as ct
from ctypes import wintypes as wt
import json
from pathlib import Path
import sys
import tracemalloc

ROOT = Path(__file__).resolve().parents[1]
UNIT_TEST_ENTRYPOINT = "standalone"
UNIT_TEST_RUNNER_HIDDEN = True

MEM_COMMIT, MEM_PRIVATE, MEM_MAPPED, MEM_IMAGE = 0x1000, 0x20000, 0x40000, 0x1000000


class MemoryBasicInformation(ct.Structure):
    _fields_ = [("BaseAddress", ct.c_void_p), ("AllocationBase", ct.c_void_p), ("AllocationProtect", wt.DWORD),
                ("PartitionId", wt.WORD), ("RegionSize", ct.c_size_t), ("State", wt.DWORD),
                ("Protect", wt.DWORD), ("Type", wt.DWORD)]


class ProcessMemoryCounters(ct.Structure):
    _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD)] + [
        (name, ct.c_size_t) for name in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                                         "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                                         "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage",
                                         "PrivateUsage")]


kernel32 = ct.WinDLL("kernel32", use_last_error=True)
psapi = ct.WinDLL("psapi")
kernel32.GetCurrentProcess.restype = wt.HANDLE
kernel32.VirtualQuery.argtypes = [ct.c_void_p, ct.POINTER(MemoryBasicInformation), ct.c_size_t]
kernel32.VirtualQuery.restype = ct.c_size_t
psapi.GetProcessMemoryInfo.argtypes = [wt.HANDLE, ct.c_void_p, wt.DWORD]


def regions():
    """커밋된 영역을 할당 기준 주소별로 묶는다. 값: (종류, 커밋 바이트)."""
    info = MemoryBasicInformation()
    address = 0
    found = {}
    while kernel32.VirtualQuery(ct.c_void_p(address), ct.byref(info), ct.sizeof(info)):
        if info.State == MEM_COMMIT:
            base = info.AllocationBase or 0
            kind, size = found.get(base, (info.Type, 0))
            found[base] = (kind, size + info.RegionSize)
        address = (info.BaseAddress or 0) + info.RegionSize
        if address >= 1 << 47:
            break
    return found


def thread_count():
    import os

    TH32CS_SNAPTHREAD = 4

    class ThreadEntry(ct.Structure):
        _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ThreadID", wt.DWORD),
                    ("th32OwnerProcessID", wt.DWORD), ("tpBasePri", ct.c_long), ("tpDeltaPri", ct.c_long),
                    ("dwFlags", wt.DWORD)]

    kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE
    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0)
    entry = ThreadEntry()
    entry.dwSize = ct.sizeof(entry)
    count = 0
    pid = os.getpid()
    ok = kernel32.Thread32First(snapshot, ct.byref(entry))
    while ok:
        count += entry.th32OwnerProcessID == pid
        ok = kernel32.Thread32Next(snapshot, ct.byref(entry))
    kernel32.CloseHandle(snapshot)
    return count


def sample(label, log, previous):
    counters = ProcessMemoryCounters()
    counters.cb = ct.sizeof(counters)
    psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ct.byref(counters), counters.cb)
    current = regions()
    by_kind = {}
    for kind, size in current.values():
        by_kind[kind] = by_kind.get(kind, 0) + size
    new = sorted(((size, base, kind) for base, (kind, size) in current.items()
                  if base not in previous and size >= 1 << 20), reverse=True)
    grown = sorted(((size - previous[base][1], base, kind) for base, (kind, size) in current.items()
                    if base in previous and size - previous[base][1] >= 1 << 20), reverse=True)
    mib = 1 / 2 ** 20
    log.append({
        "step": label,
        "private_mib": counters.PrivateUsage * mib,
        "working_set_mib": counters.WorkingSetSize * mib,
        "threads": thread_count(),
        "python_heap_mib": tracemalloc.get_traced_memory()[0] * mib,
        "committed_private_regions_mib": by_kind.get(MEM_PRIVATE, 0) * mib,
        "committed_mapped_mib": by_kind.get(MEM_MAPPED, 0) * mib,
        "committed_image_mib": by_kind.get(MEM_IMAGE, 0) * mib,
        "new_regions_ge_1mib": [{"base": hex(base), "mib": round(size * mib, 2),
                                 "type": {MEM_PRIVATE: "private", MEM_MAPPED: "mapped", MEM_IMAGE: "image"}.get(kind, kind)}
                                for size, base, kind in new[:12]],
        "new_regions_total_mib": sum(size for size, _, _ in new) * mib,
        "grown_regions_total_mib": sum(size for size, _, _ in grown) * mib,
    })
    print(f"{label:28s} private {log[-1]['private_mib']:8.1f}  ws {log[-1]['working_set_mib']:7.1f}  "
          f"threads {log[-1]['threads']:3d}  pyheap {log[-1]['python_heap_mib']:6.1f}  "
          f"new {log[-1]['new_regions_total_mib']:7.1f}", flush=True)
    return current


def run_native(presents, log, size, pdh):
    sys.path.insert(0, str(ROOT))
    previous = sample("start", log, {})
    import ferrial_drive  # noqa: F401
    from ferrial_drive.rendering.canvas import PicoCanvas
    previous = sample("import ferrial_drive", log, previous)
    counter = None
    if pdh:
        from ferrial_drive.diagnostics.texture_metrics import ProcessGpuMemory
        counter = ProcessGpuMemory()
        previous = sample("pdh open", log, previous)
    with PicoCanvas(*size, "Private Bytes Probe", driver="native_gl", vsync=False) as canvas:
        pico = canvas.pico
        previous = sample("canvas open", log, previous)
        pico.SDL_SetRenderDrawColor(pico.renderer, 30, 30, 30, 255)
        pico.SDL_RenderClear(pico.renderer)
        previous = sample("first clear", log, previous)
        for index in range(1, presents + 1):
            pico.SDL_RenderClear(pico.renderer)
            canvas.present()
            if index in (1, 2, 3, 5, 10, 30, 60, 120, 300, 600) or index == presents:
                previous = sample(f"present {index}", log, previous)
                if counter is not None and index in (10, 120):
                    counter.sample()
                    previous = sample(f"pdh sample after {index}", log, previous)


def run_raw(presents, log, swap_interval):
    """pysdl2와 SDL_GL만으로 GL 4.3 Core 창을 만든다. 게임 렌더러·Pico2D 캔버스를 쓰지 않는다."""
    previous = sample("start", log, {})
    import sdl2
    previous = sample("import sdl2", log, previous)
    sdl2.SDL_Init(sdl2.SDL_INIT_VIDEO)
    sdl2.SDL_GL_SetAttribute(sdl2.SDL_GL_CONTEXT_MAJOR_VERSION, 4)
    sdl2.SDL_GL_SetAttribute(sdl2.SDL_GL_CONTEXT_MINOR_VERSION, 3)
    sdl2.SDL_GL_SetAttribute(sdl2.SDL_GL_CONTEXT_PROFILE_MASK, sdl2.SDL_GL_CONTEXT_PROFILE_CORE)
    sdl2.SDL_GL_SetAttribute(sdl2.SDL_GL_DOUBLEBUFFER, 1)
    window = sdl2.SDL_CreateWindow(b"Private Bytes Probe raw", 100, 100, 640, 360, sdl2.SDL_WINDOW_OPENGL)
    previous = sample("window", log, previous)
    context = sdl2.SDL_GL_CreateContext(window)
    sdl2.SDL_GL_SetSwapInterval(swap_interval)
    previous = sample("gl context", log, previous)
    opengl = ct.WinDLL("opengl32")
    clear_color = ct.CFUNCTYPE(None, ct.c_float, ct.c_float, ct.c_float, ct.c_float)(("glClearColor", opengl))
    clear = ct.CFUNCTYPE(None, ct.c_uint)(("glClear", opengl))
    clear_color(.1, .1, .1, 1)
    clear(0x4000)
    previous = sample("first clear", log, previous)
    event = sdl2.SDL_Event()
    for index in range(1, presents + 1):
        while sdl2.SDL_PollEvent(ct.byref(event)):
            pass
        clear(0x4000)
        sdl2.SDL_GL_SwapWindow(window)
        if index in (1, 2, 3, 5, 10, 30, 60, 120, 300, 600) or index == presents:
            previous = sample(f"swap {index}", log, previous)
    sdl2.SDL_GL_DeleteContext(context)
    sdl2.SDL_DestroyWindow(window)
    sample("context deleted", log, previous)
    sdl2.SDL_Quit()


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--mode", choices=("native", "raw"), default="native")
    parser.add_argument("--presents", type=int, default=600)
    parser.add_argument("--swap-interval", type=int, default=0)
    parser.add_argument("--size", default="640x360")
    parser.add_argument("--pdh", action="store_true", help="WDDM GPU 메모리 PDH 카운터를 열고 조회한다.")
    parser.add_argument("--json")
    options = parser.parse_args()
    tracemalloc.start()
    log = []
    if options.mode == "native":
        run_native(options.presents, log, tuple(int(v) for v in options.size.split("x")), options.pdh)
    else:
        run_raw(options.presents, log, options.swap_interval)
    if options.json:
        Path(options.json).write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
