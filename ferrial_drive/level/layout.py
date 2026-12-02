"""맵 JSON을 미터 좌표의 배치로 읽고, 바닥 다각형을 텍스처 타일 단위로 자른다.

좌표는 화면과 같은 방향(+x 오른쪽, +y 아래)이다. 렌더러와 독립이다.
"""

from dataclasses import dataclass, field
from math import ceil, floor, hypot, isfinite
from pathlib import Path

from ferrial_drive.json_io import read_json

POINT_LISTS = ("move_markers", "gun_targets", "melee_targets")


@dataclass(frozen=True)
class Material:
    texture: Path
    tile_m: tuple
    fallback_color: str


@dataclass(frozen=True)
class Surface:
    surface_id: str
    material: str
    polygon: tuple
    label: str = ""
    label_at: tuple = ()


@dataclass(frozen=True)
class EncounterPlacement:
    """맵에서 여는 교전 한 개의 배치. 좌표는 모두 미터다."""
    player_start: tuple
    # 적 몸체와 적 탄환을 가두는 (최소 x, 최소 y, 최대 x, 최대 y). 지정한 구역의 외접 직사각형이다.
    enemy_bounds_m: tuple
    # 교전 JSON의 `spawns`와 같은 형식(`id`, `profile`, `position_m`)이다. 훈련처럼 비어 있을 수 있다.
    spawns: tuple
    # 거짓이면 적이 모두 쓰러져도 승리로 끝내지 않는다(훈련).
    clear_wins: bool = True


@dataclass(frozen=True)
class Gate:
    gate_id: str
    polygon: tuple

    @property
    def line(self):
        """긴 방향의 중심선. 미니맵 표시에 쓴다."""
        xs, ys = zip(*self.polygon)
        center = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        if max(ys) - min(ys) >= max(xs) - min(xs):
            return (center[0], min(ys)), (center[0], max(ys))
        return (min(xs), center[1]), (max(xs), center[1])


@dataclass(frozen=True)
class MapLayout:
    materials: dict
    background_color: str
    border: dict
    walls: dict
    zones: tuple
    floor_marks: tuple
    thresholds: tuple
    gates: tuple
    player_start: tuple
    move_markers: tuple
    gun_targets: tuple
    melee_targets: tuple
    guard_drone: tuple
    arena_spawn_area: tuple
    size_m: tuple
    # 바닥 라이트맵과 문 그림자의 설정. 없으면 조명을 그리지 않는다. `texture`는 절대 경로다.
    lighting: dict | None = None
    # 이 맵에서 HUD 미니맵 패널의 가로·세로에 곱하는 배율.
    minimap_scale: float = 1.0
    # 이름별 교전 배치. 적 능력치는 교전 JSON에 두고 맵은 위치만 정한다.
    encounters: dict = field(default_factory=dict)

    def zone_at(self, point_m):
        """지점을 포함하는 첫 구역. 어느 구역에도 없으면 None."""
        return next((zone for zone in self.zones if contains(zone.polygon, point_m)), None)


def signed_area(polygon):
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(polygon, polygon[1:] + polygon[:1])) / 2


def is_convex(polygon):
    turns = []
    for index, point in enumerate(polygon):
        previous, following = polygon[index - 1], polygon[(index + 1) % len(polygon)]
        turn = ((point[0] - previous[0]) * (following[1] - point[1])
                - (point[1] - previous[1]) * (following[0] - point[0]))
        if abs(turn) > 1e-9:
            turns.append(turn > 0)
    return len(set(turns)) == 1


def contains(polygon, point):
    """볼록 다각형의 내부와 경계를 포함으로 판정한다."""
    sides = set()
    for a, b in zip(polygon, polygon[1:] + polygon[:1]):
        cross = (b[0] - a[0]) * (point[1] - a[1]) - (b[1] - a[1]) * (point[0] - a[0])
        if abs(cross) > 1e-7:
            sides.add(cross > 0)
    return len(sides) <= 1


