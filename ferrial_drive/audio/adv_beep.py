"""ADV 대사의 글자 표시에 재생하는 짧은 합성 PCM."""

from ctypes import byref, create_string_buffer
from math import sin, tau
from struct import pack
from time import perf_counter


BEEP_SAMPLE_RATE_HZ = 44_100
BEEP_DURATION_SECONDS = 0.011
BEEP_FREQUENCY_HZ = 740
BEEP_PEAK = 0.19


def dialogue_beep_pcm(gain=1.0):
    """미리듣기와 장치 재생에서 같은 16비트 모노 PCM을 사용한다. `gain`은 0~1 음량 배율이다."""
    if not 0 <= gain <= 1:
        raise ValueError("비프 음량 배율은 0~1이어야 한다.")
    frame_count = round(BEEP_SAMPLE_RATE_HZ * BEEP_DURATION_SECONDS)
    attack_frames = BEEP_SAMPLE_RATE_HZ * 0.0015
    release_frames = BEEP_SAMPLE_RATE_HZ * 0.005
    samples = []
    for index in range(frame_count):
        phase = tau * BEEP_FREQUENCY_HZ * index / BEEP_SAMPLE_RATE_HZ
        tone = (sin(phase) + 0.18 * sin(2 * phase)) / 1.18
        envelope = min(1.0, index / attack_frames, (frame_count - index - 1) / release_frames)
        samples.append(round(32767 * BEEP_PEAK * gain * tone * envelope ** 2))
    return pack(f"<{frame_count}h", *samples)


class PicoAdvBeep:
    """Pico2D 캔버스에서 SDL 장치 하나와 비프 버퍼 하나를 보유한다."""

    def __init__(self, pico, gain=1.0):
        self.pico = pico
        self.set_gain(gain)
        self.ends_at_seconds = 0.0
        desired = pico.SDL_AudioSpec(BEEP_SAMPLE_RATE_HZ, pico.AUDIO_S16LSB, 1, 256)
        self.device = pico.SDL_OpenAudioDevice(None, 0, byref(desired), None, 0)
        if not self.device:
            raise OSError("ADV 오디오 장치를 열 수 없다.")
        pico.SDL_PauseAudioDevice(self.device, 0)

    def set_gain(self, gain):
        """다음에 대기열에 넣는 비프부터 적용한다."""
        pcm = dialogue_beep_pcm(gain)
        self.buffer = create_string_buffer(pcm, len(pcm))

    @property
    def playing(self):
        return self.device and (
            perf_counter() < self.ends_at_seconds or self.pico.SDL_GetQueuedAudioSize(self.device) > 0
        )

    def play(self, count):
        for _ in range(count):
            if self.pico.SDL_QueueAudio(self.device, self.buffer, len(self.buffer)) != 0:
                raise OSError("ADV 비프를 재생할 수 없다.")
        self.ends_at_seconds = max(perf_counter(), self.ends_at_seconds) + count * BEEP_DURATION_SECONDS

    @property
    def queued_seconds(self):
        return self.pico.SDL_GetQueuedAudioSize(self.device) / 2 / BEEP_SAMPLE_RATE_HZ if self.device else 0.0

    def queue(self, buffers, *, max_backlog_seconds=None):
        """16비트 모노 PCM 조각을 차례로 넣는다. 대기열이 `max_backlog_seconds`를 넘으면 그 조각은 건너뛴다."""
        for pcm in buffers:
            if max_backlog_seconds is not None and self.queued_seconds > max_backlog_seconds:
                continue
            data = create_string_buffer(pcm, len(pcm))
            if self.pico.SDL_QueueAudio(self.device, data, len(pcm)) != 0:
                raise OSError("ADV 음성을 재생할 수 없다.")
            self.ends_at_seconds = max(perf_counter(), self.ends_at_seconds) + len(pcm) / 2 / BEEP_SAMPLE_RATE_HZ

    def stop(self):
        self.pico.SDL_ClearQueuedAudio(self.device)
        self.ends_at_seconds = 0.0

    def close(self):
        if self.device:
            self.pico.SDL_CloseAudioDevice(self.device)
            self.device = 0
