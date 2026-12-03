"""ADV 인물 음성. 글자마다 모음 포먼트 음절을 합성하고 통신 대사에는 무전 효과를 입힌다.

녹음 음성 대신 글자의 모음으로 고른 짧은 음절을 재생한다. 같은 문장은 항상 같은 소리를 낸다.
수치는 `game/adv_voices.json`에서 읽고, 재생 장치는 호출자가 관리한다.
"""

import json
import zlib
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from ferrial_drive.audio.adv_beep import BEEP_SAMPLE_RATE_HZ


VOICE_SAMPLE_RATE_HZ = BEEP_SAMPLE_RATE_HZ
# 여성 화자 기준 F1~F3(Hz). 한글 모음은 아래 7종으로 묶는다.
VOWEL_FORMANTS_HZ = {
    "a": (850, 1450, 2850), "e": (560, 2100, 2900), "i": (340, 2700, 3300), "o": (470, 880, 2800),
    "u": (380, 960, 2700), "eo": (660, 1220, 2850), "eu": (420, 1650, 2850),
}
FORMANT_BANDWIDTHS_HZ = (90, 120, 180)
HARMONIC_LIMIT_HZ = 4_200
PITCH_GLIDE_RATIO = 0.03  # 음절 안에서 끝으로 갈수록 내리는 음높이 비율
ATTACK_SECONDS = 0.005
NEUTRAL_FORMANTS_HZ = (500, 1500, 2500)  # 자음에서 모음으로 넘어가기 전의 중립 공명
VIBRATO_HZ = 5.3

HANGUL_FIRST, HANGUL_LAST = 0xAC00, 0xD7A3
# 중성 21자: ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ
HANGUL_VOWELS = ("a", "e", "a", "e", "eo", "e", "eo", "e", "o", "a", "e", "e", "o", "u", "eo", "e", "i", "u",
                 "eu", "i", "i")
# 마찰·파찰·거센소리 초성(ㅅㅆㅈㅉㅊㅋㅌㅍㅎ)은 음절 앞에 짧은 잡음을 붙인다.
HANGUL_NOISY_ONSETS = frozenset((9, 10, 12, 13, 14, 15, 16, 17, 18))
LATIN_VOWELS = {"a": "a", "e": "e", "i": "i", "y": "i", "o": "o", "u": "u"}
LATIN_NOISY = frozenset("cfhjkpqstxz")
FALLBACK_VOWEL = "eo"
RISING_MARKS = frozenset("?!？！")
FALLING_MARKS = frozenset(".…。")


@dataclass(frozen=True)
class VoiceProfile:
    name: str
    speakers: frozenset
    pitch_hz: float
    pitch_steps: tuple
    formant_scale: float
    syllable_seconds: tuple  # (최소, 최대). 글자 간격을 이 범위로 자른다.
    consonant_seconds: float
    peak: float
    release_ratio: float = 0.45  # 음절 뒤쪽에서 줄어드는 구간의 비율
    lofi_hold: int = 1  # 같은 값을 유지할 샘플 수. 1이면 끈다.
    lofi_bits: int = 16  # 진폭 양자화 비트. 16이면 끈다.
    spectral_tilt: float = 1.0  # k번째 배음 크기를 1/k^tilt로 줄인다. 클수록 부드럽다.
    pitch_wobble: float = 0.0  # 비브라토·흔들림의 음높이 비율
    breath: float = 0.0  # 숨소리 잡음의 상대 크기
    transition_seconds: float = 0.0  # 중립 공명에서 모음 공명으로 옮겨 가는 시간
    question_rise: float = 1.0  # 물음표·느낌표 바로 앞 음절의 음높이 배율
    blip_vowel: str = ""  # 지정하면 모든 글자가 이 모음 하나로 나는 단일 블립(언더테일식)이 된다.
    blip_every: int = 1  # 소리 나는 글자 N개마다 한 번 울린다.
    ensemble_count: int = 1  # 음높이·공명을 조금씩 벌린 사본 수. 1이면 겹치지 않는다.
    ensemble_pitch_spread: float = 0.0  # 사본 음높이를 ±이 비율까지 고르게 벌린다.
    ensemble_formant_spread: float = 0.0  # 사본 공명을 ±이 비율까지 고르게 벌린다.


