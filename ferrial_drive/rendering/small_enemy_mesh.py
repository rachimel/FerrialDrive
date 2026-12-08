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
from pathlib import Path

import numpy as np

from .part_pbr import PBR_FUNCTIONS, PBR_UNIFORMS

ROLES = ("assault", "ranged", "guardian", "buffer")
MANIFEST_ROLE = {"assault": "Assault", "ranged": "Ranged", "guardian": "Guardian", "buffer": "Buffer"}
LEGS = ("FL", "FR", "BL", "BR")
MATERIALS = ("Lower", "Upper", "Glow")
# 강체 부품 하체(npz)는 기본색·노멀·Energy 텍스처를 읽는 네 번째 재질을 쓴다. 블록아웃 매니페스트에는 없다.
TEXTURED = len(MATERIALS)
MATERIAL_NAMES = (*MATERIALS, "Textured")
TEXTURE_KINDS = ("basecolor", "normal", "energy")
DEFAULT_ENERGY_COLOR = (1., .08, .07)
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
ROW_FLOATS = 16  # (x, foot_y, yaw, scale), (clipA, secondsA, clipB, secondsB), (weightB, role, hitAngle, hitAmount),
#                  (flash, 예비 3개)
SURFACE_CENTER_CM = 220.  # 플레이어 조명 그림자 축의 기준 높이(PicoRuntimeMesh와 같음)
DEFAULT_MATERIAL_PBR = {"Lower": (.55, .5, .5), "Upper": (.45, .42, .5), "Glow": (0., 1., 0.),
                        "Textured": (.6, .55, .5)}  # (metal, rough, spec)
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
        # 블록아웃은 텍스처가 없다. 정점 형식을 부품 하체와 맞추려고 UV 0·접선 +x를 둔다.
        self.uvs = np.zeros((len(positions), 2), dtype=np.float32)
        self.tangents = np.tile(np.array((1., 0., 0., 1.), dtype=np.float32), (len(positions), 1))
        self.textures = None
        self.role_textures = {}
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

    def interleaved(self):
        """정점 float32 (N, VERTEX_FLOATS): 위치·법선·(본, 재질)·UV·접선(xyz, 손잡이)."""
        return np.ascontiguousarray(np.hstack((self.positions, self.normals, self.attributes, self.uvs,
                                               self.tangents)), dtype=np.float32)

    def shared_vertices(self):
        """같은 위치·법선·본·재질·UV·접선 정점을 합친다. 반환: (정점 float32 (M, VERTEX_FLOATS), 인덱스 uint32 (N,)).

        인덱스 순서·개수는 그대로라 범위(ranges 등)를 그대로 쓴다. 첫 등장 순서를 지켜 읽기 지역성을 유지한다.
        """
        interleaved = self.interleaved()
        _, first, inverse = np.unique(interleaved, axis=0, return_index=True, return_inverse=True)
        order = np.argsort(first)
        rank = np.empty_like(order)
        rank[order] = np.arange(len(order))
        return (np.ascontiguousarray(interleaved[first[order]]),
                rank[inverse.reshape(-1)].astype(np.uint32))

    def nbytes(self):
        return (self.positions.nbytes + self.normals.nbytes + self.attributes.nbytes + self.uvs.nbytes
                + self.tangents.nbytes + self.indices.nbytes)


VERTEX_FLOATS = 14


def load_blockout(path):
    document = json.loads(path.read_text(encoding="utf-8"))
    return BlockoutGeometry(document["operations"])


PART_MESH_ARRAYS = ("positions", "normals", "uvs", "tangents", "attributes")
# 내보낸 피봇 키 → 런타임 피봇 이름. 넓적다리·무릎 축은 같은 무릎 드럼 축(다리 평면의 법선)을 쓴다.
PART_PIVOT_KEYS = {"turret": "hip_yaw_pivot", "shoulder": "thigh_pivot", "knee": "knee_pivot"}


