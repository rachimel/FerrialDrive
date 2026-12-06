"""맵 훈련에서 교관이 플레이어 행동에 반응하는 규칙. 창·입력·그리기는 실행부가 맡는다.

설정 파일은 캠페인 목록의 `reactions` 필드로 씬에 붙인다. 반응 종류마다 분노 증가량, 재발 대기 시간(초), 대사 단계를 둔다.
분노는 훈련 단계(`stages`)마다 따로 쌓인다. 단계 안에서 `anger_max`에 닿으면 그 종류의 불합격 대사와
공통 불합격 대사를 내고 게임 오버가 된다. 단계를 끝냈을 때 남은 분노는 반항 점수(`rebellion`)로 더한다.
반항 점수는 `rebellion_grades`의 기준으로 등급(0 없음, 1 약간, 2 심함)이 된다.

반응 종류
- `idle`: 조작할 수 있는데 입력이 없다. `idle_seconds`가 지나면 처음 반응, 이후 `idle_repeat_seconds`마다 다시.
- `spray`: 사격 목표(`ranged_objectives`) 중에 명중 없이 `spray_shots`발을 쐈다.
- `early_attack`: 보호 중인 적(지시 전의 훈련 드론)을 `early_attack_hits`번 때렸다. 명중 수는 실행부가 알린다.
- `guard_only`: 몰아붙이기 목표(`pressure_objectives`) 중에 가드만 켜고 `guard_only_seconds` 동안 공격하지 않았다.
- `off_course`: 코스 목표 중에 다음 지점에서 가장 가까웠던 거리보다 `off_course_m` 넘게 멀어졌다. 실행부가 판정한다.
- `defense_failed`: 방어 실패. 꾸중 대사는 씬에 있으므로 분노만 쌓는다.
`praise`는 목표를 `praise_seconds` 안에 반응 없이 끝냈을 때의 칭찬이다. 분노를 `praise_anger`만큼 줄인다.
"""

from dataclasses import dataclass
from math import isfinite
from pathlib import Path

from ferrial_drive.adv_scene import AdvBeat
from ferrial_drive.json_io import read_json

REACTION_KINDS = ("idle", "spray", "early_attack", "guard_only", "off_course", "defense_failed")
# 불합격 화면의 제목 카드
FAILED_TITLE = {"ko": "불합격\n체크포인트부터 다시 시작한다.", "en": "FAILED\nRestarting from the checkpoint."}


@dataclass(frozen=True)
class ReactionKind:
    anger: int
    cooldown_seconds: float
    tiers: tuple  # 단계마다 (화자, 대사, 분위기) 목록. 반복할수록 다음 단계, 마지막 단계는 반복한다.
    game_over: tuple  # 이 반응으로 불합격할 때의 (화자, 대사, 분위기) 목록


@dataclass(frozen=True)
class ReactionConfig:
    anger_max: int
    stages: dict  # 목표 id → 단계 이름
    stage_ends: dict  # 단계 이름 → 그 단계를 끝내는 목표 id
    kinds: dict  # 반응 종류 → ReactionKind
    idle_seconds: float
    idle_repeat_seconds: float
    spray_shots: int
    early_attack_hits: int
    guard_only_seconds: float
    off_course_m: float
    ranged_objectives: frozenset
    pressure_objectives: frozenset
    praise_seconds: dict  # 목표 id → 이 시간 안에 끝내면 칭찬
    praise_anger: int
    praise_tiers: tuple
    game_over: tuple  # 모든 불합격에 이어 붙는 (화자, 대사, 분위기) 목록
    rebellion_grades: tuple  # (약간 기준, 심함 기준)


def _lines(rows, language, label):
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"반응 대사가 비었다: {label}")
    result = []
    for row in rows:
        # 반응 대사는 한국어만 제작한다. 다른 언어를 요청하면 한국어를 쓴다.
        text = row.get("text", {}).get(language) or row.get("text", {}).get("ko")
        speaker = row.get("speaker", {}).get(language) or row.get("speaker", {}).get("ko")
        if not (isinstance(text, str) and text.strip() and isinstance(speaker, str) and speaker.strip()):
            raise ValueError(f"반응 대사에 {language} 화자·문장이 필요하다: {label}")
        result.append((speaker, text, row.get("portrait", "")))
    return tuple(result)