@dataclass(frozen=True)
class RadioProfile:
    band_hz: tuple
    drive: float
    hiss: float
    open_seconds: float
    close_seconds: float
    click_peak: float
    peak: float


def load_voice_profiles(path):
    """(화자명→VoiceProfile, RadioProfile)을 읽는다. 형식이 틀리면 ValueError."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    by_speaker = {}
    for name, row in data["voices"].items():
        low, high = (float(value) for value in row["syllable_seconds"])
        steps = tuple(float(value) for value in row["pitch_steps"])
        profile = VoiceProfile(name, frozenset(row["speakers"]), float(row["pitch_hz"]), steps,
                               float(row.get("formant_scale", 1.0)), (low, high),
                               float(row["consonant_seconds"]), float(row["peak"]),
                               float(row.get("release_ratio", 0.45)), int(row.get("lofi_hold", 1)),
                               int(row.get("lofi_bits", 16)), float(row.get("spectral_tilt", 1.0)),
                               float(row.get("pitch_wobble", 0.0)), float(row.get("breath", 0.0)),
                               float(row.get("transition_seconds", 0.0)), float(row.get("question_rise", 1.0)),
                               str(row.get("blip_vowel", "")), int(row.get("blip_every", 1)),
                               int(row.get("ensemble_count", 1)), float(row.get("ensemble_pitch_spread", 0.0)),
                               float(row.get("ensemble_formant_spread", 0.0)))
        if not (steps and 0 < low <= high and profile.pitch_hz > 0 and 0 < profile.peak <= 1
                and 0 <= profile.consonant_seconds < low and 0 < profile.release_ratio <= 1
                and profile.lofi_hold >= 1 and 2 <= profile.lofi_bits <= 16 and profile.spectral_tilt >= 0
                and 0 <= profile.pitch_wobble < 0.2 and 0 <= profile.breath <= 1
                and profile.transition_seconds >= 0 and profile.question_rise > 0
                and (not profile.blip_vowel or profile.blip_vowel in VOWEL_FORMANTS_HZ)
                and profile.blip_every >= 1 and profile.ensemble_count >= 1
                and 0 <= profile.ensemble_pitch_spread < 0.5 and 0 <= profile.ensemble_formant_spread < 0.5):
            raise ValueError(f"음성 설정 '{name}'의 값이 범위를 벗어났다.")
        for speaker in profile.speakers:
            if speaker in by_speaker:
                raise ValueError(f"화자 '{speaker}'가 음성 둘에 들어 있다.")
            by_speaker[speaker] = profile
    row = data["radio"]
    radio = RadioProfile(tuple(float(value) for value in row["band_hz"]), float(row["drive"]),
                         float(row["hiss"]), float(row["open_seconds"]), float(row["close_seconds"]),
                         float(row["click_peak"]), float(row["peak"]))
    if not (0 < radio.band_hz[0] < radio.band_hz[1] < VOICE_SAMPLE_RATE_HZ / 2 and radio.drive > 0
            and 0 < radio.peak <= 1 and 0 < radio.click_peak <= 1):
        raise ValueError("무전 설정의 값이 범위를 벗어났다.")
    return by_speaker, radio


def syllable_at(text, index, step_count):
    """`text[index]`의 (모음, 자음 잡음 여부, 음높이 단계) 또는 소리 없는 글자면 None.

    음높이 단계는 0..step_count-1이 문장 안 위치(앞→끝)이고, step_count는 물음표·느낌표 앞 상승이다.
    """
    char = text[index]
    code = ord(char)
    if HANGUL_FIRST <= code <= HANGUL_LAST:
        offset = code - HANGUL_FIRST
        vowel, noisy = HANGUL_VOWELS[offset // 28 % 21], offset // 588 in HANGUL_NOISY_ONSETS
    elif char.isascii() and char.isalpha():
        lower = char.lower()
        vowel, noisy = LATIN_VOWELS.get(lower) or _neighbor_vowel(text, index), lower in LATIN_NOISY
    elif char.isdigit():
        vowel, noisy = FALLBACK_VOWEL, False
    else:
        return None
    return vowel, noisy, _pitch_step(text, index, step_count)


def _neighbor_vowel(text, index):
    """영문 자음은 같은 단어의 다음 모음, 없으면 앞 모음을 따른다."""
    for direction in (1, -1):
        cursor = index + direction
        while 0 <= cursor < len(text) and text[cursor].isascii() and text[cursor].isalpha():
            vowel = LATIN_VOWELS.get(text[cursor].lower())
            if vowel:
                return vowel
            cursor += direction
    return FALLBACK_VOWEL


def _pitch_step(text, index, step_count):
    """문장 안 위치로 단계를 고른다. 끝으로 갈수록 내려가고, 물음표·느낌표 바로 앞은 올린다."""
    following = next((char for char in text[index + 1:] if not char.isspace()), "")
    if following in RISING_MARKS:
        return step_count
    marks = RISING_MARKS | FALLING_MARKS
    start = max((cursor for cursor in range(index) if text[cursor] in marks), default=-1) + 1
    while start < index and text[start].isspace():
        start += 1
    end = next((cursor for cursor in range(index + 1, len(text)) if text[cursor] in marks), len(text))
    return min(step_count - 1, (index - start) * step_count // max(1, end - start))


def pitch_ratio(profile, pitch_step):
    return profile.question_rise if pitch_step >= len(profile.pitch_steps) else profile.pitch_steps[pitch_step]


def _seed(*parts):
    return zlib.crc32(repr(parts).encode("utf-8"))


def _band(samples, band_hz):
    """2차 버터워스 크기 응답으로 대역을 남긴다. 한 조각 전체를 FFT로 처리한다."""
    spectrum = np.fft.rfft(samples)
    freqs = np.fft.rfftfreq(len(samples), 1 / VOICE_SAMPLE_RATE_HZ)
    low, high = band_hz
    with np.errstate(divide="ignore"):
        high_pass = 1 / np.sqrt(1 + (low / freqs) ** 4)
    high_pass[0] = 0.0
    low_pass = 1 / np.sqrt(1 + (freqs / high) ** 4)
    return np.fft.irfft(spectrum * high_pass * low_pass, len(samples))


def _normalize(samples):
    peak = float(np.max(np.abs(samples))) if len(samples) else 0.0
    return samples / peak if peak > 0 else samples


def _radio_color(samples, radio, seed):
    """대역 제한·잡음·포화로 무전기 음색을 만든다. 입력·출력 최대치는 1이다."""
    rng = np.random.default_rng(seed)
    mixed = samples + radio.hiss * rng.standard_normal(len(samples))
    shaped = _normalize(_band(mixed, radio.band_hz))
    return np.tanh(radio.drive * shaped) / np.tanh(radio.drive)


def _resonance(freqs, formants_hz, scale):
    """직렬 2극 공명기의 크기 응답. 직류 이득은 1이고 각 포먼트에서 F/B배로 솟는다."""
    envelope = np.ones_like(freqs, dtype=float)
    for formant, width in zip(formants_hz, FORMANT_BANDWIDTHS_HZ):
        formant *= scale
        envelope *= formant ** 2 / np.sqrt((formant ** 2 - freqs ** 2) ** 2 + (freqs * width) ** 2)
    return envelope


def synthesize_syllable(profile, vowel, noisy, pitch_step, seconds):
    """최대치 1의 float64 음절 하나. `ensemble_count`가 2 이상이면 음높이·공명을 벌린 사본을 겹친다."""
    count = profile.ensemble_count
    if count == 1:
        return _lofi(_voice_layer(profile, vowel, noisy, pitch_step, seconds), profile)
    total = 0
    for copy in range(count):
        offset = copy / (count - 1) * 2 - 1  # -1..1 고르게
        layer = replace(profile, pitch_hz=profile.pitch_hz * (1 + profile.ensemble_pitch_spread * offset),
                        formant_scale=profile.formant_scale * (1 + profile.ensemble_formant_spread * offset))
        total = total + _voice_layer(layer, vowel, noisy, pitch_step, seconds)
    return _lofi(_normalize(total), profile)


def _voice_layer(profile, vowel, noisy, pitch_step, seconds):
    """최대치 1의 float64 음절 한 겹. 배음마다 성도 공명 크기를 곱하는 가산 합성이다."""
    count = max(1, round(VOICE_SAMPLE_RATE_HZ * seconds))
    rng = np.random.default_rng(_seed(profile.name, vowel, noisy, pitch_step, count))
    time = np.arange(count) / VOICE_SAMPLE_RATE_HZ
    position = np.arange(count) / count
    f0_hz = profile.pitch_hz * pitch_ratio(profile, pitch_step)
    # 비브라토와 느린 흔들림. 위상은 음절마다 달라 같은 모음도 기계처럼 반복되지 않는다.
    drift = np.interp(position, np.linspace(0, 1, 4), rng.uniform(-1, 1, 4))
    wobble = profile.pitch_wobble * (np.sin(2 * np.pi * VIBRATO_HZ * time + rng.uniform(0, 2 * np.pi)) + drift) / 2
    phase = np.cumsum(2 * np.pi * f0_hz * (1 - PITCH_GLIDE_RATIO * position) * (1 + wobble) / VOICE_SAMPLE_RATE_HZ)
    harmonics = np.arange(1, max(2, int(HARMONIC_LIMIT_HZ / f0_hz)) + 1)
    freqs = harmonics * f0_hz
    target = _resonance(freqs, VOWEL_FORMANTS_HZ[vowel], profile.formant_scale)
    source = harmonics ** -profile.spectral_tilt
    transition_count = round(VOICE_SAMPLE_RATE_HZ * profile.transition_seconds)
    if transition_count:
        # 자음 위치의 중립 공명에서 모음 공명으로 미끄러진다.
        start = _resonance(freqs, NEUTRAL_FORMANTS_HZ, profile.formant_scale)
        blend = np.clip(np.arange(count) / transition_count, 0, 1)
        amplitudes = (start[:, None] * (1 - blend) + target[:, None] * blend) * source[:, None]
    else:
        amplitudes = (target * source)[:, None]
    offsets = rng.uniform(0, 2 * np.pi, len(harmonics))
    voiced = _normalize((amplitudes * np.sin(harmonics[:, None] * phase[None, :] + offsets[:, None])).sum(axis=0))
    if profile.breath:
        spectrum = np.fft.rfft(rng.standard_normal(count))
        bins = np.fft.rfftfreq(count, 1 / VOICE_SAMPLE_RATE_HZ)
        aspiration = _normalize(np.fft.irfft(spectrum * _resonance(bins, VOWEL_FORMANTS_HZ[vowel],
                                                                    profile.formant_scale), count))
        voiced = voiced + profile.breath * aspiration
    noise_count = min(count - 1, round(VOICE_SAMPLE_RATE_HZ * profile.consonant_seconds)) if noisy else 0
    attack_count = max(1, round(VOICE_SAMPLE_RATE_HZ * ATTACK_SECONDS))
    release_count = max(1, round(count * profile.release_ratio))
    index = np.arange(count)
    rise = np.clip((index - noise_count // 2) / attack_count, 0, 1)
    fall = np.clip((count - 1 - index) / release_count, 0, 1)
    gate = np.sin(rise * np.pi / 2) ** 2 * np.sin(fall * np.pi / 2) ** 2
    samples = _normalize(voiced) * gate
    if noise_count:
        burst = np.diff(rng.standard_normal(noise_count + 1))
        samples[:noise_count] += 0.35 * burst * np.exp(-np.arange(noise_count) / (noise_count / 3))
    return _normalize(samples)


def _lofi(samples, profile):
    """샘플 유지와 진폭 양자화로 옛 게임기 음색을 만든다."""
    if profile.lofi_hold > 1:
        held = samples[::profile.lofi_hold]
        samples = np.repeat(held, profile.lofi_hold)[:len(samples)]
    if profile.lofi_bits < 16:
        levels = 2 ** (profile.lofi_bits - 1)
        samples = np.round(samples * levels) / levels
    return samples


def synthesize_radio_cue(radio, closing):
    """송신 시작(클릭+밝은 스퀠치 '치익')과 끝(잡음 꼬리+클릭). 최대치 1."""
    seconds = radio.close_seconds if closing else radio.open_seconds
    count = max(2, round(VOICE_SAMPLE_RATE_HZ * seconds))
    rng = np.random.default_rng(_seed("radio", closing, count))
    time = np.arange(count) / VOICE_SAMPLE_RATE_HZ
    if closing:
        burst = np.clip(time / 0.006, 0, 1) * np.exp(-time / (seconds * 0.45))
        noise = rng.standard_normal(count)
    else:
        # 치익: 빠르게 솟아 잠깐 유지한 뒤 잦아든다. 차분해 고역을 강조한다.
        hold_seconds = seconds * 0.35
        burst = np.clip(time / 0.004, 0, 1) * np.where(
            time < hold_seconds, 1.0, np.exp(-(time - hold_seconds) / (seconds * 0.25)))
        noise = np.diff(rng.standard_normal(count + 1))
    samples = noise * burst * 0.5
    click_count = min(count, round(VOICE_SAMPLE_RATE_HZ * 0.0015))
    click = np.linspace(1, -0.6, click_count)
    if closing:
        samples[-click_count:] += click
    else:
        samples[:click_count] += click
    return _radio_color(_normalize(samples), radio, _seed("radio_color", closing))


def to_pcm(samples, peak, gain):
    """float 최대치 1 → 16비트 모노 리틀엔디언 PCM."""
    return np.round(samples * 32767 * peak * gain).astype("<i2").tobytes()


class AdvVoice:
    """화자 한 명의 음절 PCM을 글자 속도·음량별로 캐시한다. 재생 장치는 다루지 않는다."""

    def __init__(self, profile, radio):
        self.profile = profile
        self.radio = radio
        self.seconds = profile.syllable_seconds[1]
        self.gain = 1.0
        self._cache = {}

    def configure(self, chars_per_second, gain):
        """글자 간격에 맞춘 음절 길이와 0~1 음량을 정한다. 바뀌면 캐시를 비운다."""
        if not 0 <= gain <= 1:
            raise ValueError("음성 음량 배율은 0~1이어야 한다.")
        low, high = self.profile.syllable_seconds
        seconds = min(high, max(low, 1 / chars_per_second))
        if (seconds, gain) != (self.seconds, self.gain):
            self.seconds, self.gain = seconds, gain
            self._cache.clear()

    def line_buffers(self, text, first, last, *, radio=False):
        """`text[first:last]`에서 울릴 글자마다 PCM 하나. `blip_every`가 N이면 소리 나는 글자 N개에 하나다."""
        steps = len(self.profile.pitch_steps)
        blip = self.profile.blip_vowel
        every = self.profile.blip_every
        # 대사 처음부터 센 소리 나는 글자 순번으로 N개마다 울린다. 글자가 나뉘어 들어와도 같은 글자에서 울린다.
        voiced = sum(syllable_at(text, index, steps) is not None for index in range(first)) if every > 1 else 0
        buffers = []
        for index in range(first, last):
            syllable = syllable_at(text, index, steps)
            if syllable is None:
                continue
            voiced += 1
            if (voiced - 1) % every == 0:
                # 단일 블립은 소리 나는 글자인지만 보고 같은 음을 쓴다.
                buffers.append(self._syllable(blip, False, 0, radio) if blip else self._syllable(*syllable, radio))
        return buffers

    def warm(self, chars_per_second, gain):
        """단일 블립과 송신음을 미리 만들어 첫 대사에서 프레임이 끊기지 않게 한다. 음절 모드는 미리 만들지 않는다."""
        self.configure(chars_per_second, gain)
        if self.profile.blip_vowel:
            for radio in (False, True):
                self._syllable(self.profile.blip_vowel, False, 0, radio)
        self.radio_cue(False)
        self.radio_cue(True)

    def radio_cue(self, closing):
        key = ("cue", closing)
        if key not in self._cache:
            self._cache[key] = to_pcm(synthesize_radio_cue(self.radio, closing), self.radio.click_peak, self.gain)
        return self._cache[key]

    def _syllable(self, vowel, noisy, pitch_step, radio):
        key = (vowel, noisy, pitch_step, radio)
        pcm = self._cache.get(key)
        if pcm is None:
            samples = synthesize_syllable(self.profile, vowel, noisy, pitch_step, self.seconds)
            if radio:
                samples = _radio_color(samples, self.radio, _seed(*key))
            pcm = to_pcm(samples, self.radio.peak if radio else self.profile.peak, self.gain)
            self._cache[key] = pcm
        return pcm


def load_adv_voices(path):
    """화자명→AdvVoice. 같은 프로필을 쓰는 화자는 같은 객체와 캐시를 공유한다."""
    by_speaker, radio = load_voice_profiles(path)
    voices = {}
    return {speaker: voices.setdefault(profile.name, AdvVoice(profile, radio))
            for speaker, profile in by_speaker.items()}