class PartMeshGeometry(BlockoutGeometry):
    """강체 부품 하체(npz, `Tools/blender_pipeline/export_rigid_parts.py` 출력)와 블록아웃의 역할별 상체를 한 배열에 담는다.

    하체는 TEXTURED 재질로 기본색·노멀·Energy 텍스처를 읽는다. 블록아웃 상체는 하체 몸체(본 0) 윗면 높이로 올린다.
    하체는 모든 폴리 수 후보·그림자에서 같은 범위를 공유하고, 상체만 블록아웃의 후보별 범위를 따른다.

    uppers({역할: {"arrays": 부품 상체 배열, "textures": 종류 → 경로}})가 있으면 그 역할은 블록아웃 상체 대신
    부품 상체(전부 상체 본, 런타임 좌표 그대로)를 모든 후보·그림자에 공통으로 쓰고, 자기 텍스처 세트를 쓴다.
    """

    def __init__(self, lower, blockout, textures=None, uppers=None):
        missing = [key for key in PART_MESH_ARRAYS if key not in lower]
        if missing:
            raise ValueError(f"부품 하체 배열 누락: {missing}")
        count = len(lower["positions"])
        if count == 0 or count % 3 or any(len(lower[key]) != count for key in PART_MESH_ARRAYS):
            raise ValueError("부품 하체 배열 길이가 맞지 않는다.")
        bones = lower["attributes"][:, 0]
        if bones.min() < 0 or bones.max() >= UPPER_BONE:
            raise ValueError("부품 하체 본 번호는 하체 본(0~12)이어야 한다.")
        self.source = blockout
        self.materials = dict(blockout.materials, Textured=(1., 1., 1.))
        body_top = float(lower["positions"][bones == 0][:, 2].max())
        lift = body_top - float(blockout.upper_pivot[2])
        self.upper_lift = lift
        columns = {key: [np.asarray(lower[key], dtype=np.float32)] for key in PART_MESH_ARRAYS}
        lower_range = (0, count)
        total = count
        uppers = dict(uppers or {})
        unknown = set(uppers) - set(ROLES)
        if unknown:
            raise ValueError(f"부품 상체의 역할 이름이 잘못됐다: {sorted(unknown)}")
        upper_ranges = {}
        for role in ROLES:
            if role not in uppers:
                continue
            arrays = uppers[role]["arrays"]
            missing = [key for key in PART_MESH_ARRAYS if key not in arrays]
            if missing:
                raise ValueError(f"{role} 부품 상체 배열 누락: {missing}")
            length = len(arrays["positions"])
            if length == 0 or length % 3 or any(len(arrays[key]) != length for key in PART_MESH_ARRAYS):
                raise ValueError(f"{role} 부품 상체 배열 길이가 맞지 않는다.")
            if np.any(arrays["attributes"][:, 0] != UPPER_BONE):
                raise ValueError(f"{role} 부품 상체는 모두 상체 본({UPPER_BONE})이어야 한다.")
            for key in PART_MESH_ARRAYS:
                columns[key].append(np.asarray(arrays[key], dtype=np.float32))
            upper_ranges[role] = (total, length)
            total += length

        def add_roles(source_ranges):
            nonlocal total
            ranges = {"lower": lower_range}
            for role in ROLES:
                if role in upper_ranges:
                    ranges[role] = upper_ranges[role]
                    continue
                start, length = source_ranges[role]
                section = slice(start, start + length)
                positions = blockout.positions[section].copy()
                positions[:, 2] += lift
                columns["positions"].append(positions)
                columns["normals"].append(blockout.normals[section])
                columns["uvs"].append(blockout.uvs[section])
                columns["tangents"].append(blockout.tangents[section])
                columns["attributes"].append(blockout.attributes[section])
                ranges[role] = (total, length)
                total += length
            return ranges

        self.ranges = add_roles(blockout.ranges)
        self.lod_ranges = add_roles(blockout.lod_ranges)
        self.low_ranges = add_roles(blockout.low_ranges)
        self.shadow_ranges = add_roles(blockout.shadow_ranges)
        self.detail_ranges = (self.ranges, self.lod_ranges, self.low_ranges)
        for key, parts in columns.items():
            setattr(self, key, np.ascontiguousarray(np.concatenate(parts), dtype=np.float32))
        self.indices = np.arange(len(self.positions), dtype=np.uint32)
        self.bounds = self.positions.min(axis=0), self.positions.max(axis=0)
        self.upper_pivot = np.array((0., 0., body_top))
        self.pivots = self._part_pivots(lower)
        self.textures = dict(textures) if textures else None
        self.role_textures = {role: dict(uppers[role]["textures"]) for role in upper_ranges
                              if uppers[role].get("textures")}

    def _part_pivots(self, lower):
        pivots = {}
        lower_positions = self.positions[:self.ranges["lower"][1]]
        lower_bones = self.attributes[:self.ranges["lower"][1], 0]
        for leg_index, leg in enumerate(LEGS):
            try:
                info = {name: np.asarray(lower[f"pivot_{leg}_{key}"], dtype=float)
                        for name, key in PART_PIVOT_KEYS.items()}
                axis = np.asarray(lower[f"pivot_{leg}_knee_axis"], dtype=float)
            except KeyError as error:
                raise ValueError(f"부품 하체 피봇 누락: {error}") from None
            axis = axis / np.linalg.norm(axis)
            shin = lower_positions[lower_bones == 1 + leg_index * 3 + 2]
            info.update(shoulder_axis=axis, knee_axis=axis, foot=shin[np.argmin(shin[:, 2])].astype(float))
            pivots[leg] = info
        return pivots


def _load_npz(path):
    with np.load(path, allow_pickle=False) as data:
        return {key: np.asarray(data[key]) for key in data.files}


def load_part_mesh(path, blockout, textures=None, uppers=None):
    """path: 부품 하체 npz. blockout: 역할별 상체를 줄 BlockoutGeometry. textures: 종류 → 이미지 경로.

    uppers: {역할: {"mesh": 부품 상체 npz, "textures": 종류 → 이미지 경로}}. 없는 역할은 블록아웃 상체를 쓴다."""
    for label, kinds in (("부품 하체", textures),
                         *((f"{role} 부품 상체", info.get("textures")) for role, info in (uppers or {}).items())):
        if kinds is not None and set(kinds) != set(TEXTURE_KINDS):
            raise ValueError(f"{label} 텍스처는 {TEXTURE_KINDS} 세 종류가 필요하다.")
    loaded = {role: {"arrays": _load_npz(info["mesh"]), "textures": info.get("textures")}
              for role, info in (uppers or {}).items()}
    return PartMeshGeometry(_load_npz(path), blockout, textures, loaded)


def folder_uppers(folder):
    """부품 메시 폴더의 `upper_<역할>.npz`·`upper_<역할>_<종류>.png`를 load_part_mesh의 uppers로 모은다."""
    folder = Path(folder)
    return {role: {"mesh": folder / f"upper_{role}.npz",
                   "textures": {kind: folder / f"upper_{role}_{kind}.png" for kind in TEXTURE_KINDS}}
            for role in ROLES if (folder / f"upper_{role}.npz").is_file()}


def _signed_angle(rotation, axis):
    """3x3 회전들 (F,3,3) → axis 둘레 부호 있는 각도(라디안). 축 밖 성분은 버린다."""
    vee = np.stack((rotation[:, 2, 1] - rotation[:, 1, 2], rotation[:, 0, 2] - rotation[:, 2, 0],
                    rotation[:, 1, 0] - rotation[:, 0, 1]), axis=1)
    # 축 θ 회전이면 vee = 2 sinθ·axis, trace = 1 + 2 cosθ다.
    return np.arctan2(vee @ axis / 2, (np.trace(rotation, axis1=1, axis2=2) - 1) / 2)


