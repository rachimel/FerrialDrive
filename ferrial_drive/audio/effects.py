"""효과음 뱅크의 PCM을 공유하고 miniaudio에서 음성별 피치와 게인을 적용한다."""

import json
from math import exp, isfinite
from pathlib import Path
from random import Random
from time import perf_counter
import warnings

from .mixer import MiniAudioMixer


class SoundEffects:
    def __init__(self, bank_path, directory, *, volume=0.4, channels=24, seed=31, user_bank=None,
                 warn_missing_files=True, offline=False,
                 event_gains=None, sample_gains=None, tail_mix_budgets=None):
        self.mixer = None
        self.sounds = {}
        self.voices = {}
        self.channels = ()
        self.random = Random(seed)
        self.previous_choices = {}
        self.play_serial = 0
        # 진행 중인 덕킹: (대상 사건, 최소 배율, 시작 시각, 유지 끝 시각, 내려가는 시간, 돌아오는 시간)
        self.ducks = []
        self.time_seconds = 0.0
        self.last_played = {}
        self.play_counts = {}
        self.layer_counts = {}
        self.dropped_layers = 0
        self.start_max_ms = 0
        self.disabled_reason = None
        self.volume = volume
        self.event_gains = dict(event_gains or {})
        self.sample_gains = dict(sample_gains or {})
        self.tail_mix_budgets = dict(tail_mix_budgets or {})
        if any(type(value) not in (int, float) or not isfinite(value) or value < 0
               for value in (*self.event_gains.values(), *self.sample_gains.values())):
            raise ValueError("이벤트·샘플 게인은 0 이상의 유한값이어야 한다.")
        if any(type(value) not in (int, float) or not 0 < value <= 1
               for value in self.tail_mix_budgets.values()):
            raise ValueError("샘플별 게인 합 기준은 0 초과 1 이하여야 한다.")
        self.rate_multiplier = 1.0
        self.bank = json.loads(Path(bank_path).read_text(encoding="utf-8"))["events"]
        user_files = {}
        if user_bank is not None and Path(user_bank).is_file():
            selected = json.loads(Path(user_bank).read_text(encoding="utf-8"))
            self.bank.update(selected.get("events", {}))
            replacements = selected.get("replace_files", {})
            for row in self.bank.values():
                for layer in row["layers"]:
                    files = []
                    for name in layer["files"]:
                        replacement = replacements.get(name, name)
                        files.extend(replacement if isinstance(replacement, list) else [replacement])
                    layer["files"] = list(dict.fromkeys(files))
            user_files = {name: Path(user_bank).parent / value for name, value in selected.get("files", {}).items()}
        if not 0 <= volume <= 1 or type(channels) is not int or channels < 1:
            raise ValueError("음량은 0~1, 채널 수는 양수 정수여야 한다.")
        try:
            self.mixer = MiniAudioMixer(offline)
            files = {name for row in self.bank.values() for layer in row["layers"] for name in layer["files"]}
            for name in sorted(files):
                path = user_files.get(name, Path(directory) / name)
                if not path.is_file():
                    raise FileNotFoundError(f"효과음이 없다: {path}. sound-effects 준비 명령을 실행한다.")
                self.sounds[name] = self.mixer.load(path)
            self.channels = tuple(range(channels))
        except OSError as error:
            self.close()
            self.disabled_reason = f"효과음을 비활성화한다: {error}"
            if warn_missing_files or not isinstance(error, FileNotFoundError):
                warnings.warn(self.disabled_reason, RuntimeWarning)

    def update(self, delta_seconds):
        if not isfinite(delta_seconds) or delta_seconds < 0:
            raise ValueError("갱신 시간은 0 이상의 유한한 초 단위다.")
        self.time_seconds += delta_seconds
        self._collect()
        if self.tail_mix_budgets:
            self._update_tail_volumes(delta_seconds)
        if self.ducks or any("duck_applied" in voice for voice in self.voices.values()):
            self._update_ducking()

    def duck_scale(self, name):
        """진행 중인 덕킹이 사건 name에 거는 음량 배율. 겹치면 가장 낮은 배율을 쓴다."""
        scale = 1.0
        now = self.time_seconds
        for targets, gain, start, hold_end, attack, release in self.ducks:
            if name not in targets:
                continue
            if now < hold_end:
                depth = min(1.0, (now - start) / attack) if attack > 0 else 1.0
            else:
                depth = max(0.0, 1 - (now - hold_end) / release) if release > 0 else 0.0
            scale = min(scale, 1 - (1 - gain) * depth)
        return scale

    def _update_ducking(self):
        now = self.time_seconds
        self.ducks = [duck for duck in self.ducks if now < duck[3] + duck[5]]
        for voice in self.voices.values():
            # 꼬리 음량 기준이 관리하는 소리는 그 계산과 충돌하지 않도록 덕킹하지 않는다.
            if "tail_sample" in voice or "volume" not in voice:
                continue
            scale = self.duck_scale(voice["event"])
            applied = voice.get("duck_applied", 1.0)
            if abs(scale - applied) < 1e-3:
                continue
            if scale >= 1 - 1e-3:
                voice.pop("duck_applied", None)
                scale = 1.0
            else:
                voice["duck_applied"] = scale
            self.mixer.lib.fd_volume(voice["handle"], min(128, round(voice["volume"] * scale)) / 128)

    def _update_tail_volumes(self, delta_seconds):
        groups = {}
        for channel, voice in self.voices.items():
            if "tail_sample" in voice:
                groups.setdefault(voice["tail_sample"], []).append((channel, voice))
        for sample, voices in groups.items():
            # 한 번의 play 호출이 시작한 레이어 전체를 가장 새 소리로 보고 함께 원래 음량을 유지한다.
            newest_play = voices[-1][1]["play_serial"]
            newest_volume = sum(voice["base_volume"] for _, voice in voices if voice["play_serial"] == newest_play)
            old_volume = sum(voice["base_volume"] for _, voice in voices if voice["play_serial"] != newest_play)
            available = max(0, 128 * self.tail_mix_budgets[sample] - newest_volume)
            tail_scale = min(1, available / max(1, old_volume))
            for channel, voice in voices:
                target = voice["base_volume"] * (1 if voice["play_serial"] == newest_play else tail_scale)
                current = voice["current_volume"]
                ramp_seconds = 0.015 if target < current else 0.09
                volume = target + (current - target) * exp(-delta_seconds / ramp_seconds)
                voice["current_volume"] = volume
                if round(volume) != round(current):
                    self.mixer.lib.fd_volume(voice["handle"], round(volume) / 128)

    def _collect(self):
        for channel, voice in list(self.voices.items()):
            if not self.mixer.lib.fd_playing(voice["handle"]):
                self._release(channel)

    def _release(self, channel):
        voice = self.voices.pop(channel)
        self.mixer.lib.fd_release(voice["handle"])

    def play(self, name, *, energy_level=1, gain=1, rate=1, loop=False):
        if type(energy_level) is not int or not 1 <= energy_level <= 3:
            raise ValueError("에너지 레벨은 1~3 정수다.")
        if not isfinite(gain) or not 0 <= gain <= 1 or not isfinite(rate) or not 0.5 <= rate <= 2:
            raise ValueError("음량은 0~1, 재생률은 0.5~2의 유한값이다.")
        event_gain = self.event_gains.get(name, 1)
        if not self.sounds or name not in self.bank or gain == 0 or event_gain == 0:
            return False
        self._collect()
        cooldown = self.bank[name].get("cooldown_seconds", 0)
        if self.time_seconds - self.last_played.get(name, -float("inf")) < cooldown:
            return False
        played = False
        self.play_serial += 1
        # 이번 재생에서 레이어별로 고른 파일 순번. follow_layer가 있는 레이어는 지정 레이어와 같은 순번을 쓴다.
        chosen = {}
        for index, layer in enumerate(self.bank[name]["layers"]):
            key = (name, index)
            layer_cooldown = layer.get("cooldown_seconds", 0)
            if layer_cooldown and self.time_seconds - self.last_played.get(key, -float("inf")) < layer_cooldown:
                continue
            layer_gain = event_gain * layer.get("volume", 1) * layer.get("volume_by_level", [1, 1, 1])[energy_level-1]
            if layer_gain <= 0:
                continue
            channel = next((value for value in self.channels if value not in self.voices), None)
            if channel is None:
                self.dropped_layers += 1
                continue
            follow = layer.get("follow_layer")
            if follow is not None and follow in chosen:
                selected = layer["files"][min(chosen[follow], len(layer["files"]) - 1)]
            else:
                choices = [item for item in layer["files"] if item != self.previous_choices.get(key)] or layer["files"]
                selected = self.random.choice(choices)
            self.previous_choices[key] = selected
            chosen[index] = layer["files"].index(selected)
            layer_gain *= self.sample_gains.get(selected, 1)
            if layer_gain == 0:
                continue
            jitter = layer.get("rate_jitter", 0)
            playback_rate = rate * layer.get("rate", 1) * layer.get("rate_by_level", [1, 1, 1])[energy_level-1]
            multiplier = self.rate_multiplier if self.bank[name].get("follow_rate_multiplier", True) else 1
            playback_rate *= self.random.uniform(1-jitter, 1+jitter) * multiplier
            playback_rate = min(2, max(.5, playback_rate))
            volume = min(128, round(128 * self.volume * gain * layer_gain))
            fade_ms = round(self.bank[name].get("fade_in_seconds", .04) * 1000) if loop else 0
            duck = self.duck_scale(name) if self.ducks else 1.0
            started = perf_counter()
            handle = self.mixer.play(self.sounds[selected], playback_rate, round(volume * duck), loop, fade_ms)
            self.start_max_ms = max(self.start_max_ms, (perf_counter() - started) * 1000)
            if not handle:
                self.dropped_layers += 1
                continue
            self.voices[channel] = {"event": name, "loop": loop, "gain": layer_gain, "handle": handle, "volume": volume}
            if duck < 1:
                self.voices[channel]["duck_applied"] = duck
            # 기준 키는 파일명 또는 사건명이다. 사건명이면 같은 사건의 서로 다른 변주 파일이 한 기준을 공유한다.
            tail_key = selected if selected in self.tail_mix_budgets else name if name in self.tail_mix_budgets else None
            if not loop and tail_key is not None:
                self.voices[channel].update(tail_sample=tail_key, base_volume=volume, current_volume=volume,
                                            play_serial=self.play_serial)
            if layer_cooldown:
                self.last_played[key] = self.time_seconds
            self.layer_counts[selected] = self.layer_counts.get(selected, 0) + 1
            played = True
        if played:
            self.last_played[name] = self.time_seconds
            self.play_counts[name] = self.play_counts.get(name, 0) + 1
            duck = self.bank[name].get("duck")
            if duck:
                # 이 소리가 들리도록 지정한 다른 사건(대시 분사·마찰·휘두르기 등)을 잠시 낮춘다.
                gain = duck.get("gain", .5)
                if not 0 <= gain <= 1:
                    raise ValueError("덕킹 배율은 0~1이어야 한다.")
                now = self.time_seconds
                self.ducks.append((frozenset(duck["events"]), gain, now, now + duck.get("hold_seconds", .12),
                                   duck.get("attack_seconds", .015), duck.get("release_seconds", .2)))
                self._update_ducking()
        return played

    def set_volume(self, volume):
        """진행 중인 페이드를 정지하고 다음 재생부터 새 음량을 적용한다."""
        if not 0 <= volume <= 1:
            raise ValueError("음량은 0~1이어야 한다.")
        if self.volume == volume:
            return
        self.stop()
        self.volume = volume

    def set_rate_multiplier(self, rate):
        """신규 효과음과 지속음의 재생률을 전환한다. 지속음은 다음 갱신에 재시작한다."""
        if not isfinite(rate) or not .5 <= rate <= 2:
            raise ValueError("효과음 재생률 배율은 0.5~2여야 한다.")
        if rate != self.rate_multiplier:
            for channel, voice in list(self.voices.items()):
                if voice["loop"]:
                    self._release(channel)
            self._collect()
            self.rate_multiplier = rate

    def set_loop(self, name, enabled, *, gain=1):
        active = [(channel, voice) for channel, voice in self.voices.items()
                  if voice["event"] == name and voice["loop"]]
        if not enabled:
            for channel, voice in active:
                self.mixer.lib.fd_fade_out(voice["handle"], round(self.bank[name].get("fade_out_seconds", 0.07)*1000))
                voice["loop"] = False
        elif not active:
            self.play(name, gain=gain, loop=True)
        else:
            for channel, voice in active:
                voice["volume"] = min(128, round(128 * self.volume * gain * voice["gain"]))
                scale = voice.get("duck_applied", 1.0)
                self.mixer.lib.fd_volume(voice["handle"], min(128, round(voice["volume"] * scale)) / 128)

    def stop(self):
        for channel in list(self.voices):
            self._release(channel)

    def reset(self):
        self.stop()
        self.last_played.clear()

    def close(self):
        self.stop()
        self.channels = ()
        for address, _ in self.sounds.values():
            self.mixer.lib.fd_free_sample(address)
        self.sounds.clear()
        if self.mixer is not None:
            self.mixer.close()
