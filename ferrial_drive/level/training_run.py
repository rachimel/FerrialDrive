"""맵 훈련 한 번의 진행. 씬 진행기, 목표 판정, 문 명령을 묶는다. 창·입력·그리기는 실행부가 맡는다.

`require_practice`는 코스의 마지막 지점을 인정하기 전에 해내야 하는 동작이다.
목표 설정은 맵 옆의 `<맵 이름>_training.json`이다. 좌표는 맵과 같은 컨셉 그림 단위다.
판정 조건은 도착 영역(`reach`), 지점을 차례로 밟는 코스(`course`: 맵의 점 목록 이름 또는 좌표, `course_radius`), 대시 뒤 부스트(`dash_then_boost`), 지정한 적 전멸(`defeat`),
실행부가 알리는 사건(`event`: guard_block·dodge·counter·break·break_assault)이다.
`energy_on_start`는 목표가 시작될 때 실행부가 보장할 최소 일반 에너지량이다. `engage_on_start`의 적은
목표가 시작될 때 실행부가 움직이게 한다. `drop_wave`는 목표가 시작될 때 실행부가 투입할 맵 배치의
웨이브 이름이다(하늘에서 떨어져 등장). `shield_on_start`의 적은 목표가 시작될 때부터 피해와 제압치 누적을
받지 않고, `unshield_on_start`의 적은 목표가 시작될 때 다시 받는다(지시 전에 드론이 무너지거나 부서지지 않게 한다).
`gate_cycle`은 목표가 진행되는 동안 게이트를 시간차를 두고
주기적으로 여닫는다(`gates`, `period_seconds`, `open_seconds`, `offsets_seconds`). 끝나면 `open_on_complete`로 연다.
"""

from dataclasses import dataclass
from math import hypot, isfinite
from pathlib import Path

from ferrial_drive.json_io import read_json
from ferrial_drive.level.camera_tour import tour_seconds
from ferrial_drive.level.gate_cycle import GateCycle
from ferrial_drive.training_director import TrainingDirector


@dataclass(frozen=True)
class TrainingObjective:
    objective_id: str
    text: dict
    open_on_start: tuple = ()
    open_on_complete: tuple = ()
    reach: tuple | None = None  # (왼쪽, 위, 오른쪽, 아래) 월드 미터
    dash_then_boost: bool = False
    defeat: tuple = ()  # 모두 쓰러지면 끝나는 적 id
    engage_on_start: tuple = ()  # 시작할 때 움직이게 할 적 id
    event: str = ""  # 실행부가 notify()로 알리는 사건
    enemy: str = ""  # 사건을 인정할 적 id. 비우면 어느 적이든 인정한다.
    course: tuple = ()  # 차례로 밟을 지점 (x, y) 월드 미터
    course_radius_m: float = 0.0  # 지점에 닿았다고 보는 지면 반지름
    gate_cycle: dict | None = None  # 진행 중 주기적으로 여닫을 게이트 설정(GateCycle 인자)
    drop_wave: str = ""  # 시작할 때 투입할 맵 배치의 웨이브 이름
    recover_on_complete: tuple = ()  # 끝나면 Break 자세에서 일으켜 세울 적 id
    open_on_course: tuple = ()  # ((밟은 코스 지점 수, (게이트 id, ...)), ...) 코스 중간에 미리 열 문
    track_melee: bool = False  # 끝날 때 근접 무장을 썼는지에 따라 MELEE_FLAGS 조건을 켠다
    energy_on_start: float = 0.0  # 시작할 때 이만큼 일반 에너지가 없으면 채운다(가드 훈련용)
    require_practice: tuple = ()  # 코스의 마지막 지점은 이 동작을 모두 해낸 뒤에 인정한다
    shield_on_start: tuple = ()  # 시작할 때부터 피해·제압치 누적을 받지 않게 할 적 id
    unshield_on_start: tuple = ()  # 시작할 때 보호를 풀 적 id

    def make_gate_cycle(self):
        return GateCycle(**self.gate_cycle) if self.gate_cycle else None

    def distance_m(self, position_m):
        """도착 영역의 가장 가까운 지점까지의 지면 거리. 영역이 없으면 None이다."""
        if self.reach is None:
            return None
        left, top, right, bottom = self.reach
        x, y = position_m
        return hypot(max(left - x, 0, x - right), max(top - y, 0, y - bottom))