def retarget_pose_table(table, source, target):
    """포즈 표(F, BONES, 4, 4 열 우선)의 동작을 target 형상의 관절 위치로 옮긴다.

    몸체·회전대(수직축)·상체는 부모 기준 회전을 유지하고 회전 중심만 바꾼다.
    넓적다리·정강이는 원래 관절 축 둘레 각도를 꺼내 새 축 둘레로 다시 적용하고, 다리를 드는 방향의 부호를 맞춘다.
    부모 기준 변환에서 회전 중심으로 설명되지 않는 이동(잔여 이동)은 그대로 더한다.
    """
    matrices = np.asarray(table, dtype=np.float64).transpose(0, 1, 3, 2)
    out = np.empty_like(matrices)

    def local(parent_old, bone_old):
        return np.linalg.inv(parent_old) @ bone_old

    def rebuild(parent_new, local_old, pivot_old, pivot_new, rotation_new=None):
        rotation = local_old[:, :3, :3]
        residual = local_old[:, :3, 3] - (pivot_old - rotation @ pivot_old)
        if rotation_new is not None:
            rotation = rotation_new
        result = np.zeros_like(local_old)
        result[:, :3, :3] = rotation
        result[:, :3, 3] = pivot_new - rotation @ pivot_new + residual
        result[:, 3, 3] = 1.
        return parent_new @ result

    def about_axis(axis, angles):
        return np.stack([_rotation(axis, angle)[:3, :3] for angle in angles])

    # 몸체는 몸통 중심(compose_pose와 같은 상체 피봇 높이의 0.7배) 둘레 회전으로 보고 중심만 바꾼다.
    identity = np.broadcast_to(np.eye(4), matrices[:, 0].shape)
    out[:, 0] = rebuild(identity, matrices[:, 0], np.array((0., 0., source.upper_pivot[2] * .7)),
                        np.array((0., 0., target.upper_pivot[2] * .7)))
    for leg_index, leg in enumerate(LEGS):
        base = 1 + leg_index * 3
        old, new = source.pivots[leg], target.pivots[leg]
        hip = rebuild(out[:, 0], local(matrices[:, 0], matrices[:, base]), old["turret"], new["turret"])
        out[:, base] = hip
        segments = ((base + 1, "shoulder", "shoulder_axis", "knee"), (base + 2, "knee", "knee_axis", "foot"))
        parent_new, parent_old = hip, matrices[:, base]
        for bone, pivot, axis, probe in segments:
            local_old = local(parent_old, matrices[:, bone])
            angles = _signed_angle(local_old[:, :3, :3], old[axis])
            sign = (_lift_sign(old[pivot], old[axis], old[probe]) * _lift_sign(new[pivot], new[axis], new[probe]))
            rotation_new = about_axis(new[axis], angles * sign)
            out[:, bone] = rebuild(parent_new, local_old, old[pivot], new[pivot], rotation_new)
            parent_new, parent_old = out[:, bone], matrices[:, bone]
    out[:, UPPER_BONE] = rebuild(out[:, 0], local(matrices[:, 0], matrices[:, UPPER_BONE]), source.upper_pivot,
                                 target.upper_pivot)
    return np.ascontiguousarray(out.transpose(0, 1, 3, 2), dtype=np.float32)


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


# ---------------------------------------------------------------------------
# GPU 배치

VERTEX = b"""#version 430 core
#ifndef BONE_PASS
#define BONE_PASS 0
#endif
layout(location=0) in vec3 position;
layout(location=1) in vec3 normal;
layout(location=2) in vec2 boneMaterial;
layout(location=3) in vec2 uv;
layout(location=4) in vec4 tangent;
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
out vec4 worldTangent;
out vec2 texUv;
out vec3 surfacePosition;
out float flash;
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
    int row = 4 * (firstRow + gl_InstanceID);
    vec4 a = rows[row];
    int bone = int(boneMaterial.x);
#if BONE_PASS
    // Binding 1 holds per-instance model matrices from the bone compute pass.
    mat4 m = poses[(firstRow + gl_InstanceID) * poseBones + bone];
    vec3 p = (m * vec4(position, 1.0)).xyz;
    vec3 n = mat3(m) * normal;
    vec3 t = mat3(m) * tangent.xyz;
#else
    vec4 b = rows[row + 1], c = rows[row + 2];
    mat4 m = samplePose(b.z, b.w, bone);
    if (blendSamples == 4) m = samplePose(b.x, b.y, bone) * (1.0 - c.x) + m * c.x;
    vec3 p = (m * vec4(position, 1.0)).xyz;
    vec3 n = mat3(m) * normal;
    vec3 t = mat3(m) * tangent.xyz;
    float co = cos(a.z), si = sin(a.z);
    p = vec3(co * p.x - si * p.y, si * p.x + co * p.y, p.z) * a.w;
    n = vec3(co * n.x - si * n.y, si * n.x + co * n.y, n.z);
    t = vec3(co * t.x - si * t.y, si * t.x + co * t.y, t.z);
    if (c.w > 0.0) {
        // Directional hit: tilt the whole model away from the hit about a ground axis.
        float angle = hitTilt * c.w;
        vec3 k = vec3(-sin(c.z), cos(c.z), 0.0);
        float ca = cos(angle), sa = sin(angle);
        p = p * ca + cross(k, p) * sa + k * dot(k, p) * (1.0 - ca);
        n = n * ca + cross(k, n) * sa + k * dot(k, n) * (1.0 - ca);
        t = t * ca + cross(k, t) * sa + k * dot(k, t) * (1.0 - ca);
    }
#endif
    worldTangent = vec4(t, tangent.w);
    texUv = uv;
    // Player surface space: centimetres, +y toward the camera (model +y is north), unscaled by screen zoom.
    surfacePosition = vec3(p.x, -p.y, p.z) * (100.0 / max(a.w, 0.0001));
    flash = rows[row + 3].x;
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
    int row = 4 * instance;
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
#ifndef PBR_LIGHTING
#define PBR_LIGHTING 0
#endif
in vec3 worldNormal;
in vec4 worldTangent;
in vec2 texUv;
in vec3 surfacePosition;
in float flash;
flat in int material;
uniform int shadowMode;
uniform vec3 colors[4];
uniform vec3 lightToward;
uniform vec4 materialPbr[4];
uniform vec3 viewDirection;
uniform sampler2D baseMap;
uniform sampler2D normalMap;
uniform sampler2D energyMap;
uniform vec3 energyColor;
out vec4 outColor;
//LIGHTING_FUNCTIONS
vec3 decodeSrgb(vec3 c) {
    return mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), step(vec3(0.04045), c));
}
void main() {
    if (shadowMode == 1) { outColor = vec4(1.0); return; }
    vec3 base = colors[material];
    vec3 color;
    float energy = 0.0;
    if (material == 2) {
        color = linearToSrgb(min(base * 1.6, vec3(1.0)));
    } else {
        vec3 n = normalize(worldNormal);
        if (material == 3) {
            // Textured part mesh: baked sRGB base colour, tangent-space normal map (OpenGL +Y) and energy mask.
            base = decodeSrgb(texture(baseMap, texUv).rgb);
            vec3 t = normalize(worldTangent.xyz - n * dot(n, worldTangent.xyz));
            vec3 bt = cross(n, t) * worldTangent.w;
            vec3 m = texture(normalMap, texUv).xyz * 2.0 - 1.0;
            n = normalize(t * m.x + bt * m.y + n * m.z);
            energy = texture(energyMap, texUv).r;
        }
#if PBR_LIGHTING
        color = shadePbr(base, vec3(n.x, -n.y, n.z), surfacePosition, materialPbr[material].xyz, vec2(0.0), 1.0,
                         viewDirection);
#else
        float diffuse = max(dot(n, lightToward), 0.0);
        float sky = 0.5 + 0.5 * n.z;
        color = linearToSrgb(base * (0.18 + 0.32 * sky + 1.05 * diffuse));
#endif
        color = mix(color, linearToSrgb(min(energyColor * 1.6, vec3(1.0))), clamp(energy, 0.0, 1.0));
    }
    // Hit flash: blend toward white in display space.
    color = mix(color, vec3(1.0), clamp(flash, 0.0, 1.0) * 0.75);
    outColor = vec4(color, 1.0);
}
"""

