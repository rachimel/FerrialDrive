"""ADV 인물 음성의 글자→음절 매핑, PCM 규격, 무전 효과와 재생기 연결을 확인한다."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ferrial_drive.audio.adv_voice import (  # noqa: E402
    VOICE_SAMPLE_RATE_HZ, load_adv_voices, load_voice_profiles, syllable_at,
)

CONFIG_PATH = ROOT / "game" / "adv_voices.json"


def low_band_ratio(pcm, cutoff_hz=250):
    samples = np.frombuffer(pcm, "<i2").astype(float)
    power = np.abs(np.fft.rfft(samples)) ** 2
    freqs = np.fft.rfftfreq(len(samples), 1 / VOICE_SAMPLE_RATE_HZ)
    return power[freqs < cutoff_hz].sum() / power.sum()


class SyllableMappingTest(unittest.TestCase):
    def test_hangul_uses_medial_vowel_and_noisy_onset(self):
        cases = {"가": ("a", False), "고": ("o", False), "그": ("eu", False), "시": ("i", True),
                 "처": ("eo", True), "해": ("e", True), "뭐": ("eo", False)}
        for char, expected in cases.items():
            self.assertEqual(syllable_at(char, 0, 5)[:2], expected, char)

    def test_latin_consonant_follows_word_vowel(self):
        self.assertEqual(syllable_at("rookie", 0, 5)[:2], ("o", False))
        self.assertEqual(syllable_at("st", 0, 5)[:2], ("eo", True))

    def test_spaces_and_marks_are_silent(self):
        for char in " .,?!…—\"'":
            self.assertIsNone(syllable_at(char, 0, 5), char)

    def test_question_raises_and_period_lowers_last_syllable(self):
        self.assertEqual(syllable_at("됐나?", 1, 5)[2], 4)
        self.assertEqual(syllable_at("한다.", 1, 5)[2], 0)


class AdvVoiceTest(unittest.TestCase):
    def setUp(self):
        self.voices = load_adv_voices(CONFIG_PATH)
        self.voice = self.voices["로제"]

    def test_rose_speakers_share_one_voice(self):
        for speaker in ("로제", "로제(통신)", "여성", "Rose", "Rose (Comms)", "Woman"):
            self.assertIs(self.voices[speaker], self.voice)
        self.assertNotIn("주인공", self.voices)

    def test_syllable_length_follows_text_speed_within_limits(self):
        low, high = self.voice.profile.syllable_seconds
        self.voice.configure(80, 1.0)
        self.assertEqual(self.voice.seconds, low)
        self.voice.configure(38, 1.0)
        self.assertAlmostEqual(self.voice.seconds, max(low, min(high, 1 / 38)))
        pcm = self.voice.line_buffers("가", 0, 1)[0]
        self.assertEqual(len(pcm), round(VOICE_SAMPLE_RATE_HZ * self.voice.seconds) * 2)

    def test_one_buffer_per_voiced_character(self):
        self.voice.configure(38, 1.0)
        self.assertEqual(len(self.voice.line_buffers("좋아, 신병.", 0, 7)), 4)

    def test_gain_scales_peak(self):
        self.voice.configure(38, 1.0)
        full = np.abs(np.frombuffer(self.voice.line_buffers("아", 0, 1)[0], "<i2")).max()
        self.assertLessEqual(full, round(32767 * self.voice.profile.peak) + 1)
        self.voice.configure(38, 0.0)
        self.assertEqual(np.abs(np.frombuffer(self.voice.line_buffers("아", 0, 1)[0], "<i2")).max(), 0)

    def test_lofi_holds_and_quantizes_samples(self):
        from ferrial_drive.audio.adv_voice import synthesize_syllable
        profile = self.voice.profile
        samples = synthesize_syllable(profile, "a", False, 0, 0.03)
        if profile.lofi_bits < 16:
            self.assertLessEqual(len(np.unique(samples)), 2 ** profile.lofi_bits + 1)
        if profile.lofi_hold > 1:
            self.assertTrue(np.all(samples[:profile.lofi_hold] == samples[0]))

    def test_same_text_gives_same_sound(self):
        self.voice.configure(38, 1.0)
        first = self.voice.line_buffers("준비됐나?", 0, 5)
        self.voice._cache.clear()
        self.assertEqual(first, self.voice.line_buffers("준비됐나?", 0, 5))

    def test_radio_removes_low_band(self):
        self.voice.configure(18, 1.0)
        plain = self.voice.line_buffers("오", 0, 1)[0]
        radio = self.voice.line_buffers("오", 0, 1, radio=True)[0]
        self.assertGreater(low_band_ratio(plain), 0.05)
        self.assertLess(low_band_ratio(radio), low_band_ratio(plain) / 5)
        for closing in (False, True):
            self.assertGreater(len(self.voice.radio_cue(closing)), 0)

    def test_duplicate_speaker_is_rejected(self):
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        data["voices"]["copy"] = dict(data["voices"]["rose"])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "voices.json"
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_voice_profiles(path)


class FakeBeep:
    def __init__(self):
        self.queued = []

    def queue(self, buffers, *, max_backlog_seconds=None):
        self.queued.append((tuple(buffers), max_backlog_seconds))


class AdvApplicationVoiceTest(unittest.TestCase):
    def setUp(self):
        from ferrial_drive.ui.adv_application import AdvApplication
        self.app = AdvApplication("ko", mute=True)
        self.app.beep = FakeBeep()
        self.app.voices = load_adv_voices(CONFIG_PATH)
        self.app.comm_speakers = frozenset({"로제(통신)"})

    def play(self, speaker, text, steps):
        beat = SimpleNamespace(speaker=speaker, text=text)
        voice = self.app.voices[speaker]
        bounds = [0, *steps]
        for first, last in zip(bounds, bounds[1:]):
            self.app._play_voice(voice, beat, first, last, 38)
        return voice

    def test_comm_line_opens_and_closes_radio_once(self):
        voice = self.play("로제(통신)", "좋아. 간다.", [2, 5, 7])
        cues = [buffers for buffers, limit in self.app.beep.queued if limit is None]
        self.assertEqual(cues, [(voice.radio_cue(False),), (voice.radio_cue(True),)])
        self.assertEqual(self.app.beep.queued[0][0], (voice.radio_cue(False),))
        self.assertEqual(self.app.beep.queued[-1][0], (voice.radio_cue(True),))

    def test_face_to_face_line_has_no_radio_cue(self):
        self.play("로제", "좋아. 간다.", [3, 7])
        self.assertTrue(all(limit is not None for _, limit in self.app.beep.queued))

    def test_training_comm_window_uses_radio_for_any_rose_line(self):
        self.app.comm_portrait = True
        voice = self.play("로제", "좋아.", [3])
        self.assertEqual(self.app.beep.queued[0][0], (voice.radio_cue(False),))


if __name__ == "__main__":
    unittest.main()