# 실행부가 알리는 사건. 빈 문자열은 사건 조건이 없다는 뜻이다.
TRAINING_EVENTS = ("", "guard_block", "dodge", "counter", "break", "break_assault")
# 결과(성공·실패 이유)로 대사 조건을 정하는 사건. 막기는 가드가 피해를 줄였는지, 피하기는 가드 없이 무피해인지다.
GRADED_EVENTS = ("guard_block", "dodge")
# 조작 수업에서 해냈는지 확인하는 동작
PRACTICE_ACTIONS = ("move", "dash", "boost", "lock", "attack")
# 근접 무장 사용 여부에 따라 갈리는 대사의 조건 이름(목표의 track_melee)
MELEE_FLAGS = {True: "melee_used", False: "melee_unused"}


def training_path(map_path):
    map_path = Path(map_path)
    return map_path.with_name(f"{map_path.stem}_training.json")


def load_training_checkpoints(map_path):
    """체크포인트 이름 → 그 체크포인트부터 시작할 때의 기체 위치(미터). 없으면 맵 훈련 배치의 시작점을 쓴다."""
    data, source = read_json(training_path(map_path)), read_json(map_path)
    scale, origin = source["meters_per_unit"], source["origin_units"]
    checkpoints = {}
    for name, entry in data.get("checkpoints", {}).items():
        x, y = entry["player_start"]
        if not (isfinite(x) and isfinite(y)):
            raise ValueError(f"체크포인트 시작점이 유효하지 않다: {name}")
        checkpoints[name] = ((x - origin[0]) * scale, (y - origin[1]) * scale)
    return checkpoints


def load_checkpoint_placements(map_path):
    """체크포인트 이름 → 그 체크포인트에서 바꿔 쓰는 맵 교전 배치 이름. 배치를 바꾸지 않는 체크포인트는 넣지 않는다.

    맵 훈련이 이 체크포인트에 도착하거나 이 체크포인트부터 다시 시작하면 적 배치를 이 배치로 바꾼다.
    """
    return {name: entry["placement"] for name, entry in read_json(training_path(map_path)).get("checkpoints", {}).items()
            if entry.get("placement")}


def load_training_placements(map_path):
    """씬 ID → 그 씬을 맵에서 플레이할 때 쓰는 맵 교전 배치 이름. 없는 씬은 `training`이다."""
    return dict(read_json(training_path(map_path)).get("scene_placements", {}))


