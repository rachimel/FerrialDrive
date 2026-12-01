"""타이틀 믹서에서 로컬 BGM을 반복 스트리밍한다. 타이틀은 Atlas, 교전은 Crystal Reverie다."""

import ctypes as ct
from pathlib import Path
import warnings


BGM_DIRECTORY = Path(__file__).resolve().parents[1] / "data/source/audio/sources/bgm"
MUSIC = BGM_DIRECTORY / "credit/Atlas.mp3"
COMBAT_MUSIC = BGM_DIRECTORY / "combat/Crystal Reverie.mp3"
BASE_GAIN = .28


class TitleMusic:
    def __init__(self, path=MUSIC):
        self.path = Path(path)
        self.handle = None
        self.lib = None
        self.scale = 1.0

    def set_scale(self, scale):
        """곡의 기본 게인에 곱할 0~1 배율. 재생 중이면 바로 적용한다."""
        if not 0 <= scale <= 1:
            raise ValueError("음악 음량 배율은 0~1이어야 한다.")
        if scale == self.scale:
            return
        self.scale = scale
        if self.handle:
            # fd_music의 첫 멤버가 fd_voice와 같은 ma_sound라서 효과음의 음량 함수를 함께 쓴다.
            self.lib.fd_volume(self.handle, BASE_GAIN * scale)

    def start(self, mixer):
        if mixer is None or not self.path.is_file() or self.handle:
            return
        self.lib = mixer.lib
        try:
            open_music = self.lib.fd_music_open
            close_music = self.lib.fd_music_close
        except AttributeError:
            warnings.warn("타이틀 음악을 사용하려면 audio-engine을 다시 빌드해야 한다.")
            return
        open_music.argtypes = [ct.c_void_p, ct.c_wchar_p, ct.c_float]
        open_music.restype = ct.c_void_p
        close_music.argtypes = [ct.c_void_p]
        close_music.restype = None
        self.handle = open_music(mixer.engine, str(self.path), BASE_GAIN * self.scale)
        if not self.handle:
            warnings.warn(f"음악을 열 수 없다: {self.path.name}")

    def close(self):
        if self.handle:
            self.lib.fd_music_close(self.handle)
            self.handle = None
