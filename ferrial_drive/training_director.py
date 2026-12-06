"""맵 훈련에서 씬 대사·목표의 진행 순서를 정한다. 창·입력·그리기는 실행부가 맡는다.

항목마다 표시 방식을 고른다.
- `adv`: ADV 대화창. 교전을 멈추고 `advance()`가 불릴 때까지 기다린다.
- `auto`: ADV 대화창. 교전은 계속되며 글자 수에 비례한 시간이 지나면 다음으로 넘어간다.
- `live`: `auto`와 같지만 목표 대기 앞에 놓여도 지시(`brief`)로 바꾸지 않는다. 조작을 막으면 안 되는 순간의 외침에 쓴다.
- `none`: 표시하지 않는다.
`camera_focus`가 있는 자동 진행 항목은 `focus` 상태다. 교전을 멈추고 카메라가 그 목표의 위치를 비추며,
`focus_seconds(목표 id)`와 대사 시간 중 긴 쪽이 지나면 넘어간다.
목표 대기 앞의 자동 진행 대사(지시)는 `brief` 상태다. 교전을 멈추고 조작을 막은 채 시간이 지나거나
`advance()`로 넘긴다. 지시가 끝나 대기에 도착해야 조작할 수 있다.
`unlock` 항목이 씬에 있으면 그 항목에 도착한 기능만 `unlocked`에 든다. 없는 씬은 모든 기능이 열려 있다.
`objective_start`는 목표를 시작하고 바로 다음 항목으로 넘어간다. `objective_wait`는 그 목표가
끝날 때까지 기다린다. `when` 조건은 항목에 도달한 순간의 플래그로 판정한다.
`objective_retry`는 그 항목을 지날 때 목표가 실패로 끝났으면 목표를 다시 열고 대기 항목으로 돌아간다.
`checkpoint` 항목에 도착하면 `pop_checkpoints()`로 알린다. `start`로 체크포인트부터 시작하면 그 앞에서
기다린 목표는 끝난 것으로 본다.
`interject()`는 씬 항목과 별개로 반응 대사를 끼워 넣는다. 보여 주는 동안 현재 단계를 보관했다가 끝나면 되돌린다.
게임 오버 끼어들기를 다 보여 주면 `game_over`가 참이 되고 단계는 `game_over`에서 멈춘다.
"""

from dataclasses import dataclass
from math import isfinite

from ferrial_drive.adv_scene import TRAINING_UNLOCKS

# 종류별 기본 표시. 내레이션·지시문은 플레이 장면을 설명하므로 맵에서는 띄우지 않는다.
DEFAULT_DISPLAYS = {"dialogue": "adv", "title_card": "adv", "quote": "adv", "narration": "none", "cue": "none"}
# 자동 진행 대사 한 줄의 표시 시간 = 기본 + 글자당 시간(초)
AUTO_LINE_BASE_SECONDS = 1.0
AUTO_SECONDS_PER_CHARACTER = 0.05


def beat_display(beat):
    return beat.display or DEFAULT_DISPLAYS[beat.kind]


def auto_seconds(text):
    return AUTO_LINE_BASE_SECONDS + AUTO_SECONDS_PER_CHARACTER * len(text)


@dataclass(frozen=True)
class TrainingStep:
    """지금 실행부가 보여 줄 것. mode는 adv·auto·brief·focus·wait·finished·game_over 중 하나다."""

    mode: str
    beat: object = None
    objective: str = ""


