"""소형 적 3D 메시 후보: 블록아웃 매니페스트의 강체 파츠를 인스턴싱으로 월드 레이어에 직접 그린다.

타당성 비교용 후보다. 본편·교전 기본 경로에 연결하지 않는다. import만으로 창이나 GL을 열지 않는다.

- 형상: Blender 블록아웃 매니페스트(`create_profile`·`create_box`)를 평면 셰이딩 삼각형으로 바꾼다. 베벨은 생략한다.
- 골격: 몸체 1 + 다리 4×(회전대·넓적다리·정강이) + 상체 1 = 14본. 정점은 본 하나에 붙는 강체 파츠다.
- 동작: 클립 여러 개(걷기·근접 준비/공격/회수·사격·피격·Break·사망)를 한 포즈 표(프레임×본 mat4)로 구워 SSBO에 둔다.
  셰이더가 이전 클립·현재 클립에서 각 2프레임, 모두 4샘플을 섞어 전환을 블렌딩한다. 방향이 있는 피격 반응은
  표에 굽지 않고 인스턴스 값으로 전체를 기울이는 가산 항이다. CPU는 기체별 팔레트를 계산·업로드하지 않는다.
- 제출: 공유 하체 1회 + 역할별 상체 4회의 `glDrawElementsInstanced`. 역할 순으로 정렬한 한 행 버퍼를 같이 읽는다.
- 그림자: 같은 메시를 광원 방향으로 지면에 사영해 R8 마스크에 쓰고 전체 화면 한 번으로 바닥을 어둡게 한다.
"""

from contextlib import contextmanager
import ctypes as ct
import json
from math import cos, exp, pi, radians, sin

import numpy as np

ROLES = ("assault", "ranged", "guardian", "buffer")
MANIFEST_ROLE = {"assault": "Assault", "ranged": "Ranged", "guardian": "Guardian", "buffer": "Buffer"}
LEGS = ("FL", "FR", "BL", "BR")
MATERIALS = ("Lower", "Upper", "Glow")
HIP_PARTS = ("Turret", "ShoulderCheekA", "ShoulderCheekB", "ShoulderPin")
FEMUR_PARTS = ("FemurEye", "Femur", "KneeWeb", "KneeCheekA", "KneeCheekB", "KneePin")
TIBIA_PARTS = ("TibiaEye", "Tibia")
UPPER_BONE = 1 + 3 * len(LEGS)
BONES = UPPER_BONE + 1
POSE_FPS = 30
WALK_FRAMES = 30
# 이름, 길이(초), 반복. 순서가 클립 번호다.
CLIPS = (("walk", 1.0, True), ("windup", .5, False), ("attack", .3, False), ("recovery", .6, False),
         ("fire", .4, False), ("hit", .4, False), ("break", 1.5, False), ("death", 1.0, False))
CLIP_INDEX = {name: index for index, (name, _, _) in enumerate(CLIPS)}
MAX_CLIPS = 16
CAMERA_ELEVATION_DEGREES = 18.72
PIXELS_PER_METER = 25.6
ROW_FLOATS = 12  # (x, foot_y, yaw, scale), (clipA, secondsA, clipB, secondsB), (weightB, role, hitAngle, hitAmount)
LIGHT_TOWARD = (-.45, .35, .82)  # 지면 기준 광원 쪽 방향(동, 북, 위)
HIT_TILT_DEGREES = 12
# 그림자 대리 형상에서 빼는 파츠(포크 판 안쪽의 작은 결합부). 포크 판(Cheek)은 그림자 면적이 커서 남긴다.
SHADOW_SKIP_PARTS = ("Pin", "Eye", "Web", "Coil")
SHADOW_RING_POINTS = 6
# 본체 고정 폴리 수 후보: 0 원본, 1 중간(대리 형상 규칙 + 발광·재질), 2 낮음.
# 3/4 고정 시점이라 화면의 기체 크기가 모두 같다. 거리별 LOD 대신 표시 크기에 맞는 하나를 고른다.
DETAIL_LEVELS = 3
LOW_SKIP_PARTS = ("Pin", "Eye", "Web", "Coil")
LOW_RING_POINTS = 4
LOW_MAX_RINGS = 3
# 제출 묶음: 0 생존(안 보이는 면 제거 가능), 1 사망(사망 동작은 몸이 크게 기울어 원본 범위로 그린다).
GROUPS = 2
HIDDEN_MARGIN_DEGREES = 2.


# ---------------------------------------------------------------------------
# 형상


def _is_lower(name):
    return any(key in name for key in ("_Pelvis", "_Leg", "_SideLight", "_RearLight"))


def _bone_of(name):
    for leg_index, leg in enumerate(LEGS):
        marker = f"_Leg{leg}_"
        if marker in name:
            part = name.split(marker, 1)[1]
            for segment, parts in enumerate((HIP_PARTS, FEMUR_PARTS, TIBIA_PARTS)):
                if part in parts:
                    return 1 + leg_index * 3 + segment
            raise ValueError(f"다리 파츠의 마디를 알 수 없다: {name}")
    return 0 if _is_lower(name) else UPPER_BONE


def _euler_xyz(degrees):
    x, y, z = (radians(value) for value in degrees)
    rx = np.array([[1, 0, 0], [0, cos(x), -sin(x)], [0, sin(x), cos(x)]])
    ry = np.array([[cos(y), 0, sin(y)], [0, 1, 0], [-sin(y), 0, cos(y)]])
    rz = np.array([[cos(z), -sin(z), 0], [sin(z), cos(z), 0], [0, 0, 1]])
    return rz @ ry @ rx


def _box_rings(operation):
    sx, sy, sz = (value / 2 for value in operation["size"])
    rotation = _euler_xyz(operation.get("rotation_degrees") or (0, 0, 0))
    origin = np.asarray(operation.get("location") or (0, 0, 0), dtype=float)
    square = np.array([[sx, sy], [-sx, sy], [-sx, -sy], [sx, -sy]])
    rings = [np.column_stack((square, np.full(4, z))) for z in (-sz, sz)]
    return [ring @ rotation.T + origin for ring in rings]


def _part_triangles(rings, capped):
    """링 로프트의 평면 셰이딩 삼각형. 법선은 파츠 중심 바깥쪽을 향하게 맞춘다."""
    rings = [np.asarray(ring, dtype=float) for ring in rings]
    center = np.concatenate(rings).mean(axis=0)
    triangles = []
    for lower, upper in zip(rings, rings[1:]):
        count = len(lower)
        for index in range(count):
            following = (index + 1) % count
            triangles.append((lower[index], lower[following], upper[following]))
            triangles.append((lower[index], upper[following], upper[index]))
    if capped:
        for ring in (rings[0], rings[-1]):
            for index in range(1, len(ring) - 1):
                triangles.append((ring[0], ring[index], ring[index + 1]))
    positions, normals = [], []
    for a, b, c in triangles:
        normal = np.cross(b - a, c - a)
        length = np.linalg.norm(normal)
        if length < 1e-12:
            continue
        normal /= length
        if np.dot(normal, (a + b + c) / 3 - center) < 0:
            b, c, normal = c, b, -normal
        positions.extend((a, b, c))
        normals.extend((normal, normal, normal))
    return positions, normals


def _decimate(ring, points):
    ring = np.asarray(ring, dtype=float)
    if len(ring) <= points:
        return ring
    return ring[np.round(np.linspace(0, len(ring), points, endpoint=False)).astype(int)]


def _pick_area(rings, points):
    """모든 링에 같은 점 번호를 써서, 링 다각형 넓이 합이 가장 큰 points개를 고른다(순서 유지)."""
    from itertools import combinations

    rings = [np.asarray(ring, dtype=float) for ring in rings]
    count = len(rings[0])
    if count <= points or any(len(ring) != count for ring in rings):
        return rings

    def area(polygon):
        return np.linalg.norm(np.cross(polygon, np.roll(polygon, -1, axis=0)).sum(axis=0)) / 2

    best = max(combinations(range(count), points),
               key=lambda chosen: sum(area(ring[list(chosen)]) for ring in rings))
    return [ring[list(best)] for ring in rings]


