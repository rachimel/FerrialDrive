"""r28 소형 적의 Unreal 강체 리그·동작 요청을 만든다.

- 골격: 게임 포즈 표와 같은 14본(몸체, 다리 4×회전대·넓적다리·정강이, 상체). 본 위치는
  `BlockoutGeometry.pivots`·`upper_pivot`과 같고, Blender m → Unreal cm(y 부호 반전)으로 옮긴다.
- 동작: Blender 모델 좌표에서 몸체·상체 자세와 발 목표를 정하고 다리 IK(회전대 yaw → 어깨·무릎 핀 축 회전)로
  각 본의 모델 행렬을 구한다. 이를 부모 기준 로컬 회전·이동 델타로 바꿔 `animation_clip`의 12fps 키로 쓴다.
  키마다 값을 직접 넣고(bake_substeps=1) 사이 보간은 Unreal이 한다.
- `preview`는 Unreal 없이 같은 자세를 30fps 포즈 표로 구워 게임 렌더러로 미리 본다(제작 검토용).

실행: python automate/small_enemy_motion.py requests|preview|check
"""

import argparse
import json
from math import acos, atan2, cos, exp, pi, radians, sin
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "automate/unreal"))

from ferrial_drive.rendering.small_enemy_mesh import LEGS, UPPER_BONE, load_blockout, load_part_mesh  # noqa: E402
import pose_math  # noqa: E402

BLOCKOUT = ROOT / "data/runtime/enemy_mesh/small_r28/blockout.json"
# 동작 대상. r28은 블록아웃 하체, small_v2는 텍스처 강체 부품 하체(블록아웃은 역할별 상체)다.
# 대상마다 작업 폴더와 Unreal 에셋 경로를 따로 써서 이전 대상의 에셋을 덮어쓰지 않는다.
TARGETS = {
    "r28": {"work": "automate/workspace/enemy_small_r28",
            "skeletal_mesh": "/Game/MechLab/FreshRigEnemySmallR28/SK_FreshRig",
            "animation_root": "/Game/MechLab/EnemySmallR28"},
    "small_v2": {"work": "automate/workspace/enemy_small_v2",
                 "skeletal_mesh": "/Game/MechLab/FreshRigEnemySmallV2/SK_FreshRig",
                 "animation_root": "/Game/MechLab/EnemySmallV2",
                 "part_mesh": "data/runtime/enemy_mesh/small_v2/lower.npz"},
}
TARGET = "r28"
WORK = TARGETS[TARGET]["work"]
SKELETAL_MESH = TARGETS[TARGET]["skeletal_mesh"]
ANIMATION_ROOT = TARGETS[TARGET]["animation_root"]
KEY_FPS = 12
TABLE_FPS = 30
SEGMENTS = ("hip", "femur", "tibia")
# 포즈 표 본 순서(small_enemy_mesh._bone_of와 같다).
BONE_NAMES = ("body", *(f"{segment}_{leg.lower()}" for leg in LEGS for segment in SEGMENTS), "upper")
UE_FLIP = np.diag((1., -1., 1.))


def configure(target):
    """대상의 작업 폴더·Unreal 경로를 고르고 형상을 읽는다."""
    global TARGET, WORK, SKELETAL_MESH, ANIMATION_ROOT
    if target not in TARGETS:
        raise ValueError(f"알 수 없는 동작 대상: {target}")
    TARGET = target
    row = TARGETS[target]
    WORK, SKELETAL_MESH, ANIMATION_ROOT = row["work"], row["skeletal_mesh"], row["animation_root"]
    blockout = load_blockout(BLOCKOUT)
    return load_part_mesh(ROOT / row["part_mesh"], blockout) if "part_mesh" in row else blockout

# 이름, 12fps 키 프레임 수, 반복. 순서가 클립 번호다. 사망 유형 클립은 JSON 순서대로 뒤에 붙는다.
BASE_CLIPS = (("walk", 24, True), ("windup", 8, False), ("attack", 4, False), ("recovery", 6, False),
         ("fire", 6, False), ("hit", 6, False), ("break", 18, False), ("death", 12, False))

# 걷기는 역할별 보행 파라미터 JSON(WALK_TYPES)으로 정한다.


# ---------------------------------------------------------------------------
# 행렬


def translation(offset):
    matrix = np.eye(4)
    matrix[:3, 3] = offset
    return matrix


def rotation(axis, angle):
    axis = np.asarray(axis, dtype=float)
    x, y, z = axis / np.linalg.norm(axis)
    c, s = cos(angle), sin(angle)
    matrix = np.eye(4)
    matrix[:3, :3] = [[c + x * x * (1 - c), x * y * (1 - c) - z * s, x * z * (1 - c) + y * s],
                      [y * x * (1 - c) + z * s, c + y * y * (1 - c), y * z * (1 - c) - x * s],
                      [z * x * (1 - c) - y * s, z * y * (1 - c) + x * s, c + z * z * (1 - c)]]
    return matrix


def about(point, matrix):
    return translation(point) @ matrix @ translation(-np.asarray(point, dtype=float))


