"""miniaudio 장치 출력과 오프라인 PCM 출력을 같은 믹서에 연결한다."""
import ctypes as ct
from pathlib import Path
import sys


class MiniAudioMixer:
    def __init__(self, offline=False):
        filename = {"win32": "fdrive_audio.dll", "darwin": "libfdrive_audio.dylib"}.get(
            sys.platform, "libfdrive_audio.so")
        path = Path(__file__).resolve().parents[2] / "automate/runtime/audio" / filename
        if not path.is_file():
            raise OSError("python automate/run.py audio-engine 으로 재생 라이브러리를 준비한다.")
        self.lib = ct.CDLL(str(path))
        pointer = ct.c_void_p
        for name, result, arguments in (
                ("fd_open", pointer, [ct.c_int]), ("fd_close", None, [pointer]),
                ("fd_decode", pointer, [pointer, ct.c_size_t, ct.POINTER(ct.c_uint64)]),
                ("fd_free_sample", None, [pointer]),
                ("fd_play", pointer, [pointer, pointer, ct.c_uint64, ct.c_float, ct.c_float, ct.c_int, ct.c_uint]),
                ("fd_playing", ct.c_int, [pointer]), ("fd_release", None, [pointer]),
                ("fd_volume", None, [pointer, ct.c_float]), ("fd_fade_out", None, [pointer, ct.c_uint]),
                ("fd_render", ct.c_int, [pointer, pointer, ct.c_uint])):
            function = getattr(self.lib, name)
            function.restype, function.argtypes = result, arguments
        self.engine = self.lib.fd_open(offline)
        if not self.engine:
            raise OSError("miniaudio 오디오 장치를 열 수 없다.")
        self.offline = offline

    def load(self, path):
        payload = path.read_bytes()
        frames = ct.c_uint64()
        address = self.lib.fd_decode(payload, len(payload), ct.byref(frames))
        if not address:
            raise OSError(f"효과음 디코딩 실패: {path}")
        return address, frames.value

    def play(self, samples, pitch, volume, loop, fade_ms):
        address, frames = samples
        return self.lib.fd_play(self.engine, address, frames, pitch, volume / 128, loop, fade_ms)

    def render(self, frames):
        if not self.offline or not self.engine:
            raise RuntimeError("오프라인 믹서에서만 PCM을 읽을 수 있다.")
        block = (ct.c_int16 * (frames * 2))()
        if not self.lib.fd_render(self.engine, block, frames):
            raise OSError("miniaudio 믹서 출력 실패")
        return bytes(block)

    def close(self):
        if self.engine:
            self.lib.fd_close(self.engine)
            self.engine = None
