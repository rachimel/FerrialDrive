"""언어별 ADV 재생 데이터와 장면 진행 상태."""

import json
from dataclasses import dataclass
from pathlib import Path


ADV_TEXT_SPEEDS = {"slow": 18, "normal": 38, "fast": 80, "none": None}
DEFAULT_ADV_TEXT_SPEED = "normal"
ADV_AUTO_LINE_SECONDS = {"fast": 2.0, "normal": 3.0, "slow": 4.0}
DEFAULT_ADV_AUTO_SPEED = "normal"
ADV_DIALOGUE_FONTS = {"suite": "SUITE", "s_core_dream": "S-Core Dream"}
ADV_DIALOGUE_FONT_SIZE_RANGE = (18, 64)


@dataclass(frozen=True)
class AdvBeat:
    kind: str
    text: str
    speaker: str = ""


@dataclass(frozen=True)
class AdvScene:
    scene_id: str
    revision: int
    scripts: dict[str, tuple[AdvBeat, ...]]

    @classmethod
    def load(cls, path: Path):
        document = json.loads(path.read_text(encoding="utf-8"))
        scripts = {}
        for language, rows in document["scripts"].items():
            beats = tuple(AdvBeat(**row) for row in rows)
            if not beats or any(
                beat.kind not in {"cue", "narration", "quote", "dialogue"}
                or not isinstance(beat.text, str) or not beat.text.strip()
                or not isinstance(beat.speaker, str)
                or (beat.kind == "dialogue" and not beat.speaker.strip())
                for beat in beats
            ):
                raise ValueError(f"ADV 재생 데이터 오류 ({language})")
            scripts[language] = beats
        return cls(document["id"], document["revision"], scripts)


@dataclass(frozen=True)
class AdvSkipOptions:
    unread: bool = False
    live2d: bool = False
    voice: bool = False


@dataclass(frozen=True)
class AdvDialogueStyle:
    font: str = "suite"
    font_size: int = 40
    transparency_percent: int = 0

    def __post_init__(self):
        if not isinstance(self.font, str) or not (
            self.font in ADV_DIALOGUE_FONTS or self.font.startswith("windows:") and len(self.font) > 8
        ):
            raise ValueError("ADV 대화 글꼴 오류")
        minimum, maximum = ADV_DIALOGUE_FONT_SIZE_RANGE
        if type(self.font_size) is not int or not minimum <= self.font_size <= maximum:
            raise ValueError("ADV 대화 글꼴 크기 오류")
        if type(self.transparency_percent) is not int or not 0 <= self.transparency_percent <= 100:
            raise ValueError("ADV 대화창 투명도 오류")


class AdvPlayback:
    def __init__(self, scene: AdvScene, language: str, *, position: int = 0, read_count: int = 0):
        self.scene = scene
        self.language = language
        self.beats = scene.scripts[language]
        if type(position) is not int or not 0 <= position <= len(self.beats):
            raise ValueError("ADV 재생 위치가 장면 범위를 벗어났다.")
        self.position = position
        self.read_count = max(position, min(len(self.beats), read_count))

    @property
    def current(self):
        if self.position < len(self.beats):
            return self.beats[self.position]
        return None

    @property
    def backlog(self):
        return self.beats[:self.position + 1]

    def advance(self):
        if self.current is not None:
            self.position += 1
            self.read_count = max(self.read_count, self.position)

    def can_skip(self, options: AdvSkipOptions, *, live2d_active=False, voice_active=False):
        return (
            self.current is not None
            and (options.unread or self.position < self.read_count)
            and (options.live2d or not live2d_active)
            and (options.voice or not voice_active)
        )