def euler(yaw=0., pitch=0., roll=0.):
    """라디안. pitch 양수는 기수를 숙이고(+y 축), roll 양수는 오른쪽(-y)을 내린다(+x 축)."""
    return rotation((0, 0, 1), yaw) @ rotation((0, 1, 0), pitch) @ rotation((1, 0, 0), roll)


def signed_angle(axis, a, b):
    return atan2(float(np.dot(axis, np.cross(a, b))), float(np.dot(a, b)))


def smooth(value):
    value = min(1., max(0., value))
    return value * value * (3 - 2 * value)


def lerp(a, b, t):
    return a + (b - a) * t


# ---------------------------------------------------------------------------
# 자세 → 본 행렬


class Rig:
    def __init__(self, geometry):
        self.geometry = geometry
        self.pivots = geometry.pivots
        # 몸체 회전 중심: compose_pose와 같은 상체 피봇 높이 × 0.7(r28은 0.77m).
        self.body_pivot = np.array((0., 0., float(geometry.upper_pivot[2]) * .7))
        self.upper_pivot = np.asarray(geometry.upper_pivot, dtype=float)
        self.rest_feet = {leg: self.pivots[leg]["foot"].copy() for leg in LEGS}
        self.lengths = {}
        for leg in LEGS:
            p = self.pivots[leg]
            self.lengths[leg] = (np.linalg.norm(p["knee"] - p["shoulder"]), np.linalg.norm(p["foot"] - p["knee"]))
        self.reach_violations = []

    def _lowest(self, matrices, bones=(0, 1, 4, 7, 10, UPPER_BONE)):
        g = self.geometry
        if not hasattr(self, "_vertices"):
            self._vertices = np.hstack((g.positions, np.ones((len(g.positions), 1))))
            self._bones = g.attributes[:, 0].astype(int)
        mask = np.isin(self._bones, bones)
        return float(np.einsum("nj,nj->n", matrices[self._bones[mask]][:, 2, :], self._vertices[mask]).min())

    def bone_positions(self):
        """본 이름 → Blender 모델 좌표(m) 피봇."""
        result = {"body": self.body_pivot, "upper": self.upper_pivot}
        for leg in LEGS:
            p = self.pivots[leg]
            for segment, key in zip(SEGMENTS, ("turret", "shoulder", "knee")):
                result[f"{segment}_{leg.lower()}"] = p[key]
        return result

    def parents(self):
        result = {"body": "Root", "upper": "body"}
        for leg in LEGS:
            low = leg.lower()
            result[f"hip_{low}"], result[f"femur_{low}"], result[f"tibia_{low}"] = "body", f"hip_{low}", f"femur_{low}"
        return result

    def _leg(self, leg, body, target):
        """몸체 행렬 body와 모델 좌표 발 목표로 (회전대, 넓적다리, 정강이) 행렬을 푼다."""
        p = self.pivots[leg]
        local = (np.linalg.inv(body) @ np.append(target, 1))[:3]
        turret, shoulder, knee, foot = p["turret"], p["shoulder"], p["knee"], p["foot"]
        normal = p["shoulder_axis"]
        offset = float(np.dot((shoulder - turret)[:2], normal[:2]))
        g = local[:2] - turret[:2]
        radius = float(np.hypot(*g))
        phi, theta = atan2(g[1], g[0]), atan2(normal[1], normal[0])
        spread = acos(max(-1., min(1., offset / radius)))
        candidates = [phi - theta - spread, phi - theta + spread]
        yaw = min(((value + pi) % (2 * pi) - pi for value in candidates), key=abs)
        hip = about(turret, rotation((0, 0, 1), yaw))
        aligned = (np.linalg.inv(hip) @ np.append(local, 1))[:3]
        upper_length, lower_length = self.lengths[leg]
        delta = aligned - shoulder
        distance = float(np.linalg.norm(delta))
        low, high = abs(upper_length - lower_length) + 1e-4, upper_length + lower_length - 1e-4
        if not low <= distance <= high:
            self.reach_violations.append((leg, distance, high))
            distance = min(high, max(low, distance))
            delta = delta / np.linalg.norm(delta) * distance
        along = (upper_length ** 2 - lower_length ** 2 + distance ** 2) / (2 * distance)
        height = np.sqrt(max(0., upper_length ** 2 - along ** 2))
        direction = delta / distance
        bend = np.cross(normal, direction)
        rest_side = np.sign(np.dot(np.cross(normal, foot - shoulder), knee - shoulder)) or 1.
        new_knee = shoulder + direction * along + bend * height * rest_side
        femur_angle = signed_angle(normal, knee - shoulder, new_knee - shoulder)
        thigh = about(shoulder, rotation(normal, femur_angle))
        shin_rest = (thigh @ np.append(foot, 1))[:3] - new_knee
        tibia_angle = signed_angle(p["knee_axis"], shin_rest, shoulder + delta - new_knee)
        shin = about(knee, rotation(p["knee_axis"], tibia_angle))
        hip_world = body @ hip
        thigh_world = hip_world @ thigh
        return hip_world, thigh_world, thigh_world @ shin

    def solve(self, pose):
        """pose: body·body_rotation·upper·upper_rotation(3×3 포함 4×4)·feet{leg: 목표}. 반환 (14, 4, 4)."""
        body = translation(pose.get("body", (0, 0, 0))) @ about(self.body_pivot, pose.get("body_rotation", np.eye(4)))
        matrices = np.empty((len(BONE_NAMES), 4, 4))
        matrices[0] = body
        feet = pose.get("feet", {})
        for index, leg in enumerate(LEGS):
            target = np.asarray(feet.get(leg, self.rest_feet[leg]), dtype=float)
            matrices[1 + index * 3:4 + index * 3] = self._leg(leg, body, target)
        matrices[UPPER_BONE] = (body @ translation(pose.get("upper", (0, 0, 0)))
                                @ about(self.upper_pivot, pose.get("upper_rotation", np.eye(4))))
        return matrices

    def controls(self, matrices):
        """본 모델 행렬(Blender m) → animation_clip 제어 델타(Unreal cm·deg)."""
        positions, parents = self.bone_positions(), self.parents()
        world = {"Root": np.eye(4)}
        for name, matrix in zip(BONE_NAMES, matrices):
            world[name] = matrix @ translation(positions[name])
        result = {}
        for name in BONE_NAMES:
            parent = parents[name]
            local = np.linalg.inv(world[parent]) @ world[name]
            rest = positions[name] - (positions[parent] if parent != "Root" else 0)
            shift = UE_FLIP @ (local[:3, 3] - rest) * 100
            turn = UE_FLIP @ local[:3, :3] @ UE_FLIP
            result[name] = {"rotation_delta_deg": [round(v, 6) for v in pose_math.to_euler(_quaternion(turn))],
                            "translation_delta_cm": [round(float(v), 5) for v in shift]}
        return result