LAMBERT_FUNCTIONS = b"""vec3 linearToSrgb(vec3 c) {
    return mix(c * 12.92, 1.055 * pow(c, vec3(1.0 / 2.4)) - 0.055, step(vec3(0.0031308), c));
}"""
FRAGMENT_LAMBERT = FRAGMENT.replace(b"//LIGHTING_FUNCTIONS", LAMBERT_FUNCTIONS)
FRAGMENT_PBR = FRAGMENT.replace(b"#version 430 core\n", b"#version 430 core\n#define PBR_LIGHTING 1\n", 1).replace(
    b"//LIGHTING_FUNCTIONS", PBR_FUNCTIONS)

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
uniform vec2 targetSize;  // pixels of the current target; layers share its pixel grid (mask may be scaled)
out vec4 outColor;
void main() {
    vec4 value = texture(layer, gl_FragCoord.xy / targetSize);
    outColor = shadowMode == 1 ? vec4(0.0, 0.0, 0.0, value.r * opacity) : value;
}
"""


def load_pose_table(path):
    """포즈 표 파일(npz: table (F,14,4,4) 열 우선 float32, info (C,4), clips 이름)을 읽는다."""
    with np.load(path, allow_pickle=False) as data:
        table = np.ascontiguousarray(data["table"], dtype=np.float32)
        info = np.ascontiguousarray(data["info"], dtype=np.float32)
        names = tuple(str(name) for name in data["clips"])
    if table.ndim != 4 or table.shape[1:] != (BONES, 4, 4):
        raise ValueError(f"포즈 표 모양이 (F,{BONES},4,4)가 아니다: {table.shape}")
    if info.shape != (len(names), 4) or not names or len(names) > MAX_CLIPS:
        raise ValueError("포즈 표 클립 정보와 이름 수가 맞지 않는다.")
    end = info[:, 0] + info[:, 1]
    if np.any(info[:, 1] < 1) or end.max() > len(table):
        raise ValueError("포즈 표 클립 범위가 표 밖이다.")
    return table, info, names


class SmallEnemyMeshBatch:
    """직접 OpenGL(`native_gl`) 전용. 생성·그리기는 렌더 스레드의 활성 컨텍스트에서 한다.

    행의 (x, foot_y)는 렌더러의 논리 캔버스 좌표, scale은 모델 배율(화면 줌 포함)이다. 투영·뷰포트는 현재 타깃의
    논리 뷰포트와 픽셀 뷰포트를 따르므로 출력 배율·레터박스·축소 타깃에서도 다른 월드 그리기와 같은 자리에 놓인다.
    화면 크기 보조 타깃(그림자 마스크·본체 레이어·깊이)은 현재 타깃 픽셀 크기를 따라 다시 만든다.
    """

    def __init__(self, pico, geometry, size=None, *, msaa=0, shadow_opacity=.45, blend_samples=4,
                 shadow_proxy=False, shadow_depth=False, shadow_divisor=1, indexed=False, bone_pass=False, detail=0,
                 direct_body=False, backface_cull=False, pose_table=None, lighting=None, material_pbr=None,
                 energy_color=None):
        """size는 이전 호출 호환용이며 쓰지 않는다(타깃 크기를 따른다).
        shadow_proxy: 그림자에 대리 형상. shadow_depth: 마스크 깊이로 겹친 그림자 조기 기각.
        shadow_divisor: 마스크 해상도 축소(2면 가로·세로 절반, 합성 때 선형 보간).
        indexed: 같은 정점을 합쳐 인덱스로 그린다(정점 변환 캐시 재사용).
        bone_pass: 컴퓨트로 기체×본 행렬을 프레임당 한 번 만들고 정점은 행렬 하나만 읽는다.
        detail: 본체 고정 폴리 수 후보(0 원본, 1 중간, 2 낮음).
        backface_cull: 본체 패스에서 뒷면 삼각형을 래스터 전에 버린다(그림자 패스는 쓰지 않는다).
        direct_body: 현재 타깃이 텍스처면 본체를 후보 깊이 버퍼로 그 텍스처에 직접 그린다(레이어·합성 제거).
            기본 화면이거나 MSAA면 레이어에 그려 합성한다.
        pose_table: load_pose_table 결과 (table, info, names). 없으면 절차 초안(bake_clips)을 쓴다.
        lighting: 플레이어 조명 파일(lighting.json) 경로. 주면 플레이어와 같은 key 광원·환경·노출의 PBR로 그리고
            그림자 사영도 key 광원 방향을 따른다. 없으면 단순 Lambert(측정 기준선).
        material_pbr: 재질 이름 → (metal, roughness, specular). 없으면 DEFAULT_MATERIAL_PBR.
        energy_color: 텍스처 하체 Energy 마스크의 발광색(선형 RGB). 없으면 DEFAULT_ENERGY_COLOR."""
        from OpenGL import GL as gl

        from ferrial_drive.gl_error_check import raise_if_gl_error
        from .gl_program import COMPUTE_STAGE, FRAGMENT_STAGE, VERTEX_STAGE, ShaderProgram

        if blend_samples not in (2, 4):
            raise ValueError("blend_samples는 2 또는 4다.")
        if shadow_divisor not in (1, 2, 4):
            raise ValueError("shadow_divisor는 1·2·4다.")
        if detail not in range(DETAIL_LEVELS):
            raise ValueError("detail은 0·1·2다.")
        self.gl = gl
        self.pico = pico
        self.native = pico.fdrive_native_gl
        self.geometry = geometry
        self.msaa = msaa
        self.shadow_opacity = shadow_opacity
        self.blend_samples = blend_samples
        self.shadow_proxy = shadow_proxy
        self.shadow_depth = shadow_depth
        self.shadow_divisor = shadow_divisor
        self.indexed = indexed
        self.bone_pass = bone_pass
        self.detail = detail
        self.backface_cull = backface_cull
        self.direct_body = direct_body
        if pose_table is None:
            self.poses, self.clip_info = bake_clips(geometry)
            self.clip_names = tuple(name for name, _, _ in CLIPS)
        else:
            self.poses, self.clip_info, self.clip_names = pose_table
        if len(self.clip_info) > MAX_CLIPS:
            raise ValueError("클립 수가 셰이더 한도를 넘는다.")
        self.clip_index = {name: index for index, name in enumerate(self.clip_names)}
        self.light = None
        self.environment_cache = self.environment_key = None
        self.environment = 0
        self.light_toward = np.asarray(LIGHT_TOWARD, dtype=float) / np.linalg.norm(LIGHT_TOWARD)
        pbr = dict(DEFAULT_MATERIAL_PBR, **(material_pbr or {}))
        self.material_pbr = np.asarray([(*pbr[name], 0.) for name in MATERIAL_NAMES], dtype=np.float32)
        self.energy_color = np.asarray(energy_color or DEFAULT_ENERGY_COLOR, dtype=np.float32)
        self.surface_textures = {}
        # 텍스처 하체·부품 상체는 유닛 1~3에 기본색·노멀·Energy를 묶는다. 세트(하체, 역할별 상체)는 그 범위를
        # 그리기 직전에 바꿔 묶는다. 유닛 0은 환경이다. mesh_state가 쓴 유닛을 되돌린다.
        self.surface_sets = {**({"lower": geometry.textures} if geometry.textures else {}),
                             **getattr(geometry, "role_textures", {})}
        self.texture_units = 1 + len(TEXTURE_KINDS) if self.surface_sets else 1
        self.bind_surfaces = False
        if lighting is not None:
            lighting = Path(lighting)
            self.light = json.loads(lighting.read_text(encoding="utf-8"))
            key = np.asarray(self.light["key_position"][:3], dtype=float) - (0, 0, SURFACE_CENTER_CM)
            toward = np.array((key[0], -key[1], key[2]))  # 표면(+y 카메라 쪽) → 모델(+y 북쪽)
            self.light_toward = toward / np.linalg.norm(toward)
        # 클립 길이(초): 반복 클립은 frames/fps, 단발 클립은 (frames-1)/fps.
        self.clip_seconds = {name: float((info[1] - (0 if info[2] > .5 else 1)) / info[3])
                             for name, info in zip(self.clip_names, self.clip_info)}
        self.program = self.composite = self.bone_program = None
        self.vao = 0
        self.buffers = ()
        self.target_size = None
        self.textures = {}
        self.framebuffers = {}
        self.renderbuffers = {}
        self.direct_fbos = {}
        self.bone_capacity = 0
        self.bone_count = 0
        self.bones_ready = False
        self.row_capacity = 0
        self.storage = {}
        self.target_storage = {}
        self.submits = 0
        self.direct_draws = 0
        try:
            vertex_source = VERTEX_BONE_PASS if bone_pass else VERTEX
            fragment_source = FRAGMENT_PBR if self.light is not None else FRAGMENT_LAMBERT
            self.program = ShaderProgram(pico, ((VERTEX_STAGE, vertex_source), (FRAGMENT_STAGE, fragment_source)),
                                         ("firstRow", "poseBones", "shadowMode", "blendSamples", "clips",
                                          "canvasProjection", "camera", "pixelsPerMeter", "depthRange", "lightToward",
                                          "hitTilt", "colors", "materialPbr", "viewDirection", "baseMap", "normalMap",
                                          "energyMap", "energyColor", *PBR_UNIFORMS))
            if self.light is not None:
                from .atlas_texture_cache import AtlasTextureCache

                self.environment_cache = AtlasTextureCache(pico, synchronize_upload=False)
                self.environment_key, environment = self.environment_cache.acquire(self.light["environment"],
                                                                                   lighting.parent)
            self.composite = ShaderProgram(pico, ((VERTEX_STAGE, COMPOSITE_VERTEX), (FRAGMENT_STAGE, COMPOSITE_FRAGMENT)),
                                           ("layer", "shadowMode", "opacity", "targetSize"))
            if bone_pass:
                self.bone_program = ShaderProgram(pico, ((COMPUTE_STAGE, BONE_COMPUTE),),
                                                  ("instanceCount", "poseBones", "blendSamples", "clips", "hitTilt"))
            with self.native.shader_pass(self), self.native.mesh_state(self.texture_units, initializing=True):
                self._create_mesh_resources()
                for key, paths in self.surface_sets.items():
                    self._create_surface_textures(key, paths)
                if self.light is not None:
                    gl.glActiveTexture(gl.GL_TEXTURE0)
                    if pico.SDL_GL_BindTexture(environment["texture"], None, None):
                        raise RuntimeError("소형 적 환경 텍스처를 OpenGL과 연결할 수 없다.")
                    self.environment = int(gl.glGetIntegerv(gl.GL_TEXTURE_BINDING_2D))
            raise_if_gl_error(gl, "소형 적 3D 메시 자원")
        except BaseException:
            self.close()
            raise

    # -- 자원 -----------------------------------------------------------------

    def _create_mesh_resources(self):
        gl, g = self.gl, self.geometry
        self.vao = gl.glGenVertexArrays(1)
        vertex, index, rows, poses, bones = gl.glGenBuffers(5)
        self.buffers = (vertex, index, rows, poses, bones)
        if self.indexed:
            interleaved, indices = g.shared_vertices()
        else:
            interleaved = g.interleaved()
            indices = g.indices
        gl.glBindVertexArray(self.vao)
        gl.glBindBuffer(gl.GL_ARRAY_BUFFER, vertex)
        gl.glBufferData(gl.GL_ARRAY_BUFFER, interleaved.nbytes, interleaved, gl.GL_STATIC_DRAW)
        stride = VERTEX_FLOATS * 4
        for location, (count, offset) in enumerate(((3, 0), (3, 12), (2, 24), (2, 32), (4, 40))):
            gl.glEnableVertexAttribArray(location)
            gl.glVertexAttribPointer(location, count, gl.GL_FLOAT, gl.GL_FALSE, stride, ct.c_void_p(offset))
        gl.glBindBuffer(gl.GL_ELEMENT_ARRAY_BUFFER, index)
        gl.glBufferData(gl.GL_ELEMENT_ARRAY_BUFFER, indices.nbytes, indices, gl.GL_STATIC_DRAW)
        gl.glBindVertexArray(self.native.default_vao.value)
        gl.glBindBuffer(gl.GL_ARRAY_BUFFER, 0)
        gl.glBindBuffer(gl.GL_SHADER_STORAGE_BUFFER, poses)
        gl.glBufferData(gl.GL_SHADER_STORAGE_BUFFER, self.poses.nbytes, self.poses, gl.GL_STATIC_DRAW)
        gl.glBindBuffer(gl.GL_SHADER_STORAGE_BUFFER, 0)
        self.storage.update(vertex_bytes=interleaved.nbytes, index_bytes=indices.nbytes, pose_bytes=self.poses.nbytes)
        self.vertex_count = len(interleaved)

    def _create_surface_textures(self, key, paths):
        """세트 key의 기본색(sRGB 값 그대로 올리고 셰이더에서 선형화)·노멀·Energy 이미지를 밉맵 텍스처로 올린다.

        이미지 첫 행은 위쪽이고 UV v=0은 아래쪽이라 위아래를 뒤집어 올린다."""
        from PIL import Image

        gl = self.gl
        names = self.surface_textures.setdefault(key, {})
        for kind in TEXTURE_KINDS:
            with Image.open(paths[kind]) as image:
                image = image.convert("RGBA").transpose(Image.Transpose.FLIP_TOP_BOTTOM)
                width, height = image.size
                pixels = image.tobytes()
            name = int(np.atleast_1d(gl.glGenTextures(1))[0])
            gl.glBindTexture(gl.GL_TEXTURE_2D, name)
            gl.glTexImage2D(gl.GL_TEXTURE_2D, 0, gl.GL_RGBA8, width, height, 0, gl.GL_RGBA, gl.GL_UNSIGNED_BYTE,
                            pixels)
            gl.glGenerateMipmap(gl.GL_TEXTURE_2D)
            for key, value in ((gl.GL_TEXTURE_MIN_FILTER, gl.GL_LINEAR_MIPMAP_LINEAR),
                               (gl.GL_TEXTURE_MAG_FILTER, gl.GL_LINEAR),
                               (gl.GL_TEXTURE_WRAP_S, gl.GL_CLAMP_TO_EDGE), (gl.GL_TEXTURE_WRAP_T, gl.GL_CLAMP_TO_EDGE)):
                gl.glTexParameteri(gl.GL_TEXTURE_2D, key, value)
            gl.glBindTexture(gl.GL_TEXTURE_2D, 0)
            names[kind] = name
            self.storage[f"texture_{key}_{kind}_bytes"] = width * height * 4 * 4 // 3

    def _bind_surface(self, key):
        """세트 key의 텍스처를 유닛 1~3에 묶는다. 세트가 없으면(블록아웃 상체) 그대로 둔다."""
        names = self.surface_textures.get(key)
        if not names:
            return
        gl = self.gl
        for unit, kind in enumerate(TEXTURE_KINDS, 1):
            gl.glActiveTexture(gl.GL_TEXTURE0 + unit)
            gl.glBindTexture(gl.GL_TEXTURE_2D, names[kind])
        gl.glActiveTexture(gl.GL_TEXTURE0)

    def _texture(self, internal, fmt, size, sampling):
        gl = self.gl
        name = int(np.atleast_1d(gl.glGenTextures(1))[0])
        gl.glBindTexture(gl.GL_TEXTURE_2D, name)
        gl.glTexImage2D(gl.GL_TEXTURE_2D, 0, internal, size[0], size[1], 0, fmt, gl.GL_UNSIGNED_BYTE, None)
        for key, value in ((gl.GL_TEXTURE_MIN_FILTER, sampling), (gl.GL_TEXTURE_MAG_FILTER, sampling),
                           (gl.GL_TEXTURE_WRAP_S, gl.GL_CLAMP_TO_EDGE), (gl.GL_TEXTURE_WRAP_T, gl.GL_CLAMP_TO_EDGE)):
            gl.glTexParameteri(gl.GL_TEXTURE_2D, key, value)
        gl.glBindTexture(gl.GL_TEXTURE_2D, 0)
        return name

    def _renderbuffer(self, internal, size, samples=0):
        gl = self.gl
        name = int(np.atleast_1d(gl.glGenRenderbuffers(1))[0])
        gl.glBindRenderbuffer(gl.GL_RENDERBUFFER, name)
        if samples:
            gl.glRenderbufferStorageMultisample(gl.GL_RENDERBUFFER, samples, internal, size[0], size[1])
        else:
            gl.glRenderbufferStorage(gl.GL_RENDERBUFFER, internal, size[0], size[1])
        gl.glBindRenderbuffer(gl.GL_RENDERBUFFER, 0)
        return name

    def _framebuffer(self, label, color=None, depth=None, *, color_is_renderbuffer=False):
        gl = self.gl
        name = int(np.atleast_1d(gl.glGenFramebuffers(1))[0])
        gl.glBindFramebuffer(gl.GL_DRAW_FRAMEBUFFER, name)
        if color is not None:
            if color_is_renderbuffer:
                gl.glFramebufferRenderbuffer(gl.GL_DRAW_FRAMEBUFFER, gl.GL_COLOR_ATTACHMENT0, gl.GL_RENDERBUFFER,
                                             color)
            else:
                gl.glFramebufferTexture2D(gl.GL_DRAW_FRAMEBUFFER, gl.GL_COLOR_ATTACHMENT0, gl.GL_TEXTURE_2D, color, 0)
        if depth is not None:
            gl.glFramebufferRenderbuffer(gl.GL_DRAW_FRAMEBUFFER, gl.GL_DEPTH_ATTACHMENT, gl.GL_RENDERBUFFER, depth)
        if gl.glCheckFramebufferStatus(gl.GL_DRAW_FRAMEBUFFER) != gl.GL_FRAMEBUFFER_COMPLETE:
            gl.glDeleteFramebuffers(1, [name])
            raise RuntimeError(f"소형 적 3D {label} 타깃이 완전하지 않다.")
        return name

    def _release_targets(self):
        gl = self.gl
        fbos = list(self.framebuffers.values()) + list(self.direct_fbos.values())
        if fbos:
            gl.glDeleteFramebuffers(len(fbos), fbos)
        if self.renderbuffers:
            gl.glDeleteRenderbuffers(len(self.renderbuffers), list(self.renderbuffers.values()))
        if self.textures:
            gl.glDeleteTextures(list(self.textures.values()))
        self.framebuffers, self.renderbuffers, self.textures, self.direct_fbos = {}, {}, {}, {}
        self.target_storage = {}
        self.target_size = None

    def _ensure_targets(self, size, *, layer):
        """현재 타깃 픽셀 크기의 깊이·그림자 마스크, 필요하면 본체 레이어를 준비한다. 패스 안에서 부른다."""
        gl = self.gl
        # 텍스처 생성 바인딩이 mesh_state가 되돌리는 유닛 0 안에 머물게 한다.
        gl.glActiveTexture(gl.GL_TEXTURE0)
        if size != self.target_size:
            self._release_targets()
            self.target_size = size
            w, h = size
            d = self.shadow_divisor
            mask_size = (max(1, w // d), max(1, h // d))
            self.renderbuffers["depth"] = self._renderbuffer(gl.GL_DEPTH_COMPONENT24, size)
            self.textures["mask"] = self._texture(gl.GL_R8, gl.GL_RED, mask_size,
                                                  gl.GL_LINEAR if d > 1 else gl.GL_NEAREST)
            mask_depth = None
            if self.shadow_depth:
                mask_depth = self.renderbuffers["mask_depth"] = self._renderbuffer(gl.GL_DEPTH_COMPONENT24, mask_size)
            self.framebuffers["mask"] = self._framebuffer("그림자 마스크", self.textures["mask"], mask_depth)
            self.mask_size = mask_size
            self.target_storage.update(depth_bytes=w * h * 4, shadow_mask_bytes=mask_size[0] * mask_size[1],
                                       shadow_depth_bytes=mask_size[0] * mask_size[1] * 4 if mask_depth else 0)
        if layer and "layer" not in self.framebuffers:
            w, h = size
            self.textures["body"] = self._texture(gl.GL_RGBA8, gl.GL_RGBA, size, gl.GL_NEAREST)
            if self.msaa:
                self.renderbuffers["msaa_color"] = self._renderbuffer(gl.GL_RGBA8, size, self.msaa)
                self.renderbuffers["msaa_depth"] = self._renderbuffer(gl.GL_DEPTH_COMPONENT24, size, self.msaa)
                self.framebuffers["resolve"] = self._framebuffer("본체 해석", self.textures["body"])
                self.framebuffers["layer"] = self._framebuffer("MSAA 본체", self.renderbuffers["msaa_color"],
                                                               self.renderbuffers["msaa_depth"],
                                                               color_is_renderbuffer=True)
                self.target_storage.update(msaa_color_bytes=w * h * 4 * self.msaa, msaa_depth_bytes=w * h * 4 * self.msaa)
            else:
                self.framebuffers["layer"] = self._framebuffer("본체", self.textures["body"], self.renderbuffers["depth"])
            self.target_storage.update(body_texture_bytes=w * h * 4)

    def gpu_bytes(self):
        total = sum(self.storage.values()) + sum(self.target_storage.values()) + self.row_capacity + self.bone_capacity
        return dict(self.storage, **self.target_storage, row_bytes=self.row_capacity, bone_bytes=self.bone_capacity,
                    total=total)

    # -- 프레임 -----------------------------------------------------------------

    def upload_rows(self, rows):
        """rows: float32 (N, ROW_FLOATS). 역할 순으로 정렬돼 있어야 한다."""
        gl = self.gl
        gl.glBindBuffer(gl.GL_SHADER_STORAGE_BUFFER, self.buffers[2])
        size = max(rows.nbytes, ROW_FLOATS * 4)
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

    def _uniforms(self, shadow, logical):
        gl, u = self.gl, self.program.uniforms
        e = radians(CAMERA_ELEVATION_DEGREES)
        _, _, width, height = logical
        gl.glUniform1i(u["poseBones"], BONES)
        gl.glUniform1i(u["shadowMode"], int(shadow))
        gl.glUniform1i(u["blendSamples"], self.blend_samples)
        gl.glUniform4fv(u["clips"], len(self.clip_info), self.clip_info)
        # 렌더러 규약: 기본 화면은 y를 뒤집고, 텍스처 타깃은 뒤집지 않는다(화면 복사 때 맞춰진다).
        flip = -1. if self.native.target is None else 1.
        gl.glUniform4f(u["canvasProjection"], 2 / width, flip * 2 / height, -1., -flip)
        gl.glUniform2f(u["camera"], sin(e), cos(e))
        gl.glUniform1f(u["pixelsPerMeter"], PIXELS_PER_METER)
        gl.glUniform1f(u["hitTilt"], radians(HIT_TILT_DEGREES))
        reach = 8 * PIXELS_PER_METER * 4  # 모델 반경(미터)·배율 여유
        low = -reach
        high = height * cos(e) + reach
        gl.glUniform2f(u["depthRange"], low, 1 / (high - low))
        gl.glUniform3f(u["lightToward"], *self.light_toward)
        colors = [self.geometry.materials.get(name, (1., 1., 1.)) for name in MATERIAL_NAMES]
        gl.glUniform3fv(u["colors"], len(MATERIAL_NAMES), np.asarray(colors, dtype=np.float32))
        self.bind_surfaces = bool(self.surface_textures) and not shadow
        if self.bind_surfaces:
            gl.glUniform3f(u["energyColor"], *self.energy_color)
            for unit, uniform in enumerate(("baseMap", "normalMap", "energyMap"), 1):
                gl.glUniform1i(u[uniform], unit)
        if self.light is not None and not shadow:
            # 플레이어 표면 좌표의 시선(카메라 쪽 +y, 고도 e)과 조명 상수. 환경은 유닛 0(mesh_state가 되돌림).
            gl.glUniform3f(u["viewDirection"], 0., cos(e), sin(e))
            gl.glUniform4fv(u["materialPbr"], len(MATERIAL_NAMES), self.material_pbr)
            for key, name in (("pbrEnvironmentSize", "environment_size"), ("pbrKeyPosition", "key_position"),
                              ("pbrKeyColor", "key_color"), ("pbrKeyDirection", "key_direction")):
                gl.glUniform4f(u[key], *self.light[name])
            gl.glUniform1f(u["pbrExposure"], self.light["exposure"])
            gl.glUniform1i(u["pbrEnvironment"], 0)
            gl.glActiveTexture(gl.GL_TEXTURE0)
            gl.glBindTexture(gl.GL_TEXTURE_2D, self.environment)

    def _submit(self, counts, ranges=None):
        gl, g = self.gl, self.geometry
        ranges = ranges or g.ranges
        u = self.program.uniforms
        total = int(sum(counts))
        start, count = ranges["lower"]
        if self.bind_surfaces:
            self._bind_surface("lower")
        gl.glUniform1i(u["firstRow"], 0)
        gl.glDrawElementsInstanced(gl.GL_TRIANGLES, count, gl.GL_UNSIGNED_INT, ct.c_void_p(start * 4), total)
        self.submits += 1
        first = 0
        for role, role_count in zip(ROLES, counts):
            if role_count:
                start, count = ranges[role]
                if self.bind_surfaces:
                    self._bind_surface(role)
                gl.glUniform1i(u["firstRow"], first)
                gl.glDrawElementsInstanced(gl.GL_TRIANGLES, count, gl.GL_UNSIGNED_INT, ct.c_void_p(start * 4),
                                           role_count)
                self.submits += 1
            first += role_count

    @contextmanager
    def _pass(self):
        """(논리 뷰포트, 픽셀 뷰포트, 타깃 픽셀 크기)를 넘긴다. 시저는 끈다(패스 종료가 렌더러 값으로 되돌린다)."""
        native = self.native
        with native.shader_pass(self) as pixel_viewport, native.mesh_state(self.texture_units):
            gl = self.gl
            gl.glDisable(gl.GL_SCISSOR_TEST)
            try:
                yield gl, native.viewport(), tuple(pixel_viewport), tuple(native.target_size())
            finally:
                target = native.target
                gl.glBindFramebuffer(gl.GL_READ_FRAMEBUFFER, target.framebuffer if target else 0)

    def draw_shadows(self, counts):
        """그림자 마스크를 만들고 현재 타깃의 바닥을 어둡게 한다. counts는 역할별 기체 수다."""
        if not sum(counts) or self.shadow_opacity <= 0:
            return
        with self._pass() as (gl, logical, pixels, size):
            self._ensure_targets(size, layer=False)
            d = self.shadow_divisor
            gl.glBindFramebuffer(gl.GL_DRAW_FRAMEBUFFER, self.framebuffers["mask"])
            gl.glViewport(0, 0, *self.mask_size)
            gl.glClearColor(0, 0, 0, 0)
            if self.shadow_depth:
                # 지면에 사영한 점의 깊이는 그 지면 위치로만 정해진다. 같은 픽셀의 두 번째 그림자부터 일찍 버린다.
                gl.glClear(gl.GL_COLOR_BUFFER_BIT | gl.GL_DEPTH_BUFFER_BIT)
                gl.glEnable(gl.GL_DEPTH_TEST)
                gl.glDepthFunc(gl.GL_LESS)
            else:
                gl.glClear(gl.GL_COLOR_BUFFER_BIT)
            gl.glViewport(*(value // d for value in pixels))
            gl.glDisable(gl.GL_BLEND)
            self._prepare_bones()
            gl.glUseProgram(self.program.handle)
            self._uniforms(True, logical)
            self._bind_mesh()
            self._submit(counts, self.geometry.shadow_ranges if self.shadow_proxy else None)
            gl.glDisable(gl.GL_DEPTH_TEST)
            self._composite(self.textures["mask"], pixels, size, shadow=True)

    def _direct_target(self, size):
        """현재 월드 타깃 텍스처 색 + 후보 깊이 버퍼의 FBO. (텍스처 이름, 크기)마다 한 번 만든다."""
        target = self.native.target
        key = (target.name, size)
        fbo = self.direct_fbos.get(key)
        if fbo is None:
            fbo = self.direct_fbos[key] = self._framebuffer("직접 그리기", target.name, self.renderbuffers["depth"])
        return fbo

    def uses_direct(self):
        target = self.native.target
        return bool(self.direct_body and not self.msaa and target is not None and target.framebuffer)

    def draw_bodies(self, counts):
        if not sum(counts):
            return
        with self._pass() as (gl, logical, pixels, size):
            direct = self.uses_direct()
            self._ensure_targets(size, layer=not direct)
            if direct:
                # 월드 색은 지우지 않고 깊이만 지운다. 본체는 불투명이라 합성 없이 덮어쓴다.
                gl.glBindFramebuffer(gl.GL_DRAW_FRAMEBUFFER, self._direct_target(size))
                gl.glViewport(*pixels)
                gl.glClear(gl.GL_DEPTH_BUFFER_BIT)
                self.direct_draws += 1
            else:
                gl.glBindFramebuffer(gl.GL_DRAW_FRAMEBUFFER, self.framebuffers["layer"])
                gl.glViewport(0, 0, *size)
                gl.glClearColor(0, 0, 0, 0)
                gl.glClear(gl.GL_COLOR_BUFFER_BIT | gl.GL_DEPTH_BUFFER_BIT)
                gl.glViewport(*pixels)
            gl.glEnable(gl.GL_DEPTH_TEST)
            gl.glDepthFunc(gl.GL_LESS)
            gl.glDisable(gl.GL_BLEND)
            self._prepare_bones()
            gl.glUseProgram(self.program.handle)
            self._uniforms(False, logical)
            self._bind_mesh()
            if self.backface_cull:
                # 면은 바깥쪽 반시계다. 기본 화면은 y를 뒤집어 그대로 반시계, 텍스처 타깃은 거울이라 시계가 앞면.
                gl.glEnable(gl.GL_CULL_FACE)
                gl.glCullFace(gl.GL_BACK)
                gl.glFrontFace(gl.GL_CCW if self.native.target is None else gl.GL_CW)
            self._submit(counts, self.geometry.detail_ranges[self.detail])
            gl.glDisable(gl.GL_CULL_FACE)
            gl.glDisable(gl.GL_DEPTH_TEST)
            if direct:
                return
            if self.msaa:
                gl.glBindFramebuffer(gl.GL_READ_FRAMEBUFFER, self.framebuffers["layer"])
                gl.glBindFramebuffer(gl.GL_DRAW_FRAMEBUFFER, self.framebuffers["resolve"])
                gl.glBlitFramebuffer(0, 0, size[0], size[1], 0, 0, size[0], size[1],
                                     gl.GL_COLOR_BUFFER_BIT, gl.GL_NEAREST)
            self._composite(self.textures["body"], pixels, size, shadow=False)

    def _composite(self, texture, pixels, size, *, shadow):
        gl = self.gl
        target = self.native.target
        gl.glBindFramebuffer(gl.GL_DRAW_FRAMEBUFFER, target.framebuffer if target else 0)
        gl.glViewport(*pixels)
        gl.glBindVertexArray(self.native.default_vao.value)
        gl.glUseProgram(self.composite.handle)
        u = self.composite.uniforms
        gl.glUniform1i(u["layer"], 0)
        gl.glUniform1i(u["shadowMode"], int(shadow))
        gl.glUniform1f(u["opacity"], self.shadow_opacity)
        gl.glUniform2f(u["targetSize"], *size)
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
            self._release_targets()
            if self.buffers:
                gl.glDeleteBuffers(len(self.buffers), self.buffers)
            if self.vao:
                gl.glDeleteVertexArrays(1, [self.vao])
            names = [name for group in getattr(self, "surface_textures", {}).values() for name in group.values()]
            if names:
                gl.glDeleteTextures(len(names), names)
        self.surface_textures = {}
        self.buffers = ()
        self.vao = 0
        for program in (self.program, self.composite, self.bone_program):
            if program is not None:
                program.close()
        self.program = self.composite = self.bone_program = None
        if self.environment_cache is not None:
            if self.environment_key is not None:
                self.environment_cache.release(self.environment_key)
            self.environment_key = None
            self.environment_cache = None