def offset_polygon(polygon, distance):
    """볼록 다각형의 모든 변을 바깥으로 같은 거리만큼 옮기고 모서리를 이어 붙인다."""
    side = 1 if signed_area(polygon) > 0 else -1
    lines = []
    for a, b in zip(polygon, polygon[1:] + polygon[:1]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = hypot(dx, dy)
        if not length:
            raise ValueError("길이가 0인 변이 있다.")
        shift = side * dy / length * distance, -side * dx / length * distance
        lines.append(((a[0] + shift[0], a[1] + shift[1]), (dx, dy)))
    result = []
    for index, (point, direction) in enumerate(lines):
        previous_point, previous = lines[index - 1]
        cross = previous[0] * direction[1] - previous[1] * direction[0]
        if abs(cross) < 1e-9:
            result.append(point)
            continue
        ratio = ((point[0] - previous_point[0]) * direction[1] - (point[1] - previous_point[1]) * direction[0]) / cross
        result.append((previous_point[0] + previous[0] * ratio, previous_point[1] + previous[1] * ratio))
    return tuple(result)


def clip_half_plane(polygon, axis, limit, keep_above):
    result = []
    for index, current in enumerate(polygon):
        previous = polygon[index - 1]
        current_in = current[axis] >= limit if keep_above else current[axis] <= limit
        previous_in = previous[axis] >= limit if keep_above else previous[axis] <= limit
        if current_in != previous_in:
            ratio = (limit - previous[axis]) / (current[axis] - previous[axis])
            result.append(tuple(a + (b - a) * ratio for a, b in zip(previous, current)))
        if current_in:
            result.append(current)
    return result


def tile_polygon(polygon, tile_m):
    """볼록 다각형을 월드 정렬 타일로 잘라 (타일 열, 타일 행, 꼭짓점, UV) 조각을 만든다.

    `tile_m`은 타일의 (가로, 세로) 월드 미터다.

    타일 원점이 월드에 고정돼 인접 구역의 무늬가 이어진다. UV는 항상 0~1이다.
    """
    width, height = tile_m
    if min(width, height) <= 0:
        raise ValueError("타일 크기는 양수 미터여야 한다.")
    xs, ys = zip(*polygon)
    pieces = []
    for row in range(floor(min(ys) / height), ceil(max(ys) / height)):
        for column in range(floor(min(xs) / width), ceil(max(xs) / width)):
            left, top = column * width, row * height
            clipped = list(polygon)
            for axis, limit, keep_above in ((0, left, True), (0, left + width, False),
                                            (1, top, True), (1, top + height, False)):
                clipped = clip_half_plane(clipped, axis, limit, keep_above)
                if not clipped:
                    break
            if len(clipped) < 3 or abs(signed_area(clipped)) < 1e-6:
                continue
            uv = tuple((min(1.0, max(0.0, (x - left) / width)), min(1.0, max(0.0, (y - top) / height)))
                       for x, y in clipped)
            pieces.append((column, row, tuple(clipped), uv))
    return pieces


def load_layout(path):
    path = Path(path).resolve()
    data = read_json(path)
    if data.get("version") != 1:
        raise ValueError("지원하지 않는 맵 판본이다.")
    scale = data["meters_per_unit"]
    origin = data["origin_units"]
    if not (isfinite(scale) and scale > 0):
        raise ValueError("meters_per_unit은 양수여야 한다.")

    def point(value):
        if len(value) != 2 or not all(isfinite(v) for v in value):
            raise ValueError(f"좌표 오류: {value}")
        return tuple((v - o) * scale for v, o in zip(value, origin))

    materials = {name: Material((path.parent / entry["texture"]).resolve(), tuple(entry.get("tile_m", ())),
                                entry["fallback_color"])
                 for name, entry in data["materials"].items()}

    def surface(entry):
        polygon = tuple(point(value) for value in entry["polygon"])
        if len(polygon) < 3 or not is_convex(polygon):
            raise ValueError(f"바닥 다각형은 볼록해야 한다: {entry['id']}")
        if entry["material"] not in materials:
            raise ValueError(f"정의하지 않은 재질: {entry['material']}")
        label_at = point(entry["label_at"]) if "label_at" in entry else ()
        if entry.get("label") and not label_at:
            raise ValueError(f"라벨 위치가 없다: {entry['id']}")
        return Surface(entry["id"], entry["material"], polygon, entry.get("label", ""), label_at)

    border = data["border"]
    if border["material"] not in materials:
        raise ValueError(f"정의하지 않은 재질: {border['material']}")
    if min(border[key] for key in ("width_pixels", "length_pixels", "rim_pixels", "edge_pixels",
                                   "gate_segment_pixels", "pixels_per_meter", "y_scale")) <= 0:
        raise ValueError("테두리 크기와 투영값은 양수여야 한다.")
    walls = data["walls"]
    if min(walls[key] for key in ("height_m", "gate_height_m", "thickness_pixels", "edge_pixels",
                                  "segment_pixels", "bay_pixels", "pillar_pixels",
                                  "door_lead_pixels", "door_body_pixels")) <= 0 or min(walls["side_height_m"], walls["front_height_m"], walls["gate_open_stub_m"]) < 0 or walls["gate_open_seconds"] <= 0:
        raise ValueError("벽 높이와 두께가 유효하지 않다.")
    zones = tuple(surface(entry) for entry in data["zones"])
    ids = [zone.surface_id for zone in zones]
    if len(ids) != len(set(ids)):
        raise ValueError("구역 id가 중복된다.")
    everything = [value for zone in zones for value in zone.polygon]
    if min(min(value) for value in everything) < 0:
        raise ValueError("구역 좌표는 맵 원점의 오른쪽 아래에 있어야 한다.")
    points = {name: tuple(point(value) for value in data[name]) for name in POINT_LISTS}
    lighting = data.get("lighting")
    if lighting is not None:
        positive = ("texel_pixels", "shadow_blur_pixels", "ao_blur_pixels", "gate_feather_pixels")
        # 문 그림자의 방향·진하기는 구운 벽 라이트맵과 따로 정한다.
        strengths = lighting["shadow_strength"], lighting["ao_strength"], lighting["gate_shadow_strength"]
        casts = lighting["cast_m"], lighting["gate_cast_m"]
        if (min(lighting[key] for key in positive) <= 0 or not all(0 <= value < 1 for value in strengths)
                or not all(len(cast) == 2 and all(isfinite(value) for value in cast) for cast in casts)):
            raise ValueError("바닥 조명 설정이 유효하지 않다.")
        lighting = {**lighting, "texture": (path.parent / lighting["texture"]).resolve()}
    minimap_scale = data.get("minimap_scale", 1.0)
    if not (isfinite(minimap_scale) and minimap_scale > 0):
        raise ValueError("minimap_scale은 양수여야 한다.")
    encounters = {}
    for name, entry in data.get("encounters", {}).items():
        zone = next((zone for zone in zones if zone.surface_id == entry["enemy_zone"]), None)
        if zone is None:
            raise ValueError(f"교전 {name}의 적 구역이 없다: {entry['enemy_zone']}")
        xs, ys = [value[0] for value in zone.polygon], [value[1] for value in zone.polygon]
        start = point(entry["player_start"])
        if not any(contains(candidate.polygon, start) for candidate in zones):
            raise ValueError(f"교전 {name}의 플레이어 시작점이 바닥 밖이다.")
        # `wave`가 있는 출현은 교전 시작 때 만들지 않고 진행이 그 웨이브를 부를 때 만든다.
        # `min_rebellion`이 있는 출현은 훈련 반항 등급이 그 이상일 때만 실행부가 배치한다.
        if any(row.get("min_rebellion", 0) not in (0, 1, 2) for row in entry["spawns"]):
            raise ValueError(f"교전 {name}의 min_rebellion은 0~2다.")
        spawns = tuple({"id": row["id"], "profile": row["profile"], "position_m": list(point(row["position"])),
                        **({"wave": row["wave"]} if row.get("wave") else {}),
                        **({"min_rebellion": row["min_rebellion"]} if row.get("min_rebellion") else {})}
                       for row in entry["spawns"])
        clear_wins = entry.get("clear_wins", True)
        if type(clear_wins) is not bool or (clear_wins and not spawns):
            raise ValueError(f"교전 {name}: 적이 없으면 clear_wins를 false로 둔다.")
        encounters[name] = EncounterPlacement(start, (min(xs), min(ys), max(xs), max(ys)), spawns, clear_wins)
    return MapLayout(
        encounters=encounters,
        minimap_scale=minimap_scale,
        lighting=lighting,
        materials=materials,
        background_color=data["background_color"],
        border=border,
        walls=walls,
        zones=zones,
        floor_marks=tuple(surface(entry) for entry in data["floor_marks"]),
        thresholds=tuple(tuple(point(value) for value in polygon) for polygon in data.get("thresholds", ())),
        gates=tuple(Gate(entry["id"], tuple(point(value) for value in entry["polygon"])) for entry in data["gates"]),
        player_start=point(data["player_start"]),
        guard_drone=point(data["guard_drone"]),
        arena_spawn_area=tuple(point(value) for value in data["arena_spawn_area"]),
        size_m=(max(value[0] for value in everything), max(value[1] for value in everything)),
        **points,
    )