class TrainingDirector:
    def __init__(self, beats, *, flags=(), start=0, focus_seconds=None):
        self.beats = tuple(beats)
        self.focus_seconds = focus_seconds or (lambda objective: 0.0)
        self.flags = set(flags)
        if type(start) is not int or not 0 <= start < max(1, len(self.beats)):
            raise ValueError("훈련 시작 위치가 범위를 벗어났다.")
        self.position = start
        self.checkpoints = []  # 도착한 (체크포인트 이름, 항목 위치). 실행부가 pop_checkpoints()로 가져간다.
        self.started = []  # 시작 순서. 실행부가 pop_started()로 가져간다.
        self.active = {}  # 진행 중인 목표 id → 목표 문안
        self.completed = set()
        self.failed = set()  # 실패로 끝난 목표. objective_retry 항목에서 다시 연다.
        self.retried = set()  # 한 번 이상 다시 연 목표
        self._start_texts = {}
        self.auto_remaining = 0.0
        self.step = None
        self._interjections = []  # 남은 끼어들기 항목
        self._resume = None  # 끼어들기 전의 (단계, 남은 자동 진행 시간). 끼어들기 중이 아니면 None이다.
        self._game_over_pending = False
        self.game_over = False
        # 여는 항목이 없는 씬은 처음부터 모든 기능을 연다.
        self.unlocked = (set() if any(beat.unlock for beat in self.beats)
                         else set(TRAINING_UNLOCKS))
        for beat in self.beats[:start]:
            self.unlocked.update(beat.unlock)
            if beat.objective_start:
                self._start_texts[beat.objective_start] = beat.text
            if beat.objective_wait:
                self.completed.add(beat.objective_wait)
        # 이 위치까지의 체크포인트는 다시 알리지 않는다. 처음부터 시작하면 0번 항목도 알린다.
        self._reported = start if start else -1
        for index, beat in enumerate(self.beats):
            if beat.objective_retry and not any(earlier.objective_wait == beat.objective_retry
                                                for earlier in self.beats[:index]):
                raise ValueError(f"재시도 항목 앞에 같은 목표의 대기 항목이 없다: {beat.objective_retry}")
        self._settle()

    @property
    def finished(self):
        return self.step.mode == "finished"

    @property
    def blocking(self):
        """ADV 대화창을 띄우는 동안은 교전을 멈추고 넘기기 입력을 기다린다."""
        return self.step.mode == "adv"

    @property
    def stops_time(self):
        """교전 시간까지 멈추는 항목이면 참이다. 제목 카드·카메라 비춤과 `pause`가 참인 대사다."""
        beat, mode = self.step.beat, self.step.mode
        if mode not in ("adv", "brief", "focus"):
            return False
        if beat.pause is not None:
            return beat.pause
        return mode == "focus" or beat.kind == "title_card"

    @property
    def frozen(self):
        """조작을 막는 동안이면 참이다. 대화창·지시·카메라 비춤이다. 교전 시간은 `stops_time`일 때만 멈춘다."""
        return self.step.mode in ("adv", "brief", "focus")

    @property
    def interjecting(self):
        return self._resume is not None

    def interject(self, beats, *, game_over=False, anywhere=False):
        """반응 대사를 끼워 넣는다. 넣었으면 참이다.

        보통은 목표를 기다리는 동안(`wait`)에만 넣는다. `anywhere`면 진행 중인 지시·대화 앞에도 넣는다.
        `game_over`는 진행 중인 반응 대사를 대신하며, 다 보여 주면 `game_over`가 참이 된다.
        """
        beats = list(beats)
        if not beats or self.game_over or self._game_over_pending or self.step.mode == "finished":
            return False
        if self.interjecting:
            if not game_over:
                return False
        elif not (game_over or anywhere) and self.step.mode != "wait":
            return False
        else:
            self._resume = (self.step, self.auto_remaining)
        self._interjections = beats
        self._game_over_pending = game_over
        self._show_interjection()
        return True

    def _show_interjection(self):
        beat = self._interjections.pop(0)
        self.step = TrainingStep("adv" if beat_display(beat) == "adv" else "auto", beat, self._resume[0].objective)
        self.auto_remaining = auto_seconds(beat.text)

    def _next_interjection(self):
        if self._interjections:
            self._show_interjection()
        elif self._game_over_pending:
            self._game_over_pending = False
            self.game_over = True
            self.step = TrainingStep("game_over")
        else:
            (self.step, self.auto_remaining), self._resume = self._resume, None

    def set_flag(self, name):
        self.flags.add(name)

    def clear_flag(self, name):
        self.flags.discard(name)

    def complete(self, objective, *, failed=False):
        """실행부가 목표의 끝을 알린다. 시작하지 않은 목표도 미리 완료로 기록한다.

        `failed`면 다음 대사로 넘어가되, 이후 같은 목표의 `objective_retry` 항목에서 다시 연다.
        """
        self.active.pop(objective, None)
        self.completed.add(objective)
        (self.failed.add if failed else self.failed.discard)(objective)
        if self.game_over or self._game_over_pending:
            return
        if self.interjecting:
            # 목표를 끝냈으면 남은 재촉은 의미가 없다. 원래 단계로 돌아가 진행한다.
            self._interjections = []
            (self.step, self.auto_remaining), self._resume = self._resume, None
        if self.step.mode == "wait" and self.step.objective == objective:
            self.position += 1
            self._settle()
        elif self.step.mode in ("auto", "brief") and self._upcoming_wait(self.position) == objective:
            # 목표를 먼저 끝내면 그 목표의 남은 지시 대사는 건너뛴다.
            self.position += 1
            self._settle()

    def pop_checkpoints(self):
        checkpoints, self.checkpoints = self.checkpoints, []
        return checkpoints

    def pop_started(self):
        started, self.started = self.started, []
        return started

    def advance(self):
        """ADV 대화창이나 지시 대사를 넘긴다. 다른 상태에서는 무시한다."""
        if self.interjecting:
            if self.step.mode == "adv":
                self._next_interjection()
        elif self.step.mode in ("adv", "brief"):
            self._leave()

    def update(self, seconds):
        if not isfinite(seconds) or seconds < 0:
            raise ValueError("훈련 진행 시간은 0 이상의 유한한 초다.")
        if self.interjecting:
            if self.step.mode == "auto":
                self.auto_remaining -= seconds
                if self.auto_remaining <= 1e-9:
                    self._next_interjection()
            return
        while self.step.mode in ("auto", "brief", "focus") and seconds > 0:
            used = min(seconds, self.auto_remaining)
            self.auto_remaining -= used
            seconds -= used
            if self.auto_remaining > 1e-9:
                break
            self._leave()

    def _leave(self):
        """보여 준 항목을 지난다. 재시도 항목이면 실패한 목표의 대기로 돌아간다."""
        beat = self.beats[self.position]
        objective = beat.objective_retry
        if objective and objective in self.failed:
            self.failed.discard(objective)
            self.completed.discard(objective)
            self.retried.add(objective)
            self.active[objective] = self._start_texts.get(objective, "")
            self.started.append(objective)
            self.position = max(index for index in range(self.position)
                                if self.beats[index].objective_wait == objective)
        else:
            self.position += 1
        self._settle()

    def _upcoming_wait(self, position):
        """`position`부터 자동 진행 대사만 지나 닿는 대기 목표. 사이에 클릭 대화·제목 등이 있으면 빈 문자열이다."""
        for beat in self.beats[position:]:
            if beat.when and beat.when not in self.flags:
                continue
            if beat.objective_wait:
                return beat.objective_wait
            if beat.objective_retry or beat.camera_focus or beat_display(beat) not in ("auto", "live", "none"):
                return ""
        return ""

    def _settle(self):
        """표시하지 않는 항목과 목표 시작을 처리하고 다음으로 보여 줄 항목에서 멈춘다."""
        while self.position < len(self.beats):
            beat = self.beats[self.position]
            if beat.when and beat.when not in self.flags:
                self.position += 1
                continue
            self.unlocked.update(beat.unlock)
            if beat.checkpoint and self.position > self._reported:
                self._reported = self.position
                self.checkpoints.append((beat.checkpoint, self.position))
            if beat.objective_start:
                objective = beat.objective_start
                self._start_texts[objective] = beat.text
                if objective not in self.completed:
                    self.active[objective] = beat.text
                    self.started.append(objective)
            if beat.objective_wait:
                if beat.objective_wait not in self.completed:
                    self.step = TrainingStep("wait", beat, beat.objective_wait)
                    return
                self.position += 1
                continue
            display = beat_display(beat)
            if display == "none" and beat.objective_retry:
                self._leave()
                return
            if display == "adv":
                self.step = TrainingStep("adv", beat)
                return
            if (display in ("auto", "live") and not beat.camera_focus
                    and self._upcoming_wait(self.position) in self.completed):
                # 이미 끝낸 목표를 설명하는 지시 대사다.
                self.position += 1
                continue
            if display in ("auto", "live"):
                self.auto_remaining = auto_seconds(beat.text)
                if beat.camera_focus:
                    self.step = TrainingStep("focus", beat, beat.camera_focus)
                    self.auto_remaining = max(self.auto_remaining, self.focus_seconds(beat.camera_focus))
                else:
                    # 목표를 기다리기 전의 지시는 조작을 막고 보여 준다. 그 밖의 자동 대사는 조작 중에 흐른다.
                    briefing = display == "auto" and self._upcoming_wait(self.position) not in ("", *self.completed)
                    self.step = TrainingStep("brief" if briefing else "auto", beat)
                return
            self.position += 1
        self.step = TrainingStep("finished")