def _positive(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value <= 0:
        raise ValueError(f"반응 설정은 양수여야 한다: {label}")
    return value


def load_reactions(path, language):
    """설정을 읽어 한 언어의 ReactionConfig로 만든다. 파일이 없으면 None이다."""
    path = Path(path)
    if not path.exists():
        return None
    data = read_json(path)
    if data.get("version") != 1:
        raise ValueError("반응 설정 판본이 다르다.")
    stages, stage_ends = {}, {}
    for name, objectives in data["stages"].items():
        if not objectives:
            raise ValueError(f"단계에 목표가 없다: {name}")
        for objective in objectives:
            stages[objective] = name
        stage_ends[name] = objectives[-1]
    kinds = {}
    for kind in REACTION_KINDS:
        entry = data["kinds"][kind]
        anger = entry["anger"]
        if type(anger) is not int or anger < 0:
            raise ValueError(f"분노 증가량 오류: {kind}")
        # 빈 단계는 말없이 분노만 쌓는다(교관이 포기한 단계).
        tiers = tuple(_lines(rows, language, f"{kind}[{index}]") if rows != [] else ()
                      for index, rows in enumerate(entry.get("tiers", [])))
        if kind != "defense_failed" and not tiers:
            raise ValueError(f"반응 대사 단계가 없다: {kind}")
        kinds[kind] = ReactionKind(anger, float(entry.get("cooldown_seconds", 0.0)), tiers,
                                   _lines(entry["game_over"], language, f"{kind}.game_over"))
    praise = data["praise"]
    grades = tuple(data["rebellion_grades"])
    if len(grades) != 2 or not 0 < grades[0] <= grades[1]:
        raise ValueError("반항 등급 기준은 (약간, 심함) 오름차순 양수다.")
    return ReactionConfig(
        anger_max=int(_positive(data["anger_max"], "anger_max")),
        stages=stages, stage_ends=stage_ends, kinds=kinds,
        idle_seconds=float(_positive(data["idle_seconds"], "idle_seconds")),
        idle_repeat_seconds=float(_positive(data["idle_repeat_seconds"], "idle_repeat_seconds")),
        spray_shots=int(_positive(data["spray_shots"], "spray_shots")),
        early_attack_hits=int(_positive(data["early_attack_hits"], "early_attack_hits")),
        guard_only_seconds=float(_positive(data["guard_only_seconds"], "guard_only_seconds")),
        off_course_m=float(_positive(data["off_course_m"], "off_course_m")),
        ranged_objectives=frozenset(data["ranged_objectives"]),
        pressure_objectives=frozenset(data["pressure_objectives"]),
        praise_seconds={key: float(_positive(value, key)) for key, value in praise["seconds"].items()},
        praise_anger=int(praise["anger"]),
        praise_tiers=tuple(_lines(rows, language, f"praise[{index}]") for index, rows in enumerate(praise["tiers"])),
        game_over=_lines(data["game_over"], language, "game_over"),
        rebellion_grades=grades,
    )


def rebellion_grade(points, grades):
    return 2 if points >= grades[1] else 1 if points >= grades[0] else 0


@dataclass(frozen=True)
class Reaction:
    beats: tuple
    game_over: bool = False


class TrainingReactions:
    """단계별 분노와 반응 대사를 정한다. 실행부는 `pending`을 가져가 진행기에 끼워 넣는다."""

    def __init__(self, config: ReactionConfig, language, *, rebellion=0):
        self.config = config
        self.language = language
        self.rebellion = rebellion  # 끝낸 단계에서 남은 분노의 합
        self.anger = 0  # 지금 단계의 분노
        self.stage = ""
        self.counts = {}  # 지금 단계에서 반응 종류별 횟수
        self.praises = 0
        self.failed = False
        self.pending = []  # Reaction 목록
        self._cooldowns = {}  # 반응 종류 → 남은 재발 대기 초
        self._idle = 0.0
        self._idle_limit = config.idle_seconds
        self._spray = 0
        self._early_attack = 0
        self._guard_only = 0.0
        self._objective_seconds = {}  # 진행 중 목표 → 지난 초
        self._objective_clean = {}  # 진행 중 목표 → 반응 없이 진행 중이면 참

    @property
    def grade(self):
        return rebellion_grade(self.rebellion, self.config.rebellion_grades)

    def start_objective(self, objective):
        stage = self.config.stages.get(objective)
        if stage and stage != self.stage:
            self.stage, self.anger, self.counts = stage, 0, {}
        self._objective_seconds[objective] = 0.0
        self._objective_clean[objective] = True
        self._idle, self._idle_limit = 0.0, self.config.idle_seconds
        self._spray, self._early_attack, self._guard_only = 0, 0, 0.0

    def complete_objective(self, objective, *, failed=False):
        seconds = self._objective_seconds.pop(objective, None)
        clean = self._objective_clean.pop(objective, False)
        if self.failed or failed:
            return
        limit = self.config.praise_seconds.get(objective)
        if clean and limit is not None and seconds is not None and seconds <= limit and self.config.praise_tiers:
            tier = self.config.praise_tiers[min(self.praises, len(self.config.praise_tiers) - 1)]
            self.praises += 1
            self.anger = max(0, self.anger - self.config.praise_anger)
            self.pending.append(Reaction(self._beats(tier, "auto"), False))
        if self.config.stage_ends.get(self.stage) == objective:
            self.rebellion += self.anger
            self.stage, self.anger, self.counts = "", 0, {}

    def update(self, seconds, active, *, controllable, acting, shots=0, hits=0, guarding=False, attacking=False,
               blocked_hits=0):
        """매 프레임 부른다. `active`는 진행 중인 목표 id들, `controllable`은 조작할 수 있는 상태다."""
        if self.failed:
            return
        for kind in tuple(self._cooldowns):
            self._cooldowns[kind] -= seconds
            if self._cooldowns[kind] <= 0:
                del self._cooldowns[kind]
        for objective in active:
            if objective in self._objective_seconds:
                self._objective_seconds[objective] += seconds
        tracked = [objective for objective in active if objective in self.config.stages]
        if not tracked or not controllable:
            self._idle = 0.0
            return
        if acting or shots:
            self._idle, self._idle_limit = 0.0, self.config.idle_seconds
        else:
            self._idle += seconds
            if self._idle >= self._idle_limit:
                self._idle, self._idle_limit = 0.0, self.config.idle_repeat_seconds
                self.report("idle", tracked)
        if any(objective in self.config.ranged_objectives for objective in tracked):
            self._spray = 0 if hits else self._spray + shots
            if self._spray >= self.config.spray_shots:
                self._spray = 0
                self.report("spray", tracked)
        if blocked_hits:
            self._early_attack += blocked_hits
            if self._early_attack >= self.config.early_attack_hits:
                self._early_attack = 0
                self.report("early_attack", tracked)
        if any(objective in self.config.pressure_objectives for objective in tracked):
            if attacking or shots or not guarding:
                self._guard_only = 0.0
            else:
                self._guard_only += seconds
                if self._guard_only >= self.config.guard_only_seconds:
                    self._guard_only = 0.0
                    self.report("guard_only", tracked)

    def report(self, kind, active=()):
        """반응을 기록한다. 재발 대기 중이거나 단계 밖이면 무시한다. 반응했으면 참이다."""
        if self.failed or not self.stage or kind in self._cooldowns:
            return False
        reaction = self.config.kinds[kind]
        if reaction.cooldown_seconds > 0:
            self._cooldowns[kind] = reaction.cooldown_seconds
        for objective in active or self._objective_clean:
            self._objective_clean[objective] = False
        count = self.counts.get(kind, 0)
        self.counts[kind] = count + 1
        self.anger += reaction.anger
        if self.anger >= self.config.anger_max:
            self.failed = True
            beats = self._beats(reaction.game_over + self.config.game_over, "adv")
            title = AdvBeat("title_card", FAILED_TITLE[self.language], display="adv", pause=True)
            self.pending = [Reaction(beats + (title,), True)]
            return True
        if reaction.tiers:
            # 같은 반응을 반복할수록, 또 단계의 분노가 높을수록 거친 단계의 대사를 쓴다.
            by_anger = (self.anger - reaction.anger) * len(reaction.tiers) // self.config.anger_max
            tier = reaction.tiers[min(len(reaction.tiers) - 1, max(count, by_anger))]
            if tier:
                self.pending.append(Reaction(self._beats(tier, "auto")))
        return True

    def pop(self):
        reaction = self.pending.pop(0) if self.pending else None
        return reaction

    @staticmethod
    def _beats(lines, display):
        return tuple(AdvBeat("dialogue", text, speaker=speaker, display=display, pause=display == "adv" or None,
                             portrait=portrait)
                     for speaker, text, portrait in lines)
