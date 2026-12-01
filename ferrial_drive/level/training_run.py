"""맵 훈련 한 번의 진행. 씬 진행기, 목표 판정, 문 명령을 묶는다. 창·입력·그리기는 실행부가 맡는다.

목표 설정은 맵 옆의 `<맵 이름>_training.json`이다. 좌표는 맵과 같은 컨셉 그림 단위다.
판정을 정하지 않은 목표는 실행부가 `complete()`를 부를 때까지 끝나지 않는다.
"""

from dataclasses import dataclass
from math import hypot, isfinite
from pathlib import Path

from ferrial_drive.json_io import read_json
from ferrial_drive.training_director import TrainingDirector


@dataclass(frozen=True)
class TrainingObjective:
    objective_id: str
    text: dict
    open_on_start: tuple = ()
    open_on_complete: tuple = ()
    reach: tuple | None = None  # (왼쪽, 위, 오른쪽, 아래) 월드 미터
    dash_then_boost: bool = False

    def distance_m(self, position_m):
        """도착 영역의 가장 가까운 지점까지의 지면 거리. 영역이 없으면 None이다."""
        if self.reach is None:
            return None
        left, top, right, bottom = self.reach
        x, y = position_m
        return hypot(max(left - x, 0, x - right), max(top - y, 0, y - bottom))


def training_path(map_path):
    map_path = Path(map_path)
    return map_path.with_name(f"{map_path.stem}_training.json")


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
        unknown = set(gates[0] + gates[1]) - set(gate_ids)
        if unknown:
            raise ValueError(f"맵에 없는 게이트: {sorted(unknown)}")
        reach = None
        if "reach" in entry:
            (left, top), (right, bottom) = entry["reach"]
            if not all(isfinite(v) for v in (left, top, right, bottom)) or left >= right or top >= bottom:
                raise ValueError(f"훈련 목표 영역이 유효하지 않다: {objective_id}")
            reach = tuple((value - origin[index % 2]) * scale
                          for index, value in enumerate((left, top, right, bottom)))
        objectives[objective_id] = TrainingObjective(objective_id, entry["text"], *gates, reach,
                                                     bool(entry.get("dash_then_boost", False)))
    return objectives


class TrainingRun:
    def __init__(self, beats, objectives, language):
        self.objectives = objectives
        self.language = language
        self.director = TrainingDirector(beats)
        missing = {beat.objective_start or beat.objective_wait for beat in self.director.beats} - {""} - set(objectives)
        if missing:
            raise ValueError(f"훈련 설정에 없는 목표: {sorted(missing)}")
        self.gate_commands = []  # 실행부가 pop_gate_commands()로 가져가는 (게이트 id, 열기)
        self.dashed = set()  # 대시를 쓴 dash_then_boost 목표
        self.latest = None  # 패널에 보여 줄 가장 최근에 시작한 진행 중 목표
        self._take_started()

    def update(self, seconds, controller):
        """매 프레임 부른다. ADV 대화창을 띄우는 동안은 시간이 흐르지 않는다."""
        for objective_id in tuple(self.director.active):
            if self._reached(self.objectives[objective_id], objective_id, controller):
                self.complete(objective_id)
        if not self.director.blocking:
            self.director.update(seconds)
        self._take_started()

    def advance(self):
        """ADV 대화창을 넘겼을 때 부른다."""
        self.director.advance()
        self._take_started()

    def complete(self, objective_id):
        """판정을 정하지 않은 목표(표적·드론 등)는 실행부가 직접 완료를 알린다."""
        if objective_id in self.director.completed:
            return
        self.director.complete(objective_id)
        self.gate_commands += [(gate, True) for gate in self.objectives[objective_id].open_on_complete]
        if self.latest == objective_id:
            self.latest = next(reversed(self.director.active), None)
        self._take_started()

    def pop_gate_commands(self):
        commands, self.gate_commands = self.gate_commands, []
        return commands

    def panel(self, position_m):
        """목표 패널의 (문구, 남은 거리 m 또는 None). 진행 중 목표가 없으면 None."""
        if self.latest is None:
            return None
        objective = self.objectives[self.latest]
        return objective.text[self.language], objective.distance_m(position_m)

    def _take_started(self):
        for objective_id in self.director.pop_started():
            self.latest = objective_id
            self.gate_commands += [(gate, True) for gate in self.objectives[objective_id].open_on_start]

    def _reached(self, objective, objective_id, controller):
        if objective.reach is not None:
            return objective.distance_m(controller.position_m) == 0
        if objective.dash_then_boost:
            if controller.strong_dash and controller.state == "dash":
                self.dashed.add(objective_id)
            return objective_id in self.dashed and controller.boost_remaining_seconds > 0
        return False