def load_training_objectives(map_path, gate_ids):
    data, source = read_json(training_path(map_path)), read_json(map_path)
    if data.get("version") != 1 or not data.get("objectives"):
        raise ValueError("훈련 목표 판본이 다르거나 목표가 없다.")
    scale, origin = source["meters_per_unit"], source["origin_units"]
    objectives = {}
    for objective_id, entry in data["objectives"].items():
        if not {"ko", "en"} <= set(entry["text"]):
            raise ValueError(f"훈련 목표 문구에 한·영이 모두 필요하다: {objective_id}")
        gates = tuple(entry.get("open_on_start", ())), tuple(entry.get("open_on_complete", ()))
        cycle = entry.get("gate_cycle")
        cycle_gates = tuple(cycle["gates"]) if cycle else ()
        course_gates = tuple(sorted((int(count), tuple(ids)) for count, ids in entry.get("open_on_course", {}).items()))
        unknown = set(gates[0] + gates[1] + cycle_gates + tuple(g for _, ids in course_gates for g in ids)) - set(gate_ids)
        if unknown:
            raise ValueError(f"맵에 없는 게이트: {sorted(unknown)}")
        reach = None
        if "reach" in entry:
            (left, top), (right, bottom) = entry["reach"]
            if not all(isfinite(v) for v in (left, top, right, bottom)) or left >= right or top >= bottom:
                raise ValueError(f"훈련 목표 영역이 유효하지 않다: {objective_id}")
            reach = tuple((value - origin[index % 2]) * scale
                          for index, value in enumerate((left, top, right, bottom)))
        course, radius = (), 0.0
        if "course" in entry:
            points = source[entry["course"]] if isinstance(entry["course"], str) else entry["course"]
            radius = entry.get("course_radius", 0) * scale
            if not points or not isfinite(radius) or radius <= 0 or reach is not None:
                raise ValueError(f"훈련 코스가 유효하지 않다: {objective_id}")
            course = tuple(((x - origin[0]) * scale, (y - origin[1]) * scale) for x, y in points)
            if not all(isfinite(value) for point in course for value in point):
                raise ValueError(f"훈련 코스 지점이 유효하지 않다: {objective_id}")
        energy = entry.get("energy_on_start", 0.0)
        if isinstance(energy, bool) or not isinstance(energy, (int, float)) or not isfinite(energy) or energy < 0:
            raise ValueError(f"시작 에너지가 유효하지 않다: {objective_id}")
        practice = tuple(entry.get("require_practice", ()))
        if practice and (not course or set(practice) - set(PRACTICE_ACTIONS)):
            raise ValueError(f"실습 조건은 코스 목표의 알려진 동작이어야 한다: {objective_id}")
        event = entry.get("event", "")
        if event not in TRAINING_EVENTS:
            raise ValueError(f"알 수 없는 훈련 사건: {event}")
        objectives[objective_id] = TrainingObjective(
            objective_id, entry["text"], *gates, reach, bool(entry.get("dash_then_boost", False)),
            tuple(entry.get("defeat", ())), tuple(entry.get("engage_on_start", ())), event, entry.get("enemy", ""),
            course, radius, cycle, entry.get("drop_wave", ""), tuple(entry.get("recover_on_complete", ())),
            course_gates, bool(entry.get("track_melee", False)), energy, practice,
            tuple(entry.get("shield_on_start", ())), tuple(entry.get("unshield_on_start", ())))
        objectives[objective_id].make_gate_cycle()  # 설정 검증
    return objectives