def _thin_rings(rings, limit):
    if limit is None or len(rings) <= limit:
        return list(rings)
    return [rings[index] for index in np.round(np.linspace(0, len(rings) - 1, limit)).astype(int)]


def _ring_center(operation, index):
    return np.asarray(operation["profiles"][index], dtype=float).mean(axis=0)


class BlockoutGeometry:
    """공유 하체와 역할별 상체를 한 정점·인덱스 배열에 담는다."""

    def __init__(self, operations):
        named = {operation["name"]: operation for operation in operations if "name" in operation}
        self.materials = {operation["name"]: tuple(operation["color"]) for operation in operations
                          if operation["op"] == "create_material"}
        for name in MATERIALS:
            if name not in self.materials:
                raise ValueError(f"블록아웃 재질 누락: {name}")
        shapes = [operation for operation in operations if operation["op"] in ("create_profile", "create_box")]
        buckets = {"lower": []}
        buckets.update((role, []) for role in ROLES)
        lower_prefix = MANIFEST_ROLE[ROLES[0]] + "_"
        for operation in shapes:
            name = operation["name"]
            role = next((role for role in ROLES if name.startswith(MANIFEST_ROLE[role] + "_")), None)
            if role is None:
                continue
            if _is_lower(name):
                if name.startswith(lower_prefix):
                    buckets["lower"].append(operation)
            else:
                buckets[role].append(operation)
        if not buckets["lower"] or not all(buckets[role] for role in ROLES):
            raise ValueError("블록아웃에 공유 하체 또는 역할별 상체가 없다.")
        self.pivots = self._pivots(named, lower_prefix)
        positions, normals, attributes, ranges = [], [], [], {}
        for group in ("lower", *ROLES):
            start = len(positions)
            for operation in buckets[group]:
                rings = _box_rings(operation) if operation["op"] == "create_box" else operation["profiles"]
                capped = operation["op"] == "create_box" or operation.get("capped", False)
                part_positions, part_normals = _part_triangles(rings, capped)
                bone = _bone_of(operation["name"])
                material = MATERIALS.index(operation["material"])
                positions.extend(part_positions)
                normals.extend(part_normals)
                attributes.extend([(bone, material)] * len(part_positions))
            ranges[group] = (start, len(positions) - start)
        # 그림자 대리 형상: 작은 결합부와 발광을 빼고 링 점 수를 6개 이하로 줄인다. 본은 같다.
        # 본체 중간: 같은 축소 규칙이되 발광 파츠와 재질을 남긴다.
        # 낮음: 링 4점(넓이 최대 조합)·로프트 링 3개 이하. 포크 판은 남긴다(빼면 몸통 실루엣이 빈다).
        def reduced(keep_glow, skip=SHADOW_SKIP_PARTS, low=False):
            reduced_ranges = {}
            for group in ("lower", *ROLES):
                start = len(positions)
                for operation in buckets[group]:
                    glow = operation["material"] == "Glow"
                    if (glow and not keep_glow) or any(key in operation["name"] for key in skip):
                        continue
                    if operation["op"] == "create_box":
                        rings, capped = _box_rings(operation), True
                    elif low:
                        rings = _pick_area(_thin_rings(operation["profiles"], LOW_MAX_RINGS), LOW_RING_POINTS)
                        capped = operation.get("capped", False)
                    else:
                        rings = [_decimate(ring, SHADOW_RING_POINTS) for ring in operation["profiles"]]
                        capped = operation.get("capped", False)
                    part_positions, part_normals = _part_triangles(rings, capped)
                    material = MATERIALS.index(operation["material"]) if keep_glow else 0
                    positions.extend(part_positions)
                    normals.extend(part_normals)
                    attributes.extend([(_bone_of(operation["name"]), material)] * len(part_positions))
                reduced_ranges[group] = (start, len(positions) - start)
            return reduced_ranges

        self.shadow_ranges = reduced(False)
        self.lod_ranges = reduced(True)
        self.low_ranges = reduced(True, LOW_SKIP_PARTS, low=True)
        self.detail_ranges = (ranges, self.lod_ranges, self.low_ranges)
        self.positions = np.asarray(positions, dtype=np.float32)
        self.normals = np.asarray(normals, dtype=np.float32)
        self.attributes = np.asarray(attributes, dtype=np.float32)
        # 평면 셰이딩이라 정점을 공유하지 않는다. 인덱스는 0..n-1이며 범위 제출을 위해 둔다.
        self.indices = np.arange(len(positions), dtype=np.uint32)
        self.ranges = ranges
        self.bounds = self.positions.min(axis=0), self.positions.max(axis=0)
        lower_start, lower_count = ranges["lower"]
        lower = slice(lower_start, lower_start + lower_count)
        lower_top = self.positions[lower][self.attributes[lower, 0] == 0][:, 2].max()
        self.upper_pivot = np.array((0., 0., float(lower_top)))

    @staticmethod
    def _pivots(named, prefix):
        pivots = {}
        for leg in LEGS:
            base = f"{prefix}Leg{leg}_"
            try:
                turret, shoulder, knee = (named[base + part] for part in ("Turret", "ShoulderPin", "KneePin"))
            except KeyError as error:
                raise ValueError(f"다리 피봇 파츠 누락: {error}") from None
            shoulder_axis = _ring_center(shoulder, 1) - _ring_center(shoulder, 0)
            knee_axis = _ring_center(knee, 1) - _ring_center(knee, 0)
            tibia = named[base + "Tibia"]
            pivots[leg] = {
                "turret": _ring_center(turret, 0),
                "shoulder": (_ring_center(shoulder, 0) + _ring_center(shoulder, 1)) / 2,
                "shoulder_axis": shoulder_axis / np.linalg.norm(shoulder_axis),
                "knee": (_ring_center(knee, 0) + _ring_center(knee, 1)) / 2,
                "knee_axis": knee_axis / np.linalg.norm(knee_axis),
                "foot": _ring_center(tibia, len(tibia["profiles"]) - 1),
            }
        return pivots

    @property
    def triangles(self):
        return {group: count // 3 for group, (_, count) in self.ranges.items()}

    @property
    def shadow_triangles(self):
        return {group: count // 3 for group, (_, count) in self.shadow_ranges.items()}

    @property
    def lod_triangles(self):
        return {group: count // 3 for group, (_, count) in self.lod_ranges.items()}

    @property
    def low_triangles(self):
        return {group: count // 3 for group, (_, count) in self.low_ranges.items()}

    def shared_vertices(self):
        """같은 위치·법선·본·재질 정점을 합친다. 반환: (정점 float32 (M, 8), 인덱스 uint32 (N,)).

        인덱스 순서·개수는 그대로라 범위(ranges 등)를 그대로 쓴다. 첫 등장 순서를 지켜 읽기 지역성을 유지한다.
        """
        interleaved = np.ascontiguousarray(np.hstack((self.positions, self.normals, self.attributes)),
                                           dtype=np.float32)
        _, first, inverse = np.unique(interleaved, axis=0, return_index=True, return_inverse=True)
        order = np.argsort(first)
        rank = np.empty_like(order)
        rank[order] = np.arange(len(order))
        return (np.ascontiguousarray(interleaved[first[order]]),
                rank[inverse.reshape(-1)].astype(np.uint32))

    def nbytes(self):
        return self.positions.nbytes + self.normals.nbytes + self.attributes.nbytes + self.indices.nbytes


def load_blockout(path):
    document = json.loads(path.read_text(encoding="utf-8"))
    return BlockoutGeometry(document["operations"])


def demo_operations():
    """게임 에셋 없는 시연용 도형. 블록아웃과 같은 이름 규약과 피봇 파츠를 가진다."""

    def box(name, location, size, material):
        return {"op": "create_box", "name": name, "location": list(location), "size": list(size),
                "rotation_degrees": [0, 0, 0], "material": material}

    def pin(name, a, b, radius):
        rings = []
        for point in (a, b):
            rings.append([[point[0] + radius * cos(tau), point[1], point[2] + radius * sin(tau)]
                          for tau in np.linspace(0, 2 * pi, 8, endpoint=False)])
        return {"op": "create_profile", "name": name, "profiles": rings, "capped": True, "material": "Lower"}

    operations = [{"op": "create_material", "name": name, "color": color}
                  for name, color in (("Lower", (.1, .105, .11)), ("Upper", (.42, .43, .44)), ("Glow", (.95, .06, .04)))]
    for role in ROLES:
        prefix = MANIFEST_ROLE[role]
        operations.append(box(f"{prefix}_Pelvis", (0, 0, .8), (2.6, 2.6, .6), "Lower"))
        for leg in LEGS:
            fx = 1 if leg[0] == "F" else -1
            sy = 1 if leg[1] == "L" else -1
            x, y = 1.3 * fx, 1.3 * sy
            base = f"{prefix}_Leg{leg}_"
            operations.append({"op": "create_profile", "name": base + "Turret", "capped": True, "material": "Lower",
                               "profiles": [[[x + .3 * cos(t), y + .3 * sin(t), z]
                                             for t in np.linspace(0, 2 * pi, 8, endpoint=False)] for z in (.55, .8)]})
            operations.append(pin(base + "ShoulderPin", (x, y - .3, 1.3), (x, y + .3, 1.3), .12))
            operations.append(box(base + "Femur", (x + .6 * fx, y + .3 * sy, 1.4), (1.2, .35, .35), "Lower"))
            operations.append(pin(base + "KneePin", (x + 1.2 * fx, y + .3 * sy - .2, 1.5), (x + 1.2 * fx, y + .3 * sy + .2, 1.5), .1))
            operations.append({"op": "create_profile", "name": base + "Tibia", "capped": True, "material": "Lower",
                               "profiles": [[[x + 1.2 * fx + dx, y + .3 * sy + dy, z] for dx, dy in
                                             ((.15, .15), (-.15, .15), (-.15, -.15), (.15, -.15))] for z in (1.5, .05)]})
        operations.append(box(f"{prefix}_SideLightL", (0, 1.31, .82), (.7, .05, .14), "Glow"))
        uppers = {"assault": [((-.2, 0, 1.35), (1.6, 1.6, .5))],
                  "ranged": [((0, 0, 1.4), (1.2, 1.2, .6)), ((1.2, 0, 1.5), (1.2, .2, .2))],
                  "guardian": [((0, 0, 1.4), (1, 1, .7))] + [((1.1 * a, 1.1 * b, 1.8), (.3, .3, 1.4))
                                                             for a in (1, -1) for b in (1, -1)],
                  "buffer": [((0, 0, 1.4), (1.2, 1.2, .3)), ((0, 0, 1.65), (2.2, 2.2, .12))]}[role]
        for index, (location, size) in enumerate(uppers):
            operations.append(box(f"{prefix}_Upper{index}", location, size, "Upper"))
        operations.append(box(f"{prefix}_UpperGlow", (0, 0, 2.0), (.3, .3, .1), "Glow"))
    return operations


# ---------------------------------------------------------------------------
# 포즈 표


def _translation(offset):
    matrix = np.eye(4)
    matrix[:3, 3] = offset
    return matrix


def _rotation(axis, angle):
    axis = np.asarray(axis, dtype=float)
    axis = axis / np.linalg.norm(axis)
    x, y, z = axis
    c, s = cos(angle), sin(angle)
    matrix = np.eye(4)
    matrix[:3, :3] = [[c + x * x * (1 - c), x * y * (1 - c) - z * s, x * z * (1 - c) + y * s],
                      [y * x * (1 - c) + z * s, c + y * y * (1 - c), y * z * (1 - c) - x * s],
                      [z * x * (1 - c) - y * s, z * y * (1 - c) + x * s, c + z * z * (1 - c)]]
    return matrix


def _about(point, axis, angle):
    return _translation(point) @ _rotation(axis, angle) @ _translation(-np.asarray(point))


def _lift_sign(pivot, axis, probe):
    """작은 양의 회전이 probe 점을 올리면 +1이다."""
    moved = _about(pivot, axis, .05) @ np.append(probe, 1)
    return 1. if moved[2] > probe[2] else -1.


def _smooth(value):
    value = min(1., max(0., value))
    return value * value * (3 - 2 * value)


def compose_pose(geometry, *, body=(0, 0, 0), pitch=0., roll=0., legs=None, upper=(0, 0, 0), upper_pitch=0.,
                 upper_yaw=0.):
    """각도는 라디안. pitch 양수는 앞을 숙인다. 다리 값은 (회전대 yaw, 넓적다리 들기, 정강이 들기)."""
    center = np.array((0., 0., geometry.upper_pivot[2] * .7))
    body_matrix = (_translation(body) @ _about(center, (0, 1, 0), pitch) @ _about(center, (1, 0, 0), roll))
    pose = np.empty((BONES, 4, 4))
    pose[0] = body_matrix
    legs = legs or {}
    for leg_index, leg in enumerate(LEGS):
        pivot = geometry.pivots[leg]
        yaw, femur, tibia = legs.get(leg, (0., 0., 0.))
        hip = body_matrix @ _about(pivot["turret"], (0, 0, 1), yaw)
        femur_sign = _lift_sign(pivot["shoulder"], pivot["shoulder_axis"], pivot["knee"])
        thigh = hip @ _about(pivot["shoulder"], pivot["shoulder_axis"], femur_sign * femur)
        tibia_sign = _lift_sign(pivot["knee"], pivot["knee_axis"], pivot["foot"])
        shin = thigh @ _about(pivot["knee"], pivot["knee_axis"], tibia_sign * tibia)
        base = 1 + leg_index * 3
        pose[base], pose[base + 1], pose[base + 2] = hip, thigh, shin
    p = geometry.upper_pivot
    pose[UPPER_BONE] = (body_matrix @ _translation(upper) @ _about(p, (0, 1, 0), upper_pitch)
                        @ _about(p, (0, 0, 1), upper_yaw))
    return pose


def _walk_pose(geometry, t, *, yaw_degrees=14, femur_degrees=18, tibia_degrees=24, bob_m=.035):
    """대각 쌍(FL·BR / FR·BL)이 반 주기씩 엇갈리는 걷기 초안. 접지 IK는 없다(발 미끄러짐 허용)."""
    phase_offset = {"FL": 0., "BR": 0., "FR": .5, "BL": .5}
    legs = {}
    for leg in LEGS:
        s = (t + phase_offset[leg]) % 1
        side = 1. if leg[1] == "L" else -1.
        lift = max(0., sin(2 * pi * s))
        legs[leg] = (-side * radians(yaw_degrees) * cos(2 * pi * s), radians(femur_degrees) * lift,
                     radians(tibia_degrees) * lift)
    return compose_pose(geometry, body=(0, 0, bob_m * cos(4 * pi * t)), roll=radians(1.2) * sin(2 * pi * t),
                        legs=legs)


def _clip_pose(geometry, name, t):
    """측정용 절차 초안. 실제 동작은 Unreal 클립을 같은 표 형식으로 굽는다. t는 0~1 진행률."""
    r = radians
    if name == "walk":
        return _walk_pose(geometry, t)
    if name == "windup":
        e = _smooth(t)
        front = (0., r(10) * e, r(6) * e)
        return compose_pose(geometry, body=(-.1 * e, 0, -.1 * e), pitch=r(-8) * e,
                            legs={"FL": front, "FR": front}, upper=(-.15 * e, 0, 0), upper_pitch=r(-6) * e)
    if name in ("attack", "recovery"):
        e = min(1., t / .3) if name == "attack" else 1 - _smooth(t)
        rear = (0., r(-8) * e, 0.)
        return compose_pose(geometry, body=(.35 * e, 0, 0), pitch=r(12) * e, legs={"BL": rear, "BR": rear},
                            upper=(.2 * e, 0, 0), upper_pitch=r(8) * e)
    if name == "fire":
        k = exp(-t * 8) * min(1., t * 30)
        return compose_pose(geometry, pitch=r(-3) * k, upper=(-.2 * k, 0, 0), upper_pitch=r(-4) * k)
    if name == "hit":
        k = sin(pi * t) * (1 - t)
        return compose_pose(geometry, body=(0, 0, .05 * k), pitch=r(-10) * k, roll=r(6) * k)
    if name == "break":
        e = _smooth(t * 3)
        splay = (0., r(-25) * e, r(-20) * e)
        return compose_pose(geometry, body=(0, 0, -.55 * e), pitch=r(4) * e, legs=dict.fromkeys(LEGS, splay),
                            upper_pitch=r(6) * e)
    if name == "death":
        e = _smooth(t)
        fold = (0., r(-35) * e, r(40) * e)
        return compose_pose(geometry, body=(0, 0, -.7 * e), roll=r(25) * e, legs=dict.fromkeys(LEGS, fold),
                            upper=(-.3 * e, 0, 0), upper_pitch=r(20) * e)
    raise ValueError(f"알 수 없는 클립: {name}")


def bake_clips(geometry, clips=CLIPS, fps=POSE_FPS):
    """클립을 이어 붙인 포즈 표와 클립 정보 (시작 프레임, 프레임 수, 반복, fps)를 만든다.

    반복 클립은 끝 프레임을 첫 프레임과 겹치지 않게 굽고, 단발 클립은 끝 자세까지 포함한다.
    """
    frames, info = [], []
    for name, seconds, loop in clips:
        count = max(2, round(seconds * fps)) + (0 if loop else 1)
        divisor = count if loop else count - 1
        info.append((len(frames), count, 1. if loop else 0., count / seconds if loop else divisor / seconds))
        frames.extend(_clip_pose(geometry, name, index / divisor) for index in range(count))
    table = np.asarray(frames)
    # GLSL mat4는 열 우선이다.
    return (np.ascontiguousarray(table.transpose(0, 1, 3, 2), dtype=np.float32),
            np.asarray(info, dtype=np.float32))


def bake_walk(geometry, frames=WALK_FRAMES):
    table, _ = bake_clips(geometry, (("walk", frames / POSE_FPS, True),))
    return table


def hidden_triangles(geometry, poses, clip_info, *, skip_clips=("death",),
                     elevation_degrees=CAMERA_ELEVATION_DEGREES, tilt_degrees=HIT_TILT_DEGREES,
                     margin_degrees=HIDDEN_MARGIN_DEGREES):
    """skip_clips를 뺀 모든 포즈 프레임에서 어느 방향(yaw)으로 돌려도 카메라를 향하지 않는 삼각형.

    고도 e로 내려다보는 고정 카메라에서 법선의 고도각이 e - 90도 이하인 면은 어느 yaw에서도 뒷면이다.
    본 회전으로 가장 위를 향한 순간의 고도각에 피격 기울기 최대값과 여유를 더해도 그 아래인 면만 숨긴다.
    반환: bool (전체 삼각형 수,). geometry의 모든 범위(원본·축소·그림자)에 대해 계산한다.
    """
    normals = geometry.normals[0::3].astype(float)
    bones = geometry.attributes[0::3, 0].astype(int)
    keep = np.ones(len(poses), dtype=bool)
    for name in skip_clips:
        start, frames = clip_info[CLIP_INDEX[name]][:2]
        keep[int(start):int(start + frames)] = False
    # 표는 열 우선(전치) 저장이다. 실제 회전 = 저장값의 3×3을 다시 전치.
    rotations = poses[keep][:, :, :3, :3].transpose(0, 1, 3, 2).astype(float)
    highest = np.full(len(normals), -1.)
    for bone in np.unique(bones):
        chosen = bones == bone
        rotated_z = np.einsum("fj,tj->ft", rotations[:, bone, 2, :], normals[chosen])
        highest[chosen] = rotated_z.max(axis=0)
    angle = np.degrees(np.arcsin(np.clip(highest, -1, 1)))
    return angle + tilt_degrees + margin_degrees < elevation_degrees - 90


# ---------------------------------------------------------------------------
# GPU 배치

VERTEX = b"""#version 430 core
#ifndef BONE_PASS
#define BONE_PASS 0
#endif
layout(location=0) in vec3 position;
layout(location=1) in vec3 normal;
layout(location=2) in vec2 boneMaterial;
layout(std430, binding=0) readonly buffer Rows { vec4 rows[]; };
layout(std430, binding=1) readonly buffer Poses { mat4 poses[]; };
uniform int firstRow;
uniform int poseBones;
uniform int shadowMode;
uniform int blendSamples;   // 2: current clip only, 4: previous + current clip
uniform vec4 clips[16];     // (start frame, frames, loop, fps)
uniform vec4 canvasProjection;
uniform vec2 camera;        // (sin e, cos e)
uniform float pixelsPerMeter;
uniform vec2 depthRange;    // (min, 1/range) of screen-pixel depth
uniform vec3 lightToward;
uniform float hitTilt;
out vec3 worldNormal;
flat out int material;
mat4 samplePose(float clip, float seconds, int bone) {
    vec4 info = clips[int(clip)];
    float f = seconds * info.w;
    f = info.z > 0.5 ? mod(f, info.y) : clamp(f, 0.0, info.y - 1.0);
    int f0 = int(f);
    int f1 = info.z > 0.5 ? (f0 + 1) % int(info.y) : min(f0 + 1, int(info.y) - 1);
    float w = fract(f);
    int start = int(info.x);
    return poses[(start + f0) * poseBones + bone] * (1.0 - w) + poses[(start + f1) * poseBones + bone] * w;
}
void main() {
    int row = 3 * (firstRow + gl_InstanceID);
    vec4 a = rows[row];
    int bone = int(boneMaterial.x);
#if BONE_PASS
    // Binding 1 holds per-instance model matrices from the bone compute pass.
    mat4 m = poses[(firstRow + gl_InstanceID) * poseBones + bone];
    vec3 p = (m * vec4(position, 1.0)).xyz;
    vec3 n = mat3(m) * normal;
#else
    vec4 b = rows[row + 1], c = rows[row + 2];
    mat4 m = samplePose(b.z, b.w, bone);
    if (blendSamples == 4) m = samplePose(b.x, b.y, bone) * (1.0 - c.x) + m * c.x;
    vec3 p = (m * vec4(position, 1.0)).xyz;
    vec3 n = mat3(m) * normal;
    float co = cos(a.z), si = sin(a.z);
    p = vec3(co * p.x - si * p.y, si * p.x + co * p.y, p.z) * a.w;
    n = vec3(co * n.x - si * n.y, si * n.x + co * n.y, n.z);
    if (c.w > 0.0) {
        // Directional hit: tilt the whole model away from the hit about a ground axis.
        float angle = hitTilt * c.w;
        vec3 k = vec3(-sin(c.z), cos(c.z), 0.0);
        float ca = cos(angle), sa = sin(angle);
        p = p * ca + cross(k, p) * sa + k * dot(k, p) * (1.0 - ca);
        n = n * ca + cross(k, n) * sa + k * dot(k, n) * (1.0 - ca);
    }
#endif
    if (shadowMode == 1) {
        p.xy -= lightToward.xy * (p.z / lightToward.z);
        p.z = 0.0;
    }
    float up = p.y * camera.x + p.z * camera.y;
    float toward = -p.y * camera.y + p.z * camera.x;
    vec2 screen = a.xy + vec2(p.x, -up) * pixelsPerMeter;
    float depth = a.y * camera.y + toward * pixelsPerMeter;
    gl_Position = vec4(screen * canvasProjection.xy + canvasProjection.zw,
                       1.0 - 2.0 * (depth - depthRange.x) * depthRange.y, 1.0);
    worldNormal = n;
    material = int(boneMaterial.y);
}
"""

VERTEX_BONE_PASS = VERTEX.replace(b"#version 430 core\n", b"#version 430 core\n#define BONE_PASS 1\n", 1)

# One invocation per (instance, bone): blend the pose table samples and fold yaw, scale and the hit tilt in.
BONE_COMPUTE = b"""#version 430 core
layout(local_size_x=64) in;
layout(std430, binding=0) readonly buffer Rows { vec4 rows[]; };
layout(std430, binding=1) readonly buffer Poses { mat4 poses[]; };
layout(std430, binding=2) writeonly buffer Bones { mat4 bones[]; };
uniform int instanceCount;
uniform int poseBones;
uniform int blendSamples;
uniform vec4 clips[16];
uniform float hitTilt;
mat4 samplePose(float clip, float seconds, int bone) {
    vec4 info = clips[int(clip)];
    float f = seconds * info.w;
    f = info.z > 0.5 ? mod(f, info.y) : clamp(f, 0.0, info.y - 1.0);
    int f0 = int(f);
    int f1 = info.z > 0.5 ? (f0 + 1) % int(info.y) : min(f0 + 1, int(info.y) - 1);
    float w = fract(f);
    int start = int(info.x);
    return poses[(start + f0) * poseBones + bone] * (1.0 - w) + poses[(start + f1) * poseBones + bone] * w;
}
vec3 rotateAbout(vec3 v, vec3 k, float ca, float sa) {
    return v * ca + cross(k, v) * sa + k * dot(k, v) * (1.0 - ca);
}
void main() {
    int id = int(gl_GlobalInvocationID.x);
    if (id >= instanceCount * poseBones) return;
    int instance = id / poseBones;
    int bone = id - instance * poseBones;
    int row = 3 * instance;
    vec4 a = rows[row], b = rows[row + 1], c = rows[row + 2];
    mat4 m = samplePose(b.z, b.w, bone);
    if (blendSamples == 4) m = samplePose(b.x, b.y, bone) * (1.0 - c.x) + m * c.x;
    float co = cos(a.z), si = sin(a.z);
    mat3 r = mat3(vec3(co, si, 0.0), vec3(-si, co, 0.0), vec3(0.0, 0.0, 1.0));
    if (c.w > 0.0) {
        float angle = hitTilt * c.w;
        vec3 k = vec3(-sin(c.z), cos(c.z), 0.0);
        float ca = cos(angle), sa = sin(angle);
        r = mat3(rotateAbout(vec3(1.0, 0.0, 0.0), k, ca, sa), rotateAbout(vec3(0.0, 1.0, 0.0), k, ca, sa),
                 rotateAbout(vec3(0.0, 0.0, 1.0), k, ca, sa)) * r;
    }
    bones[id] = mat4(r * a.w) * m;
}
"""

FRAGMENT = b"""#version 430 core
in vec3 worldNormal;
flat in int material;
uniform int shadowMode;
uniform vec3 colors[3];
uniform vec3 lightToward;
out vec4 outColor;
vec3 linearToSrgb(vec3 c) {
    return mix(c * 12.92, 1.055 * pow(c, vec3(1.0 / 2.4)) - 0.055, step(vec3(0.0031308), c));
}
void main() {
    if (shadowMode == 1) { outColor = vec4(1.0); return; }
    vec3 base = colors[material];
    if (material == 2) { outColor = vec4(linearToSrgb(min(base * 1.6, vec3(1.0))), 1.0); return; }
    vec3 n = normalize(worldNormal);
    float diffuse = max(dot(n, lightToward), 0.0);
    float sky = 0.5 + 0.5 * n.z;
    vec3 lit = base * (0.18 + 0.32 * sky + 1.05 * diffuse);
    outColor = vec4(linearToSrgb(lit), 1.0);
}
"""

COMPOSITE_VERTEX = b"""#version 430 core
out vec2 uv;
void main() {
    vec2 corner = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
    uv = corner;
    gl_Position = vec4(corner * 2.0 - 1.0, 0.0, 1.0);
}
"""

COMPOSITE_FRAGMENT = b"""#version 430 core
in vec2 uv;
uniform sampler2D layer;
uniform int shadowMode;
uniform float opacity;
out vec4 outColor;
void main() {
    vec4 value = texture(layer, uv);
    outColor = shadowMode == 1 ? vec4(0.0, 0.0, 0.0, value.r * opacity) : value;
}
"""


class SmallEnemyMeshBatch:
    """직접 OpenGL(`native_gl`) 전용. 생성·그리기는 렌더 스레드의 활성 컨텍스트에서 한다."""

    def __init__(self, pico, geometry, size, *, msaa=0, shadow_opacity=.45, blend_samples=4, shadow_proxy=False,
                 shadow_depth=False, shadow_divisor=1, indexed=False, bone_pass=False, detail=0,
                 direct_body=False, backface_cull=False, hidden_cull=False):
        """shadow_proxy: 그림자에 대리 형상. shadow_depth: 마스크 깊이로 겹친 그림자 조기 기각.
        shadow_divisor: 마스크 해상도 축소(2면 가로·세로 절반, 합성 때 선형 보간).
        indexed: 같은 정점을 합쳐 인덱스로 그린다(정점 변환 캐시 재사용).
        bone_pass: 컴퓨트로 기체×본 행렬을 프레임당 한 번 만들고 정점은 행렬 하나만 읽는다.
        detail: 본체 고정 폴리 수 후보(0 원본, 1 중간, 2 낮음).
        backface_cull: 본체 패스에서 뒷면 삼각형을 래스터 전에 버린다(그림자 패스는 쓰지 않는다).
        hidden_cull: 사망을 뺀 동작에서 어느 방향으로도 보이지 않는 면을 인덱스에서 뺀다.
            묶음별 수((2, 4): 생존, 사망)를 받으면 행이 (묶음, 역할) 순이어야 하고 사망 묶음은 원본 범위로 그린다.
            역할별 수(4개)만 받으면 모두 생존 묶음이다.
        direct_body: 본체를 현재 월드 타깃 텍스처에 후보 깊이 버퍼로 직접 그린다(본체 레이어·합성 제거).
            렌더 타깃이 텍스처일 때만 쓴다. MSAA와 함께 쓰지 않는다."""
        from OpenGL import GL as gl

        from ferrial_drive.gl_error_check import raise_if_gl_error
        from .gl_program import COMPUTE_STAGE, FRAGMENT_STAGE, VERTEX_STAGE, ShaderProgram

        if blend_samples not in (2, 4):
            raise ValueError("blend_samples는 2 또는 4다.")
        self.gl = gl
        self.pico = pico
        self.native = pico.fdrive_native_gl
        self.geometry = geometry
        self.width, self.height = size
        self.msaa = msaa
        self.shadow_opacity = shadow_opacity
        self.blend_samples = blend_samples
        if shadow_divisor not in (1, 2, 4):
            raise ValueError("shadow_divisor는 1·2·4다.")
        self.shadow_proxy = shadow_proxy
        self.shadow_depth = shadow_depth
        self.shadow_divisor = shadow_divisor
        self.indexed = indexed
        self.bone_pass = bone_pass
        if detail not in range(DETAIL_LEVELS):
            raise ValueError("detail은 0·1·2다.")
        if direct_body and msaa:
            raise ValueError("direct_body는 MSAA와 함께 쓰지 않는다.")
        self.detail = detail
        self.backface_cull = backface_cull
        self.hidden_cull = hidden_cull
        self.hidden_count = 0
        self.direct_body = direct_body
        self.direct_fbos = {}
        self.bone_capacity = 0
        self.bone_count = 0
        self.bones_ready = False
        self.mask_size = (max(1, size[0] // shadow_divisor), max(1, size[1] // shadow_divisor))
        self.poses, self.clip_info = bake_clips(geometry)
        if len(self.clip_info) > MAX_CLIPS:
            raise ValueError("클립 수가 셰이더 한도를 넘는다.")
        self.program = self.composite = self.bone_program = None
        self.vao = 0
        self.buffers = ()
        self.textures = ()
        self.framebuffers = ()
        self.renderbuffers = ()
        self.row_capacity = 0
        self.storage = {}
        self.submits = 0
        try:
            vertex_source = VERTEX_BONE_PASS if bone_pass else VERTEX
            self.program = ShaderProgram(pico, ((VERTEX_STAGE, vertex_source), (FRAGMENT_STAGE, FRAGMENT)),
                                         ("firstRow", "poseBones", "shadowMode", "blendSamples", "clips",
                                          "canvasProjection", "camera", "pixelsPerMeter", "depthRange", "lightToward",
                                          "hitTilt", "colors"))
            self.composite = ShaderProgram(pico, ((VERTEX_STAGE, COMPOSITE_VERTEX), (FRAGMENT_STAGE, COMPOSITE_FRAGMENT)),
                                           ("layer", "shadowMode", "opacity"))
            if bone_pass:
                self.bone_program = ShaderProgram(pico, ((COMPUTE_STAGE, BONE_COMPUTE),),
                                                  ("instanceCount", "poseBones", "blendSamples", "clips", "hitTilt"))
            with self.native.shader_pass(self), self.native.mesh_state(1, initializing=True):
                self._create_resources()
            raise_if_gl_error(gl, "소형 적 3D 메시 후보 자원")
        except BaseException:
            self.close()
            raise

    # -- 자원 -----------------------------------------------------------------

    def _create_resources(self):
        gl, g = self.gl, self.geometry
        self.vao = gl.glGenVertexArrays(1)
        vertex, index, rows, poses, bones = gl.glGenBuffers(5)
        self.buffers = (vertex, index, rows, poses, bones)
        if self.indexed:
            interleaved, indices = g.shared_vertices()
        else:
            interleaved = np.ascontiguousarray(np.hstack((g.positions, g.normals, g.attributes)), dtype=np.float32)
            indices = g.indices
        gl.glBindVertexArray(self.vao)
        gl.glBindBuffer(gl.GL_ARRAY_BUFFER, vertex)
        gl.glBufferData(gl.GL_ARRAY_BUFFER, interleaved.nbytes, interleaved, gl.GL_STATIC_DRAW)
        stride = 8 * 4
        for location, (count, offset) in enumerate(((3, 0), (3, 12), (2, 24))):
            gl.glEnableVertexAttribArray(location)
            gl.glVertexAttribPointer(location, count, gl.GL_FLOAT, gl.GL_FALSE, stride, ct.c_void_p(offset))
        # 생존 묶음 범위: 안 보이는 면을 뺀 인덱스를 뒤에 붙인다(정점은 공유). 끄면 원본 범위 그대로.
        detail_ranges = g.detail_ranges[self.detail]
        self.alive_ranges = detail_ranges
        if self.hidden_cull:
            hidden = hidden_triangles(g, self.poses, self.clip_info)
            triangles = indices.reshape(-1, 3)
            parts, offset, self.alive_ranges = [indices], len(indices), {}
            for group, (start, count) in detail_ranges.items():
                kept = triangles[start // 3:(start + count) // 3][~hidden[start // 3:(start + count) // 3]].ravel()
                parts.append(kept)
                self.alive_ranges[group] = (offset, len(kept))
                offset += len(kept)
                self.hidden_count += count // 3 - len(kept) // 3
            indices = np.ascontiguousarray(np.concatenate(parts), dtype=np.uint32)
        gl.glBindBuffer(gl.GL_ELEMENT_ARRAY_BUFFER, index)
        gl.glBufferData(gl.GL_ELEMENT_ARRAY_BUFFER, indices.nbytes, indices, gl.GL_STATIC_DRAW)
        gl.glBindVertexArray(self.native.default_vao.value)
        gl.glBindBuffer(gl.GL_ARRAY_BUFFER, 0)
        gl.glBindBuffer(gl.GL_SHADER_STORAGE_BUFFER, poses)
        gl.glBufferData(gl.GL_SHADER_STORAGE_BUFFER, self.poses.nbytes, self.poses, gl.GL_STATIC_DRAW)
        gl.glBindBuffer(gl.GL_SHADER_STORAGE_BUFFER, 0)
        self.storage.update(vertex_bytes=interleaved.nbytes, index_bytes=indices.nbytes, pose_bytes=self.poses.nbytes)
        self.vertex_count = len(interleaved)

        # 본체 레이어(RGBA8 텍스처 + 깊이), 그림자 마스크(R8). MSAA면 다중 표본 렌더버퍼에 그린 뒤 풀어 쓴다.
        w, h = self.width, self.height
        mw, mh = self.mask_size
        mask_filter = gl.GL_LINEAR if self.shadow_divisor > 1 else gl.GL_NEAREST
        layers = [(gl.GL_R8, gl.GL_RED, (mw, mh), mask_filter)]
        if not self.direct_body:
            layers.append((gl.GL_RGBA8, gl.GL_RGBA, (w, h), gl.GL_NEAREST))
        names = [int(name) for name in np.atleast_1d(gl.glGenTextures(len(layers)))]
        mask = names[0]
        body = names[1] if len(names) > 1 else 0
        self.textures = (body, mask) if body else (mask,)
        self.body_texture, self.mask_texture = body, mask
        for texture, (internal, fmt, (tw, th), sampling) in zip(names, layers):
            gl.glBindTexture(gl.GL_TEXTURE_2D, texture)
            gl.glTexImage2D(gl.GL_TEXTURE_2D, 0, internal, tw, th, 0, fmt, gl.GL_UNSIGNED_BYTE, None)
            gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_MIN_FILTER, sampling)
            gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_MAG_FILTER, sampling)
            gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_WRAP_S, gl.GL_CLAMP_TO_EDGE)
            gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_WRAP_T, gl.GL_CLAMP_TO_EDGE)
        gl.glBindTexture(gl.GL_TEXTURE_2D, 0)
        body_fbo, mask_fbo = gl.glGenFramebuffers(2)
        framebuffers = [body_fbo, mask_fbo]
        renderbuffers = [int(name) for name in np.atleast_1d(gl.glGenRenderbuffers(3 if self.msaa else 1))]
        if self.shadow_depth:
            renderbuffers.append(int(gl.glGenRenderbuffers(1)))
        self.renderbuffers = tuple(renderbuffers)
        gl.glBindFramebuffer(gl.GL_DRAW_FRAMEBUFFER, mask_fbo)
        gl.glFramebufferTexture2D(gl.GL_DRAW_FRAMEBUFFER, gl.GL_COLOR_ATTACHMENT0, gl.GL_TEXTURE_2D, mask, 0)
        if self.shadow_depth:
            gl.glBindRenderbuffer(gl.GL_RENDERBUFFER, renderbuffers[-1])
            gl.glRenderbufferStorage(gl.GL_RENDERBUFFER, gl.GL_DEPTH_COMPONENT24, mw, mh)
            gl.glFramebufferRenderbuffer(gl.GL_DRAW_FRAMEBUFFER, gl.GL_DEPTH_ATTACHMENT, gl.GL_RENDERBUFFER,
                                         renderbuffers[-1])
        self._check("그림자 마스크")
        gl.glBindFramebuffer(gl.GL_DRAW_FRAMEBUFFER, body_fbo)
        if body:
            gl.glFramebufferTexture2D(gl.GL_DRAW_FRAMEBUFFER, gl.GL_COLOR_ATTACHMENT0, gl.GL_TEXTURE_2D, body, 0)
        if self.msaa:
            self._check("본체 해석 타깃")
            msaa_fbo = gl.glGenFramebuffers(1)
            framebuffers.append(msaa_fbo)
            color, depth = renderbuffers[1], renderbuffers[2]
            gl.glBindFramebuffer(gl.GL_DRAW_FRAMEBUFFER, msaa_fbo)
            gl.glBindRenderbuffer(gl.GL_RENDERBUFFER, color)
            gl.glRenderbufferStorageMultisample(gl.GL_RENDERBUFFER, self.msaa, gl.GL_RGBA8, w, h)
            gl.glFramebufferRenderbuffer(gl.GL_DRAW_FRAMEBUFFER, gl.GL_COLOR_ATTACHMENT0, gl.GL_RENDERBUFFER, color)
            gl.glBindRenderbuffer(gl.GL_RENDERBUFFER, depth)
            gl.glRenderbufferStorageMultisample(gl.GL_RENDERBUFFER, self.msaa, gl.GL_DEPTH_COMPONENT24, w, h)
            gl.glFramebufferRenderbuffer(gl.GL_DRAW_FRAMEBUFFER, gl.GL_DEPTH_ATTACHMENT, gl.GL_RENDERBUFFER, depth)
            self._check("MSAA 본체")
        else:
            gl.glBindRenderbuffer(gl.GL_RENDERBUFFER, renderbuffers[0])
            gl.glRenderbufferStorage(gl.GL_RENDERBUFFER, gl.GL_DEPTH_COMPONENT24, w, h)
            gl.glFramebufferRenderbuffer(gl.GL_DRAW_FRAMEBUFFER, gl.GL_DEPTH_ATTACHMENT, gl.GL_RENDERBUFFER,
                                         renderbuffers[0])
            if body:
                self._check("본체")
        self.framebuffers = tuple(framebuffers)
        samples = max(1, self.msaa)
        self.storage.update(body_texture_bytes=w * h * 4 if body else 0, shadow_mask_bytes=mw * mh,
                            shadow_depth_bytes=mw * mh * 4 if self.shadow_depth else 0,
                            depth_bytes=w * h * 4 * samples, msaa_color_bytes=w * h * 4 * samples if self.msaa else 0)

    def _check(self, label):
        gl = self.gl
        if gl.glCheckFramebufferStatus(gl.GL_DRAW_FRAMEBUFFER) != gl.GL_FRAMEBUFFER_COMPLETE:
            raise RuntimeError(f"소형 적 3D {label} 타깃이 완전하지 않다.")

    def gpu_bytes(self):
        return dict(self.storage, row_bytes=self.row_capacity, bone_bytes=self.bone_capacity,
                    total=sum(self.storage.values()) + self.row_capacity + self.bone_capacity)

    # -- 프레임 -----------------------------------------------------------------

    def upload_rows(self, rows):
        """rows: float32 (N, ROW_FLOATS). 역할 순으로 정렬돼 있어야 한다."""
        gl = self.gl
        gl.glBindBuffer(gl.GL_SHADER_STORAGE_BUFFER, self.buffers[2])
        size = max(rows.nbytes, 48)
        # 매 프레임 저장소를 고아로 만들어 이전 프레임이 읽는 버퍼와 겹치지 않게 한다.
        gl.glBufferData(gl.GL_SHADER_STORAGE_BUFFER, size, rows if rows.nbytes else None, gl.GL_STREAM_DRAW)
        self.row_capacity = size
        if self.bone_pass:
            needed = max(1, len(rows)) * BONES * 64
            if needed > self.bone_capacity:
                gl.glBindBuffer(gl.GL_SHADER_STORAGE_BUFFER, self.buffers[4])
                gl.glBufferData(gl.GL_SHADER_STORAGE_BUFFER, needed, None, gl.GL_DYNAMIC_COPY)
                self.bone_capacity = needed
        gl.glBindBuffer(gl.GL_SHADER_STORAGE_BUFFER, 0)
        self.bone_count = len(rows)
        self.bones_ready = False

    def _prepare_bones(self):
        """프레임당 한 번(행 업로드 뒤 첫 패스) 기체×본 행렬을 만든다. 패스 안에서 부른다."""
        if not self.bone_pass or self.bones_ready:
            return
        gl, u = self.gl, self.bone_program.uniforms
        gl.glUseProgram(self.bone_program.handle)
        gl.glUniform1i(u["instanceCount"], self.bone_count)
        gl.glUniform1i(u["poseBones"], BONES)
        gl.glUniform1i(u["blendSamples"], self.blend_samples)
        gl.glUniform4fv(u["clips"], len(self.clip_info), self.clip_info)
        gl.glUniform1f(u["hitTilt"], radians(HIT_TILT_DEGREES))
        gl.glBindBufferBase(gl.GL_SHADER_STORAGE_BUFFER, 0, self.buffers[2])
        gl.glBindBufferBase(gl.GL_SHADER_STORAGE_BUFFER, 1, self.buffers[3])
        gl.glBindBufferBase(gl.GL_SHADER_STORAGE_BUFFER, 2, self.buffers[4])
        gl.glDispatchCompute((self.bone_count * BONES + 63) // 64, 1, 1)
        # 바인딩 2는 mesh_state 계약 밖이라 여기서 되돌린다. 정점 셰이더의 SSBO 읽기 전에 배리어.
        gl.glBindBufferBase(gl.GL_SHADER_STORAGE_BUFFER, 2, 0)
        gl.glMemoryBarrier(gl.GL_SHADER_STORAGE_BARRIER_BIT)
        self.submits += 1
        self.bones_ready = True

    def _bind_mesh(self):
        gl = self.gl
        gl.glBindVertexArray(self.vao)
        gl.glBindBufferBase(gl.GL_SHADER_STORAGE_BUFFER, 0, self.buffers[2])
        gl.glBindBufferBase(gl.GL_SHADER_STORAGE_BUFFER, 1, self.buffers[4] if self.bone_pass else self.buffers[3])

    def _uniforms(self, shadow):
        gl, u = self.gl, self.program.uniforms
        e = radians(CAMERA_ELEVATION_DEGREES)
        gl.glUniform1i(u["poseBones"], BONES)
        gl.glUniform1i(u["shadowMode"], int(shadow))
        gl.glUniform1i(u["blendSamples"], self.blend_samples)
        gl.glUniform4fv(u["clips"], len(self.clip_info), self.clip_info)
        # 렌더러 규약: 기본 화면은 y를 뒤집고, 텍스처 타깃은 뒤집지 않는다(화면 복사 때 맞춰진다).
        flip = -1. if self.native.target is None else 1.
        gl.glUniform4f(u["canvasProjection"], 2 / self.width, flip * 2 / self.height, -1., -flip)
        gl.glUniform2f(u["camera"], sin(e), cos(e))
        gl.glUniform1f(u["pixelsPerMeter"], PIXELS_PER_METER)
        gl.glUniform1f(u["hitTilt"], radians(HIT_TILT_DEGREES))
        reach = 8 * PIXELS_PER_METER * 4  # 모델 반경(미터)·배율 여유
        low = -reach
        high = self.height * cos(e) + reach
        gl.glUniform2f(u["depthRange"], low, 1 / (high - low))
        length = sum(value * value for value in LIGHT_TOWARD) ** .5
        gl.glUniform3f(u["lightToward"], *(value / length for value in LIGHT_TOWARD))
        colors = [self.geometry.materials[name] for name in MATERIALS]
        gl.glUniform3fv(u["colors"], 3, np.asarray(colors, dtype=np.float32))

    @staticmethod
    def _groups(counts):
        """역할별 수(4개) 또는 묶음×역할 수((2, 4): 생존, 사망)를 묶음별 목록으로 바꾼다."""
        counts = np.asarray(counts, dtype=np.int64)
        if counts.ndim == 1:
            groups = np.zeros((GROUPS, len(ROLES)), dtype=np.int64)
            groups[0] = counts
            return groups
        return counts

    def _submit_groups(self, groups, ranges_of):
        first = 0
        for group, counts in enumerate(groups):
            if counts.sum():
                self._submit(counts, ranges_of(group), first)
            first += int(counts.sum())

    def _submit(self, counts, ranges=None, first=0):
        gl, g = self.gl, self.geometry
        ranges = ranges or g.ranges
        u = self.program.uniforms
        total = int(sum(counts))
        start, count = ranges["lower"]
        gl.glUniform1i(u["firstRow"], first)
        gl.glDrawElementsInstanced(gl.GL_TRIANGLES, count, gl.GL_UNSIGNED_INT, ct.c_void_p(start * 4), total)
        self.submits += 1
        for role, role_count in zip(ROLES, counts):
            if role_count:
                start, count = ranges[role]
                gl.glUniform1i(u["firstRow"], first)
                gl.glDrawElementsInstanced(gl.GL_TRIANGLES, count, gl.GL_UNSIGNED_INT, ct.c_void_p(start * 4),
                                           role_count)
                self.submits += 1
            first += role_count

    @contextmanager
    def _pass(self):
        with self.native.shader_pass(self), self.native.mesh_state(1):
            gl = self.gl
            gl.glViewport(0, 0, self.width, self.height)
            gl.glDisable(gl.GL_SCISSOR_TEST)
            try:
                yield gl
            finally:
                target = self.native.target
                gl.glBindFramebuffer(gl.GL_READ_FRAMEBUFFER, target.framebuffer if target else 0)

    def _layer_target(self):
        return self.framebuffers[2] if self.msaa else self.framebuffers[0]

    def draw_shadows(self, counts):
        """그림자 마스크를 만들고 현재 타깃의 바닥을 어둡게 한다. counts는 역할별 또는 단계×역할 기체 수다."""
        groups = self._groups(counts)
        if not groups.sum() or self.shadow_opacity <= 0:
            return
        with self._pass() as gl:
            gl.glBindFramebuffer(gl.GL_DRAW_FRAMEBUFFER, self.framebuffers[1])
            gl.glViewport(0, 0, *self.mask_size)
            gl.glClearColor(0, 0, 0, 0)
            if self.shadow_depth:
                # 지면에 사영한 점의 깊이는 그 지면 위치로만 정해진다. 같은 픽셀의 두 번째 그림자부터 일찍 버린다.
                gl.glClear(gl.GL_COLOR_BUFFER_BIT | gl.GL_DEPTH_BUFFER_BIT)
                gl.glEnable(gl.GL_DEPTH_TEST)
                gl.glDepthFunc(gl.GL_LESS)
            else:
                gl.glClear(gl.GL_COLOR_BUFFER_BIT)
            gl.glDisable(gl.GL_BLEND)
            self._prepare_bones()
            gl.glUseProgram(self.program.handle)
            self._uniforms(True)
            self._bind_mesh()
            shadow_ranges = self.geometry.shadow_ranges if self.shadow_proxy else None
            self._submit_groups(groups, lambda group: shadow_ranges)
            gl.glDisable(gl.GL_DEPTH_TEST)
            gl.glViewport(0, 0, self.width, self.height)
            self._composite(self.mask_texture, shadow=True)

    def _direct_target(self):
        """현재 월드 타깃 텍스처 색 + 후보 깊이 버퍼의 FBO. 타깃 텍스처마다 한 번 만든다."""
        gl = self.gl
        target = self.native.target
        if target is None or not target.framebuffer:
            raise RuntimeError("direct_body는 텍스처 렌더 타깃이 필요하다.")
        if (target.width, target.height) != (self.width, self.height):
            raise RuntimeError("direct_body 타깃 크기가 후보 깊이 버퍼와 다르다.")
        fbo = self.direct_fbos.get(target.name)
        if fbo is None:
            fbo = int(gl.glGenFramebuffers(1))
            self.direct_fbos[target.name] = fbo
            gl.glBindFramebuffer(gl.GL_DRAW_FRAMEBUFFER, fbo)
            gl.glFramebufferTexture2D(gl.GL_DRAW_FRAMEBUFFER, gl.GL_COLOR_ATTACHMENT0, gl.GL_TEXTURE_2D,
                                      target.name, 0)
            gl.glFramebufferRenderbuffer(gl.GL_DRAW_FRAMEBUFFER, gl.GL_DEPTH_ATTACHMENT, gl.GL_RENDERBUFFER,
                                         self.renderbuffers[0])
            self._check("직접 그리기")
        return fbo

    def draw_bodies(self, counts):
        groups = self._groups(counts)
        if not groups.sum():
            return
        with self._pass() as gl:
            if self.direct_body:
                # 월드 색은 지우지 않고 깊이만 지운다. 본체는 불투명이라 합성 없이 덮어쓴다.
                gl.glBindFramebuffer(gl.GL_DRAW_FRAMEBUFFER, self._direct_target())
                gl.glClear(gl.GL_DEPTH_BUFFER_BIT)
            else:
                gl.glBindFramebuffer(gl.GL_DRAW_FRAMEBUFFER, self._layer_target())
                gl.glClearColor(0, 0, 0, 0)
                gl.glClear(gl.GL_COLOR_BUFFER_BIT | gl.GL_DEPTH_BUFFER_BIT)
            gl.glEnable(gl.GL_DEPTH_TEST)
            gl.glDepthFunc(gl.GL_LESS)
            gl.glDisable(gl.GL_BLEND)
            self._prepare_bones()
            gl.glUseProgram(self.program.handle)
            self._uniforms(False)
            self._bind_mesh()
            if self.backface_cull:
                # 면은 바깥쪽 반시계다. 기본 화면은 y를 뒤집어 그대로 반시계, 텍스처 타깃은 거울이라 시계가 앞면.
                gl.glEnable(gl.GL_CULL_FACE)
                gl.glCullFace(gl.GL_BACK)
                gl.glFrontFace(gl.GL_CCW if self.native.target is None else gl.GL_CW)
            full = self.geometry.detail_ranges[self.detail]
            self._submit_groups(groups, lambda group: self.alive_ranges if group == 0 else full)
            gl.glDisable(gl.GL_CULL_FACE)
            gl.glDisable(gl.GL_DEPTH_TEST)
            if self.direct_body:
                return
            if self.msaa:
                gl.glBindFramebuffer(gl.GL_READ_FRAMEBUFFER, self.framebuffers[2])
                gl.glBindFramebuffer(gl.GL_DRAW_FRAMEBUFFER, self.framebuffers[0])
                gl.glBlitFramebuffer(0, 0, self.width, self.height, 0, 0, self.width, self.height,
                                     gl.GL_COLOR_BUFFER_BIT, gl.GL_NEAREST)
            self._composite(self.body_texture, shadow=False)

    def _composite(self, texture, *, shadow):
        gl = self.gl
        target = self.native.target
        gl.glBindFramebuffer(gl.GL_DRAW_FRAMEBUFFER, target.framebuffer if target else 0)
        gl.glBindVertexArray(self.native.default_vao.value)
        gl.glUseProgram(self.composite.handle)
        u = self.composite.uniforms
        gl.glUniform1i(u["layer"], 0)
        gl.glUniform1i(u["shadowMode"], int(shadow))
        gl.glUniform1f(u["opacity"], self.shadow_opacity)
        gl.glActiveTexture(gl.GL_TEXTURE0)
        gl.glBindTexture(gl.GL_TEXTURE_2D, texture)
        gl.glEnable(gl.GL_BLEND)
        if shadow:
            gl.glBlendFuncSeparate(gl.GL_ZERO, gl.GL_ONE_MINUS_SRC_ALPHA, gl.GL_ZERO, gl.GL_ONE)
        else:
            gl.glBlendFuncSeparate(gl.GL_ONE, gl.GL_ONE_MINUS_SRC_ALPHA, gl.GL_ONE, gl.GL_ONE_MINUS_SRC_ALPHA)
        gl.glDrawArrays(gl.GL_TRIANGLES, 0, 3)
        self.submits += 1

    def close(self):
        gl = getattr(self, "gl", None)
        if gl is not None:
            fbos = tuple(getattr(self, "direct_fbos", {}).values())
            if fbos:
                gl.glDeleteFramebuffers(len(fbos), fbos)
            self.direct_fbos = {}
            if self.framebuffers:
                gl.glDeleteFramebuffers(len(self.framebuffers), self.framebuffers)
            if self.renderbuffers:
                gl.glDeleteRenderbuffers(len(self.renderbuffers), self.renderbuffers)
            if self.textures:
                gl.glDeleteTextures(self.textures)
            if self.buffers:
                gl.glDeleteBuffers(len(self.buffers), self.buffers)
            if self.vao:
                gl.glDeleteVertexArrays(1, [self.vao])
        self.framebuffers = self.renderbuffers = self.textures = self.buffers = ()
        self.vao = 0
        for program in (self.program, self.composite, self.bone_program):
            if program is not None:
                program.close()
        self.program = self.composite = self.bone_program = None
