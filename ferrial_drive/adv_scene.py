"""언어별 ADV 재생 데이터와 장면 진행 상태."""

import json
import re
from dataclasses import dataclass
from pathlib import Path


ADV_TEXT_SPEEDS = {"slow": 18, "normal": 38, "fast": 80, "none": None}
DEFAULT_ADV_TEXT_SPEED = "normal"
ADV_AUTO_LINE_SECONDS = {"fast": 2.0, "normal": 3.0, "slow": 4.0}
DEFAULT_ADV_AUTO_SPEED = "normal"
ADV_DIALOGUE_FONTS = {"suite": "SUITE", "s_core_dream": "S-Core Dream"}
ADV_DIALOGUE_FONT_SIZE_RANGE = (18, 64)
ADV_OPENING_EFFECTS = (None, "tv_news")
# 맵 훈련에서 항목을 띄울 곳. 빈 값은 종류별 기본값이다. 일반 ADV 재생은 이 값을 쓰지 않는다.
ADV_BEAT_DISPLAYS = ("", "adv", "auto", "live", "none")
# 맵 훈련에서 단계별로 여는 교전 기능: 기본(HP·에너지·대시 표시), 이동(이동·대시·부스트 조작), 원거리 무기, 근접 무기,
# 가드(X로 켜고 끔, 켜 두면 자동 방어), 카운터(안내만), Break Assault, Overdrive(R)
TRAINING_UNLOCKS = ("core", "move", "ranged", "melee", "guard", "counter", "assault", "overdrive")


@dataclass(frozen=True)
class AdvBeat:
    kind: str
    text: str
    speaker: str = ""
    when: str = ""
    # 아래 필드는 맵 훈련(TrainingDirector)에서만 쓴다.
    display: str = ""
    objective_start: str = ""
    objective_wait: str = ""
    objective_retry: str = ""
    # 맵 훈련이 이 항목에 오면 자동 저장하고, 불러오면 이 항목부터 시작한다.
    checkpoint: str = ""
    # 맵 훈련이 이 항목에 오면 여는 교전 기능(TRAINING_UNLOCKS). 씬에 하나라도 있으면 열기 전까지 숨기고 막는다.
    unlock: tuple = ()
    # 이 자동 진행 항목을 띄우는 동안 교전을 멈추고 카메라가 이 목표의 위치를 차례로 비춘다.
    camera_focus: str = ""
    # 맵 훈련에서 이 항목 동안 교전 시간을 멈출지. 생략하면 제목 카드만 멈추고 나머지 대사는 조작만 막는다.
    pause: bool | None = None
    # 인물 스탠딩의 분위기 이름 또는 hide. 비우면 화자와 항목 종류로 정한다.
    portrait: str = ""


@dataclass(frozen=True)
class AdvOpening:
    art: str | None
    beats: int
    effect: str | None = None

    def __post_init__(self):
        art = self.art
        if ((art is not None and (not isinstance(art, str) or not re.fullmatch(r"[a-z0-9_]+\.png", art)))
                or type(self.beats) is not int or self.beats < 1):
            raise ValueError("ADV 도입부 이미지 또는 대사 범위 오류")
        if self.effect not in ADV_OPENING_EFFECTS:
            raise ValueError("ADV 도입부 화면 효과 오류")


@dataclass(frozen=True)
class AdvBackdrop:
    art: str
    start_beat: int
    end_beat: int | None = None  # 이 항목부터는 배경을 표시하지 않는다. 없으면 씬 끝까지다.

    def __post_init__(self):
        if (not isinstance(self.art, str) or not re.fullmatch(r"[a-z0-9_]+\.(?:png|jpg)", self.art)
                or type(self.start_beat) is not int or self.start_beat < 0):
            raise ValueError("ADV 배경 이미지 또는 시작 위치 오류")
        if self.end_beat is not None and (type(self.end_beat) is not int or self.end_beat <= self.start_beat):
            raise ValueError("ADV 배경 끝 위치 오류")

    def visible_at(self, position):
        return self.start_beat <= position and (self.end_beat is None or position < self.end_beat)


