"""ADV 슬롯과 읽은 위치, 독립 실행 설정을 저장한다."""

import json
import os
import re
from dataclasses import asdict
from pathlib import Path
from tempfile import NamedTemporaryFile

from .adv_scene import (
    ADV_AUTO_LINE_SECONDS, ADV_TEXT_SPEEDS, DEFAULT_ADV_AUTO_SPEED, DEFAULT_ADV_TEXT_SPEED,
    AdvDialogueStyle, AdvPlayback, AdvPreferences, AdvScene, AdvSkipOptions,
)


class AdvStorage:
    slots = ("1", "2", "3")
    quick_slot = "quick"
    # 맵 훈련 체크포인트가 자동으로 쓰는 슬롯. 불러오기 화면에만 보인다.
    auto_slot = "auto"

    def __init__(self, directory: Path, scene: AdvScene, *, scenes=None):
        self.directory = directory
        self.scene = scene
        self.campaign = scenes is not None
        self.scenes = {scene.scene_id: scene} if scenes is None else scenes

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
        if slot not in (*self.slots, self.quick_slot, self.auto_slot):
            raise ValueError("ADV 저장 슬롯 번호 오류")
        return f"slot_{slot}"

    def save(self, slot, playback: AdvPlayback):
        self._write(self._slot_name(slot), {
            "scene": playback.scene.scene_id,
            "revision": playback.scene.revision,
            "language": playback.language,
            "position": playback.position,
            "flags": sorted(playback.flags),
        })

    def load(self, slot):
        record = self._read(self._slot_name(slot))
        if record is None:
            return None
        language = record.get("language")
        scene_id = record.get("scene")
        scene = self.scenes.get(scene_id) if isinstance(scene_id, str) else None
        flags = record.get("flags", [])
        if (scene is None or not isinstance(language, str) or language not in scene.scripts
                or not isinstance(flags, list) or any(not isinstance(flag, str) or not re.fullmatch(r"[a-z0-9_]+", flag) for flag in flags)):
            raise ValueError("현재 장면과 호환되지 않는 ADV 저장 파일")
        position = scene.position_from_revision(record.get("revision"), record.get("position"))
        return AdvPlayback(scene, language, position=position, flags=flags)

    def read_count(self, language, flags=()):
        name = f"read_{self.scene.scene_id}_{language}" if self.campaign else f"read_{language}"
        record = self._read(name) or {}
        routes = record.get("routes", {})
        if self.campaign:
            count = routes.get(",".join(sorted(flags)), 0) if isinstance(routes, dict) else 0
        else:
            count = record.get("count", 0)
        try:
            return self.scene.position_from_revision(record.get("revision"), count)
        except ValueError:
            return 0

    def save_read_count(self, language, count, flags=()):
        if count <= self.read_count(language, flags):
            return
        if not self.campaign:
            self._write(f"read_{language}", {"revision": self.scene.revision, "count": count})
            return
        name = f"read_{self.scene.scene_id}_{language}"
        record = self._read(name) or {}
        routes = record.get("routes", {})
        converted = {}
        if isinstance(routes, dict):
            for route, saved_count in routes.items():
                try:
                    converted[route] = self.scene.position_from_revision(record.get("revision"), saved_count)
                except ValueError:
                    continue
        routes = converted
        routes[",".join(sorted(flags))] = count
        self._write(name, {"revision": self.scene.revision, "routes": routes})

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

    def load_preferences(self):
        return AdvPreferences(self.load_options(), self.load_text_speed(), self.load_auto_speed(),
                              self.load_dialogue_style())
