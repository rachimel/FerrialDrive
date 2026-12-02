"""ADV 재생 항목에서 인물 스탠딩의 표시 여부와 분위기를 정한다. 창·GL·Live2D를 사용하지 않는다."""

from dataclasses import dataclass
import json
from math import isfinite
from pathlib import Path


HIDE = "hide"
LAYOUTS = ("standing", "compact")


@dataclass(frozen=True)
class PortraitState:
    visible: bool = False
    mood: str = ""


@dataclass(frozen=True)
class PortraitLayout:
    rect_px: tuple  # ADV 논리 좌표 (x, y, 너비, 높이)
    visible_ratio: float  # 화면에 담는 전신 높이 비율(머리 위에서부터)
    top_margin: float  # 영역 높이에 대한 머리 위 여백 비율
    panel_color: str = ""  # 비우지 않으면 영역 뒤에 까는 판의 색
    panel_opacity: float = 0.0
    face_anchor: tuple = ()  # 비우지 않으면 얼굴 중심을 둘 영역 내 비율 위치 (x, y)


@dataclass(frozen=True)
class PortraitConfig:
    model: Path
    speakers: frozenset
    hidden_speakers: frozenset
    default_mood: str
    moods: dict  # 분위기 → {"pose": 포즈 id, "values": 덮어쓸 파라미터}
    layouts: dict  # LAYOUTS 이름 → PortraitLayout
    fade_seconds: float
    model_fps: float  # 모델 갱신·다시 그리기 빈도. 그 사이 프레임은 앞 결과를 합성한다.
    comm_speakers: frozenset  # 어느 장면에서든 통신 홀로그램으로 표시할 화자
    comm_persist: bool  # 맵 훈련에서 대사가 없는 동안에도 통신창을 유지할지
    hologram_tint: str
    hologram_strength: float  # 원래 색을 홀로그램 색으로 바꾸는 0~1 비율

    @classmethod
    def load(cls, path, root):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        moods = data["moods"]
        if data["default_mood"] not in moods or HIDE in moods:
            raise ValueError("스탠딩 분위기 설정 오류")
        layouts = {}
        for name in LAYOUTS:
            row = data["layouts"][name]
            rect = tuple(row["rect_px"])
            if (len(rect) != 4 or min(rect[2:]) <= 0 or not 0 < row["visible_ratio"] <= 1
                    or not 0 <= row["top_margin"] < 0.5):
                raise ValueError(f"스탠딩 배치 설정 오류: {name}")
            anchor = tuple(row.get("face_anchor", ()))
            if anchor and (len(anchor) != 2 or not all(0 <= value <= 1 for value in anchor)):
                raise ValueError(f"스탠딩 얼굴 위치 설정 오류: {name}")
            layouts[name] = PortraitLayout(rect, row["visible_ratio"], row["top_margin"],
                                           row.get("panel_color", ""), row.get("panel_opacity", 0.0), anchor)
        hologram = data["hologram"]
        if not 0 <= hologram["tint_strength"] <= 1 or type(data["comm_persist"]) is not bool:
            raise ValueError("통신 표시 설정 오류")
        fade, model_fps = data["fade_seconds"], data["model_fps"]
        if not all(isfinite(value) and value > 0 for value in (fade, model_fps)):
            raise ValueError("스탠딩 전환 시간·갱신 빈도 설정 오류")
        return cls(Path(root) / data["model"], frozenset(data["speakers"]), frozenset(data["hidden_speakers"]),
                   data["default_mood"], moods, layouts, fade, model_fps,
                   frozenset(data["comm_speakers"]), data["comm_persist"], hologram["tint"],
                   hologram["tint_strength"])

    def resolve(self, beats, previous=PortraitState()):
        """항목을 차례로 적용한 상태를 돌려준다. 판정할 근거가 없는 항목은 직전 상태를 유지한다.

        우선순위는 항목의 `portrait`(분위기 또는 hide), 인물의 대사, 화면을 비우는 항목 순이다.
        모르는 분위기는 기본 분위기로 표시한다.
        """
        state = previous
        for beat in beats:
            if beat.portrait == HIDE:
                state = PortraitState(False, state.mood)
            elif beat.portrait:
                state = PortraitState(True, beat.portrait if beat.portrait in self.moods else self.default_mood)
            elif beat.speaker in self.speakers:
                state = PortraitState(True, self.default_mood)
            elif beat.kind in ("title_card", "quote") or beat.speaker in self.hidden_speakers:
                state = PortraitState(False, state.mood)
        return state