@dataclass(frozen=True)
class AdvSummary:
    """씬 점프 전에 보여 주는 제목과 요약. 본문의 줄바꿈은 문단 구분이다."""

    title: str
    text: str

    def __post_init__(self):
        if any(not isinstance(value, str) or not value.strip() for value in (self.title, self.text)):
            raise ValueError("ADV 씬 요약 오류")


@dataclass(frozen=True)
class AdvScene:
    scene_id: str
    revision: int
    scripts: dict[str, tuple[AdvBeat, ...]]
    opening: AdvOpening | None = None
    removed_leading_beats: int = 0
    backdrop: AdvBackdrop | None = None          # 첫 배경(배경이 하나인 씬과 같은 뜻)
    summaries: dict[str, AdvSummary] | None = None
    backdrops: tuple[AdvBackdrop, ...] = ()      # 시작 위치 순서의 모든 배경

    def backdrop_at(self, position):
        """이 위치에 보이는 배경. 앞 배경은 다음 배경이 시작하면 끝난다."""
        for index, backdrop in enumerate(self.backdrops):
            following = self.backdrops[index + 1].start_beat if index + 1 < len(self.backdrops) else None
            if backdrop.visible_at(position) and (following is None or position < following):
                return backdrop
        return None

    def script(self, language):
        """대사는 한국어만 제작한다. 다른 언어를 요청하면 한국어 대본을 돌려준다."""
        return self.scripts.get(language) or self.scripts["ko"]

    def summary(self, language):
        if not self.summaries:
            return None
        return self.summaries.get(language) or self.summaries.get("ko")

    def position_from_revision(self, revision, position):
        if type(position) is not int or position < 0:
            raise ValueError("ADV 저장 위치 오류")
        if revision == self.revision:
            return position
        if self.removed_leading_beats and revision == self.revision - 1:
            return max(0, position - self.removed_leading_beats)
        raise ValueError("현재 장면과 호환되지 않는 ADV 저장 파일")

    @classmethod
    def load(cls, path: Path):
        document = json.loads(path.read_text(encoding="utf-8"))
        scripts = {}
        for language, rows in document["scripts"].items():
            beats = tuple(AdvBeat(**{**row, "unlock": tuple(row["unlock"])} if isinstance(row.get("unlock"), list)
                                  else row) for row in rows)
            if not beats or any(
                beat.kind not in {"cue", "title_card", "narration", "quote", "dialogue"}
                or not isinstance(beat.text, str) or not beat.text.strip()
                or not isinstance(beat.speaker, str)
                or not isinstance(beat.when, str)
                or (beat.when and not re.fullmatch(r"[a-z0-9_]+", beat.when))
                or beat.display not in ADV_BEAT_DISPLAYS
                or any(not isinstance(value, str) or (value and not re.fullmatch(r"[a-z0-9_]+", value))
                       for value in (beat.objective_start, beat.objective_wait, beat.objective_retry,
                                     beat.checkpoint, beat.camera_focus, beat.portrait))
                or type(beat.unlock) is not tuple or not set(beat.unlock) <= set(TRAINING_UNLOCKS)
                or (beat.camera_focus and beat.display != "auto")
                or beat.pause not in (None, True, False)
                or sum(map(bool, (beat.objective_start, beat.objective_wait, beat.objective_retry))) > 1
                or (beat.kind == "dialogue" and not beat.speaker.strip())
                # 제목 카드는 줄바꿈으로 나눈 각 줄이 비어 있으면 안 된다.
                or (beat.kind == "title_card" and not all(line.strip() for line in beat.text.split("\n")))
                for beat in beats
            ):
                raise ValueError(f"ADV 재생 데이터 오류 ({language})")
            scripts[language] = beats
        opening = AdvOpening(**document["opening"]) if "opening" in document else None
        # 배경은 객체 하나 또는 시작 위치 순서의 목록이다. 목록이면 각 배경은 자기 end_beat나 다음 배경 시작 전까지 보인다.
        raw = document.get("backdrop")
        rows = [] if raw is None else raw if isinstance(raw, list) else [raw]
        if isinstance(raw, list) and not raw:
            raise ValueError("ADV 배경 목록이 비었다.")
        backdrops = tuple(AdvBackdrop(**row) for row in rows)
        removed = document.get("removed_leading_beats", 0)
        if type(removed) is not int or removed < 0:
            raise ValueError("ADV 삭제 항목 수 오류")
        if opening and any(opening.beats > len(beats) for beats in scripts.values()):
            raise ValueError("ADV 도입부 범위가 대사 수를 넘는다.")
        for index, backdrop in enumerate(backdrops):
            if any(backdrop.start_beat >= len(beats) for beats in scripts.values()):
                raise ValueError("ADV 배경 시작 위치가 대사 수를 넘는다.")
            if backdrop.end_beat is not None and any(backdrop.end_beat > len(beats) for beats in scripts.values()):
                raise ValueError("ADV 배경 끝 위치가 대사 수를 넘는다.")
            if opening and backdrop.start_beat < opening.beats:
                raise ValueError("ADV 배경 시작 위치가 도입부와 겹친다.")
            if index and (backdrop.start_beat <= backdrops[index - 1].start_beat
                          or (backdrops[index - 1].end_beat or 0) > backdrop.start_beat):
                raise ValueError("ADV 배경 목록의 순서가 틀리거나 구간이 겹친다.")
        summaries = None
        if "summary" in document:
            if set(document["summary"]) != set(scripts):
                raise ValueError("ADV 씬 요약의 언어가 대사와 다르다.")
            summaries = {language: AdvSummary(**row) for language, row in document["summary"].items()}
        return cls(document["id"], document["revision"], scripts, opening, removed,
                   backdrops[0] if backdrops else None, summaries, backdrops)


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


