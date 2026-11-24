"""독립 ADV 슬롯, 언어별 읽은 위치 및 스킵 설정 저장."""

import json
import os
from dataclasses import asdict
from pathlib import Path
from tempfile import NamedTemporaryFile

from .adv_scene import (
    ADV_AUTO_LINE_SECONDS, ADV_TEXT_SPEEDS, DEFAULT_ADV_AUTO_SPEED, DEFAULT_ADV_TEXT_SPEED,
    AdvDialogueStyle, AdvPlayback, AdvScene, AdvSkipOptions,
)


class AdvStorage:
    slots = ("1", "2", "3")
    quick_slot = "quick"

    def __init__(self, directory: Path, scene: AdvScene):
        self.directory = directory
        self.scene = scene

    def _read(self, name):
        try:
            value = json.loads((self.directory / f"{name}.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        if not isinstance(value, dict):
            raise ValueError("ADV 저장 파일 형식 오류")
        return value

    def _write(self, name, value):
        self.directory.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.directory, suffix=".tmp", delete=False
            ) as stream:
                temporary = Path(stream.name)
                json.dump(value, stream, ensure_ascii=False)
                stream.write("\n")
            os.replace(temporary, self.directory / f"{name}.json")
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _slot_name(self, slot):
        if slot not in (*self.slots, self.quick_slot):
            raise ValueError("ADV 저장 슬롯 번호 오류")
        return f"slot_{slot}"

    def save(self, slot, playback: AdvPlayback):
        self._write(self._slot_name(slot), {
            "scene": self.scene.scene_id,
            "revision": self.scene.revision,
            "language": playback.language,
            "position": playback.position,
        })

    def load(self, slot):
        record = self._read(self._slot_name(slot))
        if record is None:
            return None
        language = record.get("language")
        if (record.get("scene") != self.scene.scene_id or record.get("revision") != self.scene.revision
                or not isinstance(language, str) or language not in self.scene.scripts):
            raise ValueError("현재 장면과 호환되지 않는 ADV 저장 파일")
        return AdvPlayback(self.scene, language, position=record.get("position"))

    def read_count(self, language):
        record = self._read(f"read_{language}") or {}
        count = record.get("count", 0)
        if record.get("revision") == self.scene.revision and type(count) is int and count >= 0:
            return count
        return 0

    def save_read_count(self, language, count):
        if count > self.read_count(language):
            self._write(f"read_{language}", {"revision": self.scene.revision, "count": count})

    def load_options(self):
        values = self._read("skip_options") or {}
        return AdvSkipOptions(**{
            key: values.get(key) is True for key in ("unread", "live2d", "voice")
        })

    def save_options(self, options: AdvSkipOptions):
        self._write("skip_options", asdict(options))

    def load_text_speed(self):
        speed = (self._read("text_speed") or {}).get("speed")
        return speed if isinstance(speed, str) and speed in ADV_TEXT_SPEEDS else DEFAULT_ADV_TEXT_SPEED

    def save_text_speed(self, speed):
        if speed not in ADV_TEXT_SPEEDS:
            raise ValueError("ADV 대사 표시 속도 오류")
        self._write("text_speed", {"speed": speed})

    def load_auto_speed(self):
        speed = (self._read("auto_speed") or {}).get("speed")
        return speed if isinstance(speed, str) and speed in ADV_AUTO_LINE_SECONDS else DEFAULT_ADV_AUTO_SPEED

    def save_auto_speed(self, speed):
        if speed not in ADV_AUTO_LINE_SECONDS:
            raise ValueError("ADV 자동 진행 속도 오류")
        self._write("auto_speed", {"speed": speed})

    def load_dialogue_style(self):
        values = self._read("dialogue_style") or {}
        return AdvDialogueStyle(**{
            field: values[field] for field in ("font", "font_size", "transparency_percent") if field in values
        })

    def save_dialogue_style(self, style: AdvDialogueStyle):
        self._write("dialogue_style", asdict(style))
