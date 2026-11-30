"""맵의 순차 목표. 지정한 영역에 들어가면 다음 목표로 넘어간다. 렌더러와 독립이다."""

from dataclasses import dataclass
from math import hypot, isfinite

from ferrial_drive.json_io import read_json


@dataclass(frozen=True)
class Objective:
    objective_id: str
    text: str
    area: tuple  # (왼쪽, 위, 오른쪽, 아래) 월드 미터

    def distance_m(self, position_m):
        """영역의 가장 가까운 지점까지의 지면 거리. 영역 안은 0이다."""
        left, top, right, bottom = self.area
        x, y = position_m
        return hypot(max(left - x, 0, x - right), max(top - y, 0, y - bottom))


class ObjectiveTracker:
    def __init__(self, objectives, completed_text):
        self.objectives, self.completed_text = tuple(objectives), completed_text
        self.index = 0

    @property
    def current(self):
        """진행 중인 목표. 모두 끝났으면 None."""
        return self.objectives[self.index] if self.index < len(self.objectives) else None

    def update(self, position_m):
        """현재 목표의 영역에 들어가면 하나 넘기고 True를 반환한다."""
        current = self.current
        if current is None or current.distance_m(position_m) > 0:
            return False
        self.index += 1
        return True

    def reset(self):
        self.index = 0


def load_objectives(path, map_path):
    """목표 좌표는 맵과 같은 컨셉 그림 단위이며 맵의 환산값으로 미터로 바꾼다."""
    data, source = read_json(path), read_json(map_path)
    if data.get("version") != 1:
        raise ValueError("지원하지 않는 목표 판본이다.")
    scale, origin = source["meters_per_unit"], source["origin_units"]
    objectives = []
    for entry in data["objectives"]:
        (left, top), (right, bottom) = entry["area"]
        if not all(isfinite(value) for value in (left, top, right, bottom)) or left >= right or top >= bottom:
            raise ValueError(f"목표 영역이 유효하지 않다: {entry['id']}")
        area = tuple((value - origin[index % 2]) * scale for index, value in enumerate((left, top, right, bottom)))
        objectives.append(Objective(entry["id"], entry["text"], area))
    if not objectives or len({item.objective_id for item in objectives}) != len(objectives):
        raise ValueError("목표가 없거나 id가 중복된다.")
    return ObjectiveTracker(objectives, data["completed_text"])