@dataclass(frozen=True)
class AdvPreferences:
    options: AdvSkipOptions = AdvSkipOptions()
    text_speed: str = DEFAULT_ADV_TEXT_SPEED
    auto_speed: str = DEFAULT_ADV_AUTO_SPEED
    style: AdvDialogueStyle = AdvDialogueStyle()
    screen_effects: bool = True  # 도입부 방송 화면 효과와 TV 끄기 전환

    def __post_init__(self):
        if type(self.screen_effects) is not bool:
            raise ValueError("ADV 화면 효과 설정 형식 오류")
        if (not isinstance(self.text_speed, str) or self.text_speed not in ADV_TEXT_SPEEDS
                or not isinstance(self.auto_speed, str) or self.auto_speed not in ADV_AUTO_LINE_SECONDS):
            raise ValueError("ADV 진행 속도 오류")
        if not isinstance(self.options, AdvSkipOptions) or not isinstance(self.style, AdvDialogueStyle):
            raise ValueError("ADV 옵션 형식 오류")
        if any(type(value) is not bool for value in (self.options.unread, self.options.live2d, self.options.voice)):
            raise ValueError("ADV 스킵 설정 형식 오류")

    @classmethod
    def from_document(cls, document):
        if not isinstance(document, dict):
            raise ValueError("ADV 설정 형식 오류")
        values = dict(document)
        try:
            values["options"] = AdvSkipOptions(**values.get("options", {}))
            values["style"] = AdvDialogueStyle(**values.get("style", {}))
            return cls(**values)
        except TypeError as error:
            raise ValueError("ADV 설정 형식 오류") from error


class AdvPlayback:
    def __init__(self, scene: AdvScene, language: str, *, position: int = 0, read_count: int = 0, flags=()):
        self.scene = scene
        self.language = language
        self.flags = frozenset(flags)
        self.beats = tuple(beat for beat in scene.script(language) if not beat.when or beat.when in self.flags)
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