class TrainingRun:
    def __init__(self, beats, objectives, language, *, start=0, flags=(), reactions=None):
        self.objectives = objectives
        self.language = language
        self.reactions = reactions  # TrainingReactions 또는 None. 교관 반응 대사·분노·반항 점수
        self._course_best = {}  # (코스 목표 id, 지점 번호) → 가장 가까웠던 거리 m
        self.melee_used = set()  # 진행 중에 근접 무장으로 공격한 track_melee 목표
        missing = ({value for beat in beats for value in (beat.objective_start, beat.objective_wait, beat.camera_focus)}
                   - {""} - set(objectives))
        if missing:
            raise ValueError(f"훈련 설정에 없는 목표: {sorted(missing)}")
        if any(beat.camera_focus and not objectives[beat.camera_focus].course for beat in beats):
            raise ValueError("카메라로 비출 목표에는 코스가 필요하다.")
        self.director = TrainingDirector(beats, start=start, flags=flags,
                                         focus_seconds=lambda objective: tour_seconds(len(objectives[objective].course)))
        self.start = start
        self.course_index = {}  # 코스 목표 id → 다음에 밟을 지점 번호
        self.gate_cycles = {}  # 진행 중인 목표 id → 여닫는 문 주기
        self.gate_commands = []  # 실행부가 pop_gate_commands()로 가져가는 (게이트 id, 열기)
        self.engage_commands = []  # 실행부가 pop_engage_commands()로 가져가 움직이게 할 적 id
        self.wave_commands = []  # 실행부가 pop_wave_commands()로 가져가 투입할 웨이브 이름
        self.dropped_waves = set()  # 이미 투입을 요청한 웨이브
        self.recover_commands = []  # 실행부가 pop_recover_commands()로 가져가 Break에서 일으킬 적 id
        self.energy_commands = []  # 실행부가 pop_energy_commands()로 가져가 보장할 최소 에너지량
        self.shield_commands = []  # 실행부가 pop_shield_commands()로 가져가는 (적 id, 보호 여부)
        self.failures = {}  # 막기·피하기 목표 id → 실패 횟수
        self.dashed = set()  # 대시를 쓴 dash_then_boost 목표
        self.practiced = {}  # 목표 id → 조작할 수 있는 동안 해낸 동작
        self.practice_blocked = False  # 마지막 지점에 닿았지만 실습 동작이 남았다.
        self.latest = None  # 패널에 보여 줄 가장 최근에 시작한 진행 중 목표
        # 체크포인트부터 시작할 때 이미 끝난 목표의 결과: 바로 열어 둘 문과 쓰러뜨려 둘 적
        done = [objectives[objective_id] for objective_id in sorted(self.director.completed)]
        self.restore_gates = tuple(dict.fromkeys(
            gate for objective in done
            for gate in (*objective.open_on_start, *objective.open_on_complete,
                         *(g for _, ids in objective.open_on_course for g in ids))))
        self.restore_defeated = tuple(dict.fromkeys(enemy_id for objective in done for enemy_id in objective.defeat))
        self._take_started()

    def update(self, seconds, controller, alive=None):
        """매 프레임 부른다. `alive(적 id)`는 그 적이 살아 있으면 참이다."""
        for objective_id, cycle in tuple(self.gate_cycles.items()):
            if objective_id in self.director.active:
                self.gate_commands += cycle.update(seconds)
        self.practice_blocked = False
        self._watch_practice(controller)
        for objective_id in tuple(self.director.active):
            if self._reached(self.objectives[objective_id], objective_id, controller, alive):
                self.complete(objective_id)
        if not self.director.blocking:
            self.director.update(seconds)
        self._take_started()

    def practice(self, *actions):
        """조작할 수 있는 동안 해낸 동작을 진행 중인 목표에 기록한다."""
        if self.controllable:
            for objective_id in self.director.active:
                self.practiced.setdefault(objective_id, set()).update(actions)

    def _watch_practice(self, controller):
        state = getattr(controller, "state", "idle")
        if state == "boost" or getattr(controller, "boost_remaining_seconds", 0) > 0:
            self.practice("move", "boost")
        elif state == "dash":
            self.practice(*(("move", "dash") if controller.strong_dash else ("move",)))

    @property
    def controllable(self):
        """플레이어가 조작할 수 있는 상태면 참이다. 반응 판정은 이때만 한다."""
        return not self.director.frozen and self.director.step.mode not in ("finished", "game_over")

    def observe(self, seconds, controller, *, acting, shots=0, hits=0, guarding=False, attacking=False, melee=False,
                blocked_hits=0):
        """실행부가 매 프레임 플레이어 행동을 알린다. `melee`는 이번 프레임에 근접 무장으로 공격했는지,
        `blocked_hits`는 보호 중인 적이 무시한 명중 수다. 반응이 생기면 진행기에 끼워 넣는다."""
        if melee:
            self.melee_used.update(objective_id for objective_id in self.director.active
                                   if self.objectives[objective_id].track_melee)
        if self.reactions is None:
            return
        if self.controllable:
            self._watch_course(controller)
        self.reactions.update(seconds, tuple(self.director.active), controllable=self.controllable, acting=acting,
                              shots=shots, hits=hits, guarding=guarding, attacking=attacking,
                              blocked_hits=blocked_hits)
        self._show_reactions()

    def _watch_course(self, controller):
        """코스 목표에서 다음 지점과 가장 가까웠던 거리보다 크게 멀어지면 이탈로 알린다."""
        px, py = controller.position_m
        for objective_id in tuple(self.director.active):
            objective = self.objectives[objective_id]
            index = self.course_index.get(objective_id, 0)
            if not objective.course or index >= len(objective.course):
                continue
            x, y = objective.course[index]
            distance = hypot(x - px, y - py)
            key = (objective_id, index)
            best = self._course_best.get(key)
            if best is None or distance < best:
                self._course_best[key] = distance
            elif distance - best > self.reactions.config.off_course_m:
                self._course_best[key] = distance
                self.reactions.report("off_course", (objective_id,))

    def _show_reactions(self):
        """쌓인 반응을 차례로 진행기에 넣는다. 다른 반응 대사를 보여 주는 중이면 다음 기회에 넣는다."""
        while self.reactions is not None and self.reactions.pending:
            reaction = self.reactions.pending[0]
            if not self.director.interject(reaction.beats, game_over=reaction.game_over, anywhere=True):
                return
            self.reactions.pending.pop(0)

    @property
    def game_over(self):
        return self.director.game_over

    def advance(self):
        """ADV 대화창을 넘겼을 때 부른다."""
        self.director.advance()
        self._take_started()

    def complete(self, objective_id, *, failed=False):
        """실행부가 목표의 끝을 알린다. 실패한 목표는 재시도 항목에서 다시 열리며 완료 시 문을 열지 않는다."""
        if objective_id in self.director.completed:
            return
        if self.objectives[objective_id].track_melee:
            # 완료하자마자 이어지는 대사가 조건을 판정하므로 진행기에 알리기 전에 켠다.
            used = objective_id in self.melee_used
            self.director.clear_flag(MELEE_FLAGS[not used])
            self.director.set_flag(MELEE_FLAGS[used])
        self.director.complete(objective_id, failed=failed)
        self.gate_cycles.pop(objective_id, None)
        if not failed:
            self.gate_commands += [(gate, True) for gate in self.objectives[objective_id].open_on_complete]
            self.recover_commands += list(self.objectives[objective_id].recover_on_complete)
        if self.latest == objective_id:
            self.latest = next(reversed(self.director.active), None)
        if self.reactions is not None:
            # 다음 목표가 시작되며 단계가 바뀌기 전에 끝난 목표의 칭찬·반항 점수를 정한다.
            self.reactions.complete_objective(objective_id, failed=failed)
        self._take_started()
        self._show_reactions()

    def notify(self, event, enemy_id, *, success=True, reason=""):
        """실행부가 사건을 알린다. 진행 중인 목표만 인정한다. 막기·피하기는 결과로 대사 조건을 정한다."""
        for objective_id in tuple(self.director.active):
            objective = self.objectives[objective_id]
            if objective.event != event or (objective.enemy and objective.enemy != enemy_id):
                continue
            if event in GRADED_EVENTS:
                self._grade(objective_id, success, reason)
            self.complete(objective_id, failed=not success)

    def _grade(self, objective_id, success, reason):
        """막기·피하기 결과의 대사 조건을 켠다. 실패하면 꾸중 대사 뒤 objective_retry 항목에서 다시 연다.

        성공: `<목표>_first_try`(재시도 없이 성공했을 때만). 실패: `<목표>_failed`, 이유가 있으면
        `<목표>_failed_<이유>`, 첫 실패면 `<목표>_failed_first`, 그 뒤로는 `<목표>_failed_again`.
        """
        prefix = f"{objective_id}_failed"
        for flag in tuple(self.director.flags):
            if flag.startswith(prefix) or flag == f"{objective_id}_first_try":
                self.director.clear_flag(flag)
        if success:
            if objective_id not in self.director.retried:
                self.director.set_flag(f"{objective_id}_first_try")
            return
        count = self.failures[objective_id] = self.failures.get(objective_id, 0) + 1
        self.director.set_flag(prefix)
        self.director.set_flag(f"{prefix}_first" if count == 1 else f"{prefix}_again")
        if reason:
            self.director.set_flag(f"{prefix}_{reason}")
        if self.reactions is not None:
            self.reactions.report("defense_failed", (objective_id,))

    def wants(self, event):
        """진행 중인 목표가 이 사건을 기다리면 참이다."""
        return any(self.objectives[objective_id].event == event for objective_id in self.director.active)

    def pop_checkpoints(self):
        """도착한 (체크포인트 이름, 항목 위치). 실행부가 자동 저장한다."""
        return self.director.pop_checkpoints()

    @property
    def start_checkpoint(self):
        """시작 항목이 체크포인트면 그 이름. 처음부터 시작하면 빈 문자열이다."""
        return self.director.beats[self.start].checkpoint if self.director.beats else ""

    def pop_engage_commands(self):
        commands, self.engage_commands = self.engage_commands, []
        return commands

    def pop_energy_commands(self):
        commands, self.energy_commands = self.energy_commands, []
        return commands

    def pop_shield_commands(self):
        commands, self.shield_commands = self.shield_commands, []
        return commands

    def pop_recover_commands(self):
        commands, self.recover_commands = self.recover_commands, []
        return commands

    def pop_wave_commands(self):
        commands, self.wave_commands = self.wave_commands, []
        return commands

    def pop_gate_commands(self):
        commands, self.gate_commands = self.gate_commands, []
        return commands

    def panel(self, position_m):
        """목표 패널의 (문구, 남은 거리 m 또는 None). 진행 중 목표가 없으면 None."""
        if self.latest is None:
            return None
        objective = self.objectives[self.latest]
        if objective.course:
            x, y = objective.course[self.course_index.get(self.latest, 0)]
            return objective.text[self.language], max(0.0, hypot(x - position_m[0], y - position_m[1])
                                                     - objective.course_radius_m)
        return objective.text[self.language], objective.distance_m(position_m)

    def course_progress(self):
        """패널의 목표가 지점이 둘 이상인 코스면 (다음 지점 번호, 전체 지점 수), 아니면 None."""
        if self.latest is None:
            return None
        total = len(self.objectives[self.latest].course)
        return (self.course_index.get(self.latest, 0), total) if total > 1 else None

    def defeat_progress(self, alive, present):
        """패널의 목표가 격파면 (남은 적 수, 전체 적 수), 아니면 None.

        `present(적 id)`는 이번 판에 투입했거나 투입할 적이면 참이다. 조건부로 빠진 적은 전체 수에 넣지 않는다.
        """
        if self.latest is None:
            return None
        targets = [enemy_id for enemy_id in self.objectives[self.latest].defeat if present(enemy_id)]
        return (sum(bool(alive(enemy_id)) for enemy_id in targets), len(targets)) if targets else None

    def course_markers(self):
        """진행 중인 코스 목표마다 (지점들, 다음 지점 번호, 반지름 m). 실행부가 마커를 그린다."""
        return [(objective.course, self.course_index.get(objective_id, 0), objective.course_radius_m)
                for objective_id in self.director.active
                for objective in (self.objectives[objective_id],) if objective.course]

    def focus_points(self):
        """카메라 비춤 중이면 비출 지점들, 아니면 빈 튜플."""
        step = self.director.step
        return self.objectives[step.objective].course if step.mode == "focus" else ()

    def _take_started(self):
        for objective_id in self.director.pop_started():
            self.latest = objective_id
            if self.reactions is not None:
                self.reactions.start_objective(objective_id)
            self.gate_commands += [(gate, True) for gate in self.objectives[objective_id].open_on_start]
            self.engage_commands += list(self.objectives[objective_id].engage_on_start)
            if self.objectives[objective_id].energy_on_start > 0:
                self.energy_commands.append(self.objectives[objective_id].energy_on_start)
            self.shield_commands += [(enemy_id, True) for enemy_id in self.objectives[objective_id].shield_on_start]
            self.shield_commands += [(enemy_id, False) for enemy_id in self.objectives[objective_id].unshield_on_start]
            wave = self.objectives[objective_id].drop_wave
            # 재시도로 목표를 다시 열어도 웨이브는 한 번만 투입한다.
            if wave and wave not in self.dropped_waves:
                self.dropped_waves.add(wave)
                self.wave_commands.append(wave)
            cycle = self.objectives[objective_id].make_gate_cycle()
            if cycle is not None:
                self.gate_cycles[objective_id] = cycle

    def _reached(self, objective, objective_id, controller, alive):
        if objective.defeat:
            return alive is not None and not any(alive(enemy_id) for enemy_id in objective.defeat)
        if objective.course:
            index = self.course_index.get(objective_id, 0)
            x, y = objective.course[index]
            px, py = controller.position_m
            if hypot(x - px, y - py) <= objective.course_radius_m:
                if (index == len(objective.course) - 1
                        and set(objective.require_practice) - self.practiced.get(objective_id, set())):
                    self.practice_blocked = True
                    return False
                index = self.course_index[objective_id] = index + 1
                # 마지막 지점 앞의 문은 미리 열어 도착했을 때 기다리지 않게 한다.
                self.gate_commands += [(gate, True) for count, ids in objective.open_on_course
                                       if count == index for gate in ids]
            return index >= len(objective.course)
        if objective.reach is not None:
            return objective.distance_m(controller.position_m) == 0
        if objective.dash_then_boost:
            if controller.strong_dash and controller.state == "dash":
                self.dashed.add(objective_id)
            return objective_id in self.dashed and controller.boost_remaining_seconds > 0
        return False