def _quaternion(matrix):
    """회전 행렬 → [x, y, z, w]."""
    m = matrix
    trace = m[0, 0] + m[1, 1] + m[2, 2]
    if trace > 0:
        s = np.sqrt(trace + 1) * 2
        return [(m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s, (m[1, 0] - m[0, 1]) / s, s / 4]
    i = int(np.argmax(np.diag(m)))
    j, k = (i + 1) % 3, (i + 2) % 3
    s = np.sqrt(1 + m[i, i] - m[j, j] - m[k, k]) * 2
    q = [0.] * 4
    q[i], q[j], q[k], q[3] = s / 4, (m[i, j] + m[j, i]) / s, (m[i, k] + m[k, i]) / s, (m[k, j] - m[j, k]) / s
    return q


# ---------------------------------------------------------------------------
# 클립 자세(t: 클립 시작부터 초, p: 0~1 진행률)


WALK_TYPES = ROOT / "automate/small_enemy_walk_types.json"


class WalkGait:
    """보행 파라미터 한 벌. 지지발은 stride_m/주기 속도로 뒤로 밀려 접지를 유지한다."""

    def __init__(self, row):
        self.clip, self.frames, self.roles = row["clip"], int(row["frames"]), tuple(row.get("roles", ()))
        self.phases = {leg: float(row["phases"][leg]) for leg in LEGS}
        self.swing, self.stride_m, self.lift_m = float(row["swing"]), float(row["stride_m"]), float(row["lift_m"])
        self.power = float(row.get("swing_power", 1.))
        self.body = np.array(row.get("body", (0, 0, 0)), dtype=float)
        self.lean = radians(row.get("lean_deg", 0.))
        self.bob_m, self.sway_m = float(row["bob_m"]), float(row["sway_m"])
        self.pitch, self.roll = radians(row["pitch_deg"]), radians(row["roll_deg"])
        self.upper_yaw, self.stabilize = radians(row["upper_yaw_deg"]), float(row["upper_stabilize"])
        if self.frames % 2 or not 0 < self.swing < 1:
            raise ValueError(f"{self.clip}: 짝수 키 수와 0~1 유각 비율이 필요하다.")

    def __call__(self, rig, t, seconds):
        cycle = (t / seconds) % 1
        half_stance = self.stride_m * (1 - self.swing) / 2
        feet, front, rear = {}, 0., 0.
        for leg in LEGS:
            rest = rig.rest_feet[leg]
            phase = (cycle - self.phases[leg]) % 1
            if phase < self.swing:
                u = phase / self.swing
                shaped = u ** self.power  # 1보다 크면 늦게 출발해 빨리 내리찍는다
                x = half_stance * (2 * smooth(shaped) - 1)
                # 높이는 보통 속도로 들고 정점(power>1이면 늦게) 뒤 남은 구간에 내린다. 들기 전 끌림을 막는다.
                peak = .5 ** (1 / self.power)
                lift_u = .5 * u / peak if u < peak else .5 + .5 * (u - peak) / (1 - peak)
                z = self.lift_m * sin(pi * lift_u)
                bump = sin(pi * u)
            else:
                u = (phase - self.swing) / (1 - self.swing)
                x, z, bump = half_stance * (1 - 2 * u), 0., 0.
            feet[leg] = rest + (x + self.body[0], self.body[1], z)
            if leg[0] == "F":
                front += bump
            else:
                rear += bump
        sway = -sin(2 * pi * cycle)
        pitch = self.lean + self.pitch * (front - rear)
        roll = -self.roll * sway
        body = self.body + (0, self.sway_m * sway, -self.bob_m * (front + rear))
        return {"body": body, "body_rotation": euler(pitch=pitch, roll=roll), "feet": feet,
                "upper_rotation": euler(yaw=self.upper_yaw * sin(2 * pi * cycle - .6), pitch=-self.stabilize * pitch,
                                        roll=-self.stabilize * roll)}


def load_walk_types(path=WALK_TYPES):
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    gaits = [WalkGait(row) for row in document["types"]]
    roles = [role for gait in gaits for role in gait.roles]
    if len(roles) != len(set(roles)) or len({g.clip for g in gaits}) != len(gaits) or "walk" not in {g.clip for g in gaits}:
        raise ValueError("걷기 유형의 클립·역할이 겹치거나 기본 클립 walk가 없다.")
    return document, gaits


WALK_DOCUMENT, WALK_GAITS = load_walk_types()
WALK_BY_CLIP = {gait.clip: gait for gait in WALK_GAITS}


def _melee_pose(body, pitch, upper, upper_pitch):
    return {"body": body, "body_rotation": euler(pitch=radians(pitch)),
            "upper": upper, "upper_rotation": euler(pitch=radians(upper_pitch))}


# 근접 단계 자세: (몸체 이동 m, 몸체 pitch°, 상체 이동 m, 상체 pitch°)
NEUTRAL = ((0, 0, 0), 0., (0, 0, 0), 0.)
TELEGRAPH = ((-.16, 0, -.2), 4., (-.14, 0, -.03), -10.)   # 준비 정지(60%) 자세: 낮추고 뒤로 장전
COCKED = ((-.24, 0, -.27), 5.5, (-.22, 0, -.04), -15.)     # 타격 직전 최대 장전
IMPACT = ((.72, 0, -.04), 12., (.36, 0, .03), 22.)          # 전방 찌르기 정점
SETTLED = ((.62, 0, -.035), 10., (.3, 0, .025), 17.)     # 공격 끝(회수 시작)


def _blend(a, b, t):
    return tuple(np.asarray(lerp(np.asarray(x, dtype=float), np.asarray(y, dtype=float), t)) for x, y in zip(a, b))


def windup_pose(rig, t, seconds):
    p = t / seconds
    if p <= .55:
        state = _blend(NEUTRAL, TELEGRAPH, smooth(p / .55))
    elif p <= .65:
        state = TELEGRAPH
    else:
        state = _blend(TELEGRAPH, COCKED, smooth((p - .65) / .35))
    return _melee_pose(*state)


def attack_pose(rig, t, seconds):
    p = t / seconds
    if p <= .45:
        k = (p / .45) ** 2  # 가속해 정점에 최대 속도로 닿는다
        state = _blend(COCKED, IMPACT, k)
    else:
        state = _blend(IMPACT, SETTLED, smooth((p - .45) / .55))
    return _melee_pose(*state)


def recovery_pose(rig, t, seconds):
    p = t / seconds
    e = smooth(p)
    body, pitch, upper, upper_pitch = _blend(SETTLED, NEUTRAL, e)
    settle = sin(pi * p)  # 끝에서 0
    body = body + (-.04 * settle * e, 0, -.02 * settle)
    return _melee_pose(body, pitch - 1.5 * settle * e, upper, upper_pitch - 2. * settle * e)


def fire_pose(rig, t, seconds):
    p = t / seconds
    kick = p / .08 if p < .08 else exp(-(p - .08) * 7) * (1 - p ** 6)
    return {"body": (-.05 * kick, 0, -.015 * kick), "body_rotation": euler(pitch=radians(-1.8) * kick),
            "upper": (-.15 * kick, 0, -.01 * kick), "upper_rotation": euler(pitch=radians(-5.5) * kick)}


def hit_pose(rig, t, seconds):
    p = t / seconds
    if p < .2:
        k = smooth(p / .2) * 1.0
    else:
        u = (p - .2) / .8
        k = (1 - smooth(u)) - .18 * sin(pi * u) * u
    return {"body": (-.11 * k, 0, -.05 * k), "body_rotation": euler(pitch=radians(-6) * k, roll=radians(3) * k),
            "upper": (-.07 * k, 0, 0), "upper_rotation": euler(pitch=radians(-8) * k, roll=radians(-2) * k)}


def _splay(rig, leg, amount):
    rest = rig.rest_feet[leg]
    radial = np.array((rest[0], rest[1], 0.)) / np.hypot(rest[0], rest[1])
    return rest + radial * amount


def break_pose(rig, t, seconds):
    """충격 → 다리가 꺾이며 주저앉음 → 바닥에서 튕기고 버팀. 끝 자세가 Break 동안 유지된다."""
    jolt = sin(pi * min(1., t / .25)) if t < .25 else 0.
    sink = smooth((t - .15) / .6)
    bounce = .035 * sin(pi * min(1., max(0., (t - .75) / .35)))
    droop = smooth((t - .7) / .6)
    z = .05 * jolt - .37 * sink + bounce
    shake = .02 * sin(2 * pi * t * 9) * (1 - smooth((t - .2) / .7)) * min(1., t / .1)
    feet = {leg: _splay(rig, leg, .22 * sink + (.04 if leg[1] == "R" else 0.) * sink) for leg in LEGS}
    return {"body": (-.04 * jolt, shake, z),
            "body_rotation": euler(pitch=radians(-5 * jolt + 3.5 * sink), roll=radians(4 * jolt - 2.5 * sink)),
            "feet": feet, "upper": (.03 * droop, 0, -.02 * droop),
            "upper_rotation": euler(pitch=radians(-7 * jolt + 9 * droop), roll=radians(-2 * droop))}


GROUND_CLEARANCE_M = .01
FOOT_GROUND_Z = .0402  # 쉬는 자세 발끝 높이. 발 목표는 이보다 내려가지 않는다.
DEATH_TYPES = ROOT / "automate/small_enemy_death_types.json"
EASES = {"smooth": smooth, "linear": lambda u: u, "in": lambda u: u * u, "out": lambda u: 1 - (1 - u) ** 2}


class DeathRecipe:
    """사망 유형 JSON의 키를 자세로 푼다. 생략한 필드는 앞 키 값을 유지한다."""

    def __init__(self, row):
        self.clip, self.frames, self.keys = row["clip"], int(row["frames"]), row["keys"]
        self.kill_styles = tuple(row.get("kill_styles", ()))
        times = [key["t"] for key in self.keys]
        if times[0] != 0 or times != sorted(set(times)) or times[-1] > self.frames / KEY_FPS + 1e-9:
            raise ValueError(f"{self.clip}: 키 시각은 0에서 시작해 증가하고 클립 길이 안이어야 한다.")
        self._resolved = {}

    def _states(self, rig):
        cached = self._resolved.get(id(rig))
        if cached is not None:
            return cached
        held = {"body": [0., 0., 0.], "ground_offset": 0., "rotation": [0., 0., 0.], "upper": [0., 0., 0.],
                "upper_rotation": [0., 0., 0.], "feet": {"mode": "ground", "splay": 0.}}
        states = []
        for key in self.keys:
            for field in held:
                if field in key:
                    held[field] = key[field]
            body = list(held["body"])
            ground = body[2] == "ground"
            state = {"body": np.array([float(v) if v != "ground" else 0. for v in body]),
                     "rotation": np.radians(held["rotation"]), "upper": np.array(held["upper"], dtype=float),
                     "upper_rotation": np.radians(held["upper_rotation"]), "feet_mode": dict(held["feet"])}
            if ground:
                state["body"][2] = self._ground_z(rig, state) + float(held["ground_offset"])
            state["feet"] = self._feet(rig, state)
            states.append(state)
        self._resolved[id(rig)] = states
        return states

    @staticmethod
    def _body(state):
        yaw, pitch, roll = state["rotation"]
        return euler(yaw=yaw, pitch=pitch, roll=roll)

    def _feet(self, rig, state):
        mode = state["feet_mode"]
        if mode.get("mode", "ground") == "hang":
            body = translation(state["body"]) @ about(rig.body_pivot, self._body(state))
            droop = float(mode.get("droop", 0.))
            return {leg: (body @ np.append(rig.rest_feet[leg] - (0, 0, droop), 1))[:3] for leg in LEGS}
        splay = mode.get("splay", 0.)
        shift = (state["body"][0], state["body"][1], 0.)  # 지면 발은 몸체의 수평 이동을 따라간다
        return {leg: _splay(rig, leg, float(splay[leg] if isinstance(splay, dict) else splay)) + shift
                for leg in LEGS}

    def _ground_z(self, rig, state):
        """몸체·회전대·상체 최저점이 GROUND_CLEARANCE_M가 되는 몸체 z(이분 탐색)."""
        low, high = -1.5, 1.5
        recorded = len(rig.reach_violations)
        for _ in range(40):
            middle = (low + high) / 2
            trial = dict(state, body=np.array((state["body"][0], state["body"][1], middle)))
            trial["feet"] = self._feet(rig, trial)
            if rig._lowest(rig.solve(self._pose(trial))) > GROUND_CLEARANCE_M:
                high = middle
            else:
                low = middle
        del rig.reach_violations[recorded:]  # 탐색 중 시험 자세는 집계하지 않는다
        return high

    def _pose(self, state):
        yaw, pitch, roll = state["upper_rotation"]
        feet = {leg: np.array((x, y, max(z, FOOT_GROUND_Z))) for leg, (x, y, z) in state["feet"].items()}
        return {"body": state["body"], "body_rotation": self._body(state), "feet": feet,
                "upper": state["upper"], "upper_rotation": euler(yaw=yaw, pitch=pitch, roll=roll)}

    def __call__(self, rig, t, seconds):
        states = self._states(rig)
        times = [key["t"] for key in self.keys]
        if t >= times[-1]:
            return self._pose(states[-1])
        index = max(i for i, value in enumerate(times) if value <= t)
        u = EASES[self.keys[index + 1].get("ease", "smooth")]((t - times[index]) / (times[index + 1] - times[index]))
        a, b = states[index], states[index + 1]
        state = {name: lerp(a[name], b[name], u) for name in ("body", "rotation", "upper", "upper_rotation")}
        state["feet"] = {leg: lerp(a["feet"][leg], b["feet"][leg], u) for leg in LEGS}
        return self._pose(state)


def load_death_types(path=DEATH_TYPES):
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    recipes = [DeathRecipe(row) for row in document["types"]]
    styles = [style for recipe in recipes for style in recipe.kill_styles]
    if len(styles) != len(set(styles)) or len({r.clip for r in recipes}) != len(recipes):
        raise ValueError("사망 유형의 클립 이름·처치 연출 키가 겹친다.")
    if document["default_clip"] not in {r.clip for r in recipes} or "death" not in {r.clip for r in recipes}:
        raise ValueError("기본 사망 클립 death가 필요하다.")
    return document, recipes


DEATH_DOCUMENT, DEATH_RECIPES = load_death_types()
_DEFINED_FRAMES = {**{recipe.clip: recipe.frames for recipe in DEATH_RECIPES},
                   **{gait.clip: gait.frames for gait in WALK_GAITS}}
# 기존 8클립(이름·순서 고정) 뒤에 사망 유형, 그 뒤에 역할별 걷기를 붙인다.
CLIPS = (tuple((name, _DEFINED_FRAMES.get(name, frames), loop) for name, frames, loop in BASE_CLIPS)
         + tuple((recipe.clip, recipe.frames, False) for recipe in DEATH_RECIPES if recipe.clip != "death")
         + tuple((gait.clip, gait.frames, True) for gait in WALK_GAITS if gait.clip != "walk"))


POSES = {**WALK_BY_CLIP, "windup": windup_pose, "attack": attack_pose, "recovery": recovery_pose,
         "fire": fire_pose, "hit": hit_pose, "break": break_pose,
         **{recipe.clip: recipe for recipe in DEATH_RECIPES}}


def clip_seconds(frames):
    return frames / KEY_FPS


def key_matrices(rig, name, frames, loop):
    """12fps 키의 본 행렬 (frames+1, 14, 4, 4). 반복 동작은 끝 키를 첫 키와 같게 둔다."""
    seconds = clip_seconds(frames)
    result = np.array([rig.solve(POSES[name](rig, index / KEY_FPS, seconds)) for index in range(frames + 1)])
    if loop:
        result[-1] = result[0]
    return result


def table_matrices(rig, name, frames, loop, fps=TABLE_FPS):
    """미리보기용: 연속 자세를 fps로 바로 샘플한다. 반복은 끝 프레임을 뺀다."""
    seconds = clip_seconds(frames)
    count = round(seconds * fps) + (0 if loop else 1)
    return np.array([rig.solve(POSES[name](rig, index / fps, seconds)) for index in range(count)])


def pack_table(clips):
    """[(이름, 행렬 (N,14,4,4), 반복)] → npz 항목. 열 우선 float32, info (start, frames, loop, fps)."""
    table, info = [], []
    for name, matrices, loop in clips:
        info.append((len(table), len(matrices), 1. if loop else 0., TABLE_FPS))
        table.extend(matrices)
    return {"table": np.ascontiguousarray(np.asarray(table).transpose(0, 1, 3, 2), dtype=np.float32),
            "info": np.asarray(info, dtype=np.float32), "clips": np.asarray([name for name, _, _ in clips])}


# ---------------------------------------------------------------------------
# 요청


def rig_requests(rig):
    work = ROOT / WORK
    roles = ("assault", "ranged", "guardian", "buffer")
    geometry = {role: json.loads((work / f"geometry_{role}/geometry.json").read_text(encoding="utf-8"))
                for role in roles}
    from ferrial_drive.rendering.small_enemy_mesh import _bone_of

    def surface(color, roughness, metallic, energy=0.):
        return {"maps": {}, "base_color": [*color, 1], "roughness": roughness, "metallic": metallic, "coat": 0,
                "specular": .42, "coat_roughness": .45, "energy_color": [*(color if energy else (0, 0, 0)), 1],
                "energy_strength": energy}

    materials = {"Lower": surface((.1, .105, .11), .6, .3), "Upper": surface((.42, .43, .44), .55, .25),
                 "Glow": surface((.95, .06, .04), .5, 0., 4.)}
    imports = []
    for role in roles:
        fbx = work / f"geometry_{role}/geometry.fbx"
        imports.append({"workspace_operation": "import_static_geometry",
                        "asset_root": f"/Game/MechLab/FreshRigPartsSmallR28{role.title()}",
                        "fbx": str(fbx), "fbx_sha256": geometry[role]["fbx_sha256"],
                        "surface_materials": materials if role == "assault" else
                        {name: row for name, row in materials.items()
                         if name in {m for part in geometry[role]["parts"] for m in part["materials"]}},
                        "report": f"{WORK}/import_{role}_job.json"})
    imports.append({"workspace_operation": "import_geometry", "asset_root": "/Game/MechLab/FreshRigSeedSmallR28",
                    "skeletal": True,
                    "fbx": str(ROOT / "automate/workspace/fresh_rig_sample/geometry/geometry.fbx"),
                    "fbx_sha256": "090e8f07a676eb59b6fbc35b0ec2b84da9ca294011a250756279c07b131afb77",
                    "report": f"{WORK}/seed_job.json"})
    positions, parents = rig.bone_positions(), rig.parents()
    order = ["body", "upper", *(f"{s}_{leg.lower()}" for leg in LEGS for s in SEGMENTS)]
    bones = [{"name": name, "parent": parents[name],
              "position_cm": [round(float(v), 4) for v in UE_FLIP @ positions[name] * 100]} for name in order]

    def parts(role, lower):
        root = f"/Game/MechLab/FreshRigPartsSmallR28{role.title()}/Geometry"
        rows = []
        for part in geometry[role]["parts"]:
            bone = BONE_NAMES[_bone_of(part["name"])]
            if (bone != "upper") != lower:
                continue
            rows.append({"id": part["id"], "name": part["name"], "bone": bone,
                         "asset": f"{root}/geometry_{part['id']}.geometry_{part['id']}"})
        return rows

    lower_parts = parts("assault", True)
    build = {"workspace_operation": "build_rigid_rig", "asset_root": "/Game/MechLab/FreshRigEnemySmallR28",
             "seed_mesh": "/Game/MechLab/FreshRigSeedSmallR28/FDPart_0001", "bones": bones,
             "parts": lower_parts + parts("assault", False), "report": f"{WORK}/rig_job.json"}
    rebinds = [{"workspace_operation": "rebind_geometry", "asset_root": f"/Game/MechLab/FreshRigEnemySmallR28{role.title()}",
                "mesh": SKELETAL_MESH, "parts": lower_parts + parts(role, False),
                "report": f"{WORK}/rebind_{role}_job.json"} for role in roles[1:]]
    return {"import": {"operation": "rig_workspace", "report": f"{WORK}/import_result.json", "jobs": imports},
            "rig": {"operation": "rig_workspace", "report": f"{WORK}/rig_result.json", "jobs": [build, *rebinds]}}


V2_SEGMENT_BONES = {"Hip": "hip", "Thigh": "femur", "Shin": "tibia"}


def v2_part_bone(name):
    """small_v2 Unreal 입력 부품 이름 → 본. 하체는 Body·<다리>_Hip/Thigh/Shin, 나머지는 r28 상체 부품."""
    if name == "Body":
        return "body"
    leg, _, segment = name.partition("_")
    if leg in LEGS and segment in V2_SEGMENT_BONES:
        return f"{V2_SEGMENT_BONES[segment]}_{leg.lower()}"
    return "upper"


def rig_requests_v2(rig):
    """텍스처 부품 하체 + 돌격 상체 한 벌의 강체 리그. 역할별 상체는 포즈 표에 영향이 없어 다시 묶지 않는다."""
    work = ROOT / WORK
    geometry = json.loads((work / "geometry/geometry.json").read_text(encoding="utf-8"))

    def surface(color, roughness, metallic, energy=0.):
        return {"maps": {}, "base_color": [*color, 1], "roughness": roughness, "metallic": metallic, "coat": 0,
                "specular": .42, "coat_roughness": .45, "energy_color": [*(color if energy else (0, 0, 0)), 1],
                "energy_strength": energy}

    materials = {"Lower": surface((.1, .105, .11), .6, .3), "Upper": surface((.42, .43, .44), .55, .25),
                 "Glow": surface((.95, .06, .04), .5, 0., 4.)}
    used = {m for part in geometry["parts"] for m in part["materials"]}
    imports = [{"workspace_operation": "import_static_geometry", "asset_root": "/Game/MechLab/FreshRigPartsSmallV2",
                "fbx": geometry["fbx"], "fbx_sha256": geometry["fbx_sha256"],
                "surface_materials": {name: row for name, row in materials.items() if name in used},
                "report": f"{WORK}/import_parts_job.json"},
               {"workspace_operation": "import_geometry", "asset_root": "/Game/MechLab/FreshRigSeedSmallV2",
                "skeletal": True,
                "fbx": str(ROOT / "automate/workspace/fresh_rig_sample/geometry/geometry.fbx"),
                "fbx_sha256": "090e8f07a676eb59b6fbc35b0ec2b84da9ca294011a250756279c07b131afb77",
                "report": f"{WORK}/seed_job.json"}]
    positions, parents = rig.bone_positions(), rig.parents()
    order = ["body", "upper", *(f"{s}_{leg.lower()}" for leg in LEGS for s in SEGMENTS)]
    bones = [{"name": name, "parent": parents[name],
              "position_cm": [round(float(v), 4) for v in UE_FLIP @ positions[name] * 100]} for name in order]
    root = "/Game/MechLab/FreshRigPartsSmallV2/Geometry"
    parts = [{"id": part["id"], "name": part["name"], "bone": v2_part_bone(part["name"]),
              "asset": f"{root}/geometry_{part['id']}.geometry_{part['id']}"} for part in geometry["parts"]]
    build = {"workspace_operation": "build_rigid_rig", "asset_root": "/Game/MechLab/FreshRigEnemySmallV2",
             "seed_mesh": "/Game/MechLab/FreshRigSeedSmallV2/FDPart_0001", "bones": bones, "parts": parts,
             "report": f"{WORK}/rig_job.json"}
    return {"import": {"operation": "rig_workspace", "report": f"{WORK}/import_result.json", "jobs": imports},
            "rig": {"operation": "rig_workspace", "report": f"{WORK}/rig_result.json", "jobs": [build]}}


def clip_request(rig, name, frames, loop, revision):
    matrices = key_matrices(rig, name, frames, loop)
    poses = [{"frame": index, "controls": rig.controls(matrix)} for index, matrix in enumerate(matrices)]
    if loop:
        poses[-1]["controls"] = poses[0]["controls"]
    request = {"operation": "animation_clip", "source_mesh": SKELETAL_MESH,
               "animation_asset": f"{ANIMATION_ROOT}/{revision}/A_{name.title()}", "fps": KEY_FPS,
               "frame_count": frames, "loop": loop, "bake_substeps": 1, "poses": poses,
               "report": f"{WORK}/{revision}/clip_{name}.json"}
    if frames > 12:
        request["pose_table"] = True
    return request


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=tuple(TARGETS), default="r28",
                        help="동작 대상: r28 블록아웃 하체 또는 small_v2 텍스처 부품 하체.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("rig")
    clips = sub.add_parser("clips")
    clips.add_argument("--revision", required=True, help="동작 리비전 이름(예: r01). 에셋·보고 경로가 새로 생긴다.")
    clips.add_argument("--only", nargs="*")
    preview = sub.add_parser("preview")
    preview.add_argument("--output", required=True)
    sub.add_parser("check")
    args = parser.parse_args(argv)
    rig = Rig(configure(args.target))
    work = ROOT / WORK
    if args.command == "rig":
        requests = rig_requests_v2(rig) if args.target == "small_v2" else rig_requests(rig)
        for key, request in requests.items():
            target = work / f"{key}.json"
            if target.exists():
                raise FileExistsError(target)
            target.write_text(json.dumps(request, indent=1, ensure_ascii=False), encoding="utf-8")
            print(target)
    elif args.command == "clips":
        chosen = [row for row in CLIPS if not args.only or row[0] in args.only]
        requests = [clip_request(rig, *row, args.revision) for row in chosen]
        target = work / f"clips_{args.revision}.json"
        if target.exists():
            raise FileExistsError(target)
        target.write_text(json.dumps({"operation": "animation_clip", "report": f"{WORK}/{args.revision}/clips_result.json",
                                      "clips": requests}, indent=1), encoding="utf-8")
        if rig.reach_violations:
            print("도달 범위 밖:", rig.reach_violations[:8])
        print(target)
    elif args.command == "preview":
        packed = pack_table([(name, table_matrices(rig, name, frames, loop), loop) for name, frames, loop in CLIPS])
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        np.savez(output, **packed)
        print(output, packed["table"].shape, rig.reach_violations[:8])
    elif args.command == "check":
        report = check(rig)
        print(json.dumps(report, indent=1, ensure_ascii=False))


def check(rig, table=None):
    """키 자세의 지면 관통·도달 범위와 걷기 접지 미끄러짐."""
    geometry = rig.geometry
    vertices = np.hstack((geometry.positions, np.ones((len(geometry.positions), 1))))
    bones = geometry.attributes[:, 0].astype(int)
    report = {}
    for name, frames, loop in CLIPS:
        matrices = table_matrices(rig, name, frames, loop)
        lowest = []
        for frame in matrices:
            z = np.einsum("nj,nj->n", frame[bones][:, 2, :], vertices)
            lowest.append(float(z.min()))
        report[name] = {"min_z_m": round(min(lowest), 4), "frame_of_min": int(np.argmin(lowest))}
    # 걷기: 지지 중 발끝의 월드(몸체 전진 반영) 이동.
    for gait in WALK_GAITS:
        seconds = clip_seconds(gait.frames)
        speed = gait.stride_m / seconds
        matrices = table_matrices(rig, gait.clip, gait.frames, True)
        slips = {}
        for index, leg in enumerate(LEGS):
            foot = np.append(rig.rest_feet[leg], 1)
            tibia = 3 + index * 3
            world = np.array([(matrix[tibia] @ foot)[:3] + (speed * i / TABLE_FPS, 0, 0)
                              for i, matrix in enumerate(matrices)])
            planted = world[:, 2] < rig.rest_feet[leg][2] + .002
            steps = np.linalg.norm(np.diff(world[:, :2], axis=0), axis=1)[planted[1:] & planted[:-1]]
            slips[leg] = round(float(steps.max()) if len(steps) else 0., 5)
        report[gait.clip]["planted_slip_m_per_frame"] = slips
        report[gait.clip]["stride_m"] = gait.stride_m
    report["reach_violations"] = len(rig.reach_violations)
    return report


if __name__ == "__main__":
    main()
