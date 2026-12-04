"""플레이어 골격 포즈를 GL 없이 평가해 렌더·판정·이펙트가 같은 자세를 공유하게 한다."""

from copy import copy
import json
from math import cos, exp, isfinite, radians, sin
from pathlib import Path

import numpy as np

from ferrial_drive.json_io import read_json
from ferrial_drive.rendering.runtime_mesh import GltfAsset, MeshSkeleton, SkinMotion, blend_skin_pose
from .geometry import Vec2
from .upper_lower import PoseAttachments

M_TO_CM = 100.0
ATTACK_PREFIXES = ("combo_", "sword_combo_", "tonfa_0", "break_assault", "counter_success", "ultimate_rail")
SPRING_STEP_SECONDS = 1 / 240


def is_attack_motion(name):
    return name.startswith(ATTACK_PREFIXES)


def _positive(row, key, *, allow_zero=True):
    value = row[key]
    if not isfinite(value) or value < 0 or (value == 0 and not allow_zero):
        raise ValueError(f"자세 보정 설정 {key}는 {'0 이상' if allow_zero else '양수'}의 유한값이어야 한다.")
    return float(value)


class PoseBlend:
    """표시 동작이 바뀔 때 직전 표시 자세에서 새 동작으로 섞는다. 로컬 자세만 다룬다."""

    def __init__(self, settings):
        self.seconds = {key: _positive(settings, f"{key}_seconds") for key in ("default", "attack_in", "attack_out")}
        self.reset()

    def reset(self):
        self.target = self.source = self.recorded = None
        self.elapsed_seconds = self.duration_seconds = 0.0

    def fork(self):
        """상태를 진행해도 원본이 바뀌지 않는 사본. 자세 배열은 고쳐 쓰지 않아 공유한다."""
        return copy(self)

    def duration_for(self, previous, name):
        if is_attack_motion(name):
            return self.seconds["attack_in"]
        return self.seconds["attack_out" if is_attack_motion(previous) else "default"]

    def observe(self, name, delta_seconds):
        if name != self.target:
            duration = self.duration_for(self.target, name) if self.target is not None else 0
            recorded = self.recorded if self.recorded is not None and self.recorded[0] == self.target else None
            self.source = recorded[1] if recorded and duration > 0 else None
            # 전환 프레임에도 새 동작이 조금 보이도록 첫 경과를 바로 더한다.
            self.elapsed_seconds, self.duration_seconds = delta_seconds, duration
            self.target = name
        elif self.source is not None:
            self.elapsed_seconds += delta_seconds
        if self.source is not None and self.elapsed_seconds >= self.duration_seconds:
            self.source = None

    @property
    def weight(self):
        t = min(1.0, self.elapsed_seconds / self.duration_seconds) if self.duration_seconds > 0 else 1.0
        return t * t * (3 - 2 * t)

    def apply(self, name, pose):
        if self.source is None or name != self.target:
            return pose
        return blend_skin_pose(self.source, pose, np.float32(self.weight))

    def record(self, name, pose):
        if name == self.target:
            self.recorded = name, {key: np.array(value, copy=True) for key, value in pose.items()}


class SpringChannel:
    """목표각을 따라가는 감쇠 스프링. 감쇠비가 1보다 작으면 넘쳤다 돌아온다."""

    def __init__(self, frequency_hz, damping_ratio):
        self.omega = 2 * np.pi * frequency_hz
        self.damping = damping_ratio
        self.value = self.velocity = 0.0

    def reset(self):
        self.value = self.velocity = 0.0

    def step(self, delta_seconds, target=0.0):
        steps = max(1, int(np.ceil(delta_seconds / SPRING_STEP_SECONDS)))
        h = delta_seconds / steps
        for _ in range(steps):
            acceleration = self.omega ** 2 * (target - self.value) - 2 * self.damping * self.omega * self.velocity
            self.velocity += acceleration * h
            self.value += self.velocity * h


def _model_rotation(pitch_degrees, roll_degrees):
    """모델 공간(x 전방, y 위, z 오른쪽)의 회전. 양의 pitch는 앞으로, 양의 roll은 오른쪽으로 기운다."""
    p, r = radians(-pitch_degrees), radians(roll_degrees)
    pitch = np.array(((cos(p), -sin(p), 0), (sin(p), cos(p), 0), (0, 0, 1)), dtype=np.float32)
    roll = np.array(((1, 0, 0), (0, cos(r), -sin(r)), (0, sin(r), cos(r))), dtype=np.float32)
    return roll @ pitch


class Recoil:
    """발사 순간 총을 쥔 팔을 총신 뒤로 밀고 총구를 들었다가 지수 감쇠로 되돌린다."""

    MINIMUM_LEVEL = .02

    def __init__(self, row, skeleton):
        self.back_m = _positive(row, "back_m")
        self.climb_degrees = _positive(row, "climb_degrees")
        self.decay_seconds = _positive(row, "decay_seconds", allow_zero=False)
        names = (*row["bones"], row["pivot"])
        missing = [name for name in names if name not in skeleton.indices]
        if missing:
            raise ValueError("골격에 없는 반동 본이다. " + ", ".join(missing))
        self.pivot = skeleton.indices[row["pivot"]]
        self.joints = np.asarray(sorted(set().union(*(skeleton.descendants(name) for name in row["bones"]))),
                                 dtype=np.int64)
        self.level = 0.0

    def step(self, delta_seconds, fired):
        self.level = 1.0 if fired else self.level * exp(-delta_seconds / self.decay_seconds)
        if self.level < self.MINIMUM_LEVEL:
            self.level = 0.0

    def apply(self, model):
        """모델 공간(x 전방)의 팔·무기 행렬을 제자리에서 고친다."""
        rotation = _model_rotation(-self.climb_degrees * self.level, 0)
        pivot = model[self.pivot, :3, 3].copy()
        transform = np.eye(4, dtype=np.float32)
        transform[:3, :3] = rotation
        transform[:3, 3] = pivot - rotation @ pivot
        transform[0, 3] -= self.back_m * self.level
        model[self.joints] = transform @ model[self.joints]


class PoseDynamics:
    """이동 가속·부스트·사격에 반응하는 스프링 회전을 yaw 전 모델 공간에 더한다."""

    EPSILON_DEGREES = 0.05

    def __init__(self, settings, skeleton):
        lean = settings["lean"]
        self.lean_bone = lean["bone"]
        self.attachment_bone = settings.get("attachment_bone", "chest")
        self.pitch_per_acceleration = _positive(lean, "pitch_degrees_per_mps2")
        self.roll_per_acceleration = _positive(lean, "roll_degrees_per_mps2")
        self.max_pitch = _positive(lean, "max_pitch_degrees")
        self.max_roll = _positive(lean, "max_roll_degrees")
        self.smoothing_seconds = _positive(lean, "acceleration_smoothing_seconds")
        self.max_speed = _positive(lean, "max_speed_mps", allow_zero=False)
        spring = (_positive(lean, "frequency_hz", allow_zero=False), _positive(lean, "damping_ratio"))
        self.pitch, self.roll = SpringChannel(*spring), SpringChannel(*spring)
        kick_spring = settings["kick_spring"]
        kick_spring = (_positive(kick_spring, "frequency_hz", allow_zero=False),
                       _positive(kick_spring, "damping_ratio"))
        self.recoils = {event: Recoil(row, skeleton) for event, row in settings.get("recoils", {}).items()}
        self.kicks = {}
        self.kick_channels = {}
        for event, row in settings["kicks"].items():
            bone = row["bone"]
            if not isfinite(row["pitch_degrees_per_second"]):
                raise ValueError(f"자세 킥 속도는 유한값이어야 한다. {event}")
            self.kicks[event] = bone, float(row["pitch_degrees_per_second"])
            self.kick_channels.setdefault(bone, SpringChannel(*kick_spring))
        for bone in (self.lean_bone, self.attachment_bone, *self.kick_channels):
            if bone not in skeleton.indices:
                raise ValueError(f"골격에 없는 자세 보정 본이다. {bone}")
        self.skeleton = skeleton
        self._joint_sets = {}
        self.reset()

    def reset(self):
        self.velocity = None
        self.acceleration = np.zeros(2)
        for channel in (self.pitch, self.roll, *self.kick_channels.values()):
            channel.reset()
        for recoil in self.recoils.values():
            recoil.level = 0.0

    def fork(self):
        """상태를 진행해도 원본이 바뀌지 않는 사본. 골격과 설정은 공유한다."""
        clone = copy(self)
        clone.acceleration = self.acceleration.copy()
        clone.pitch, clone.roll = copy(self.pitch), copy(self.roll)
        clone.kick_channels = {bone: copy(channel) for bone, channel in self.kick_channels.items()}
        clone.recoils = {event: copy(recoil) for event, recoil in self.recoils.items()}
        return clone

    def observe(self, delta_seconds, velocity_mps, lower_yaw_degrees, events=()):
        if delta_seconds <= 0:
            return
        velocity = np.asarray(velocity_mps, dtype=np.float64)
        if not np.isfinite(velocity).all() or np.linalg.norm(velocity) > self.max_speed:
            # 순간 이동·재배치는 가속으로 읽지 않는다.
            velocity = self.velocity if self.velocity is not None else np.zeros(2)
        if self.velocity is not None:
            raw = (velocity - self.velocity) / delta_seconds
            blend = 1 - exp(-delta_seconds / self.smoothing_seconds) if self.smoothing_seconds > 0 else 1
            self.acceleration += (raw - self.acceleration) * blend
        self.velocity = velocity
        yaw = radians(lower_yaw_degrees)
        forward = self.acceleration @ (cos(yaw), sin(yaw))
        right = self.acceleration @ (-sin(yaw), cos(yaw))
        pitch = float(np.clip(forward * self.pitch_per_acceleration, -self.max_pitch, self.max_pitch))
        roll = float(np.clip(right * self.roll_per_acceleration, -self.max_roll, self.max_roll))
        self.pitch.step(delta_seconds, pitch)
        self.roll.step(delta_seconds, roll)
        for event in events:
            if event in self.kicks:
                bone, speed = self.kicks[event]
                self.kick_channels[bone].velocity += speed
        for channel in self.kick_channels.values():
            channel.step(delta_seconds)
        # 발사한 프레임에는 감쇠 없이 최대 반동을 보인다.
        for event, recoil in self.recoils.items():
            recoil.step(delta_seconds, event in events)

    def rotations(self):
        """본별 (pitch, roll) 도. 아주 작은 값은 생략한다."""
        result = {self.lean_bone: [self.pitch.value, self.roll.value]}
        for bone, channel in self.kick_channels.items():
            result.setdefault(bone, [0.0, 0.0])[0] += channel.value
        return {bone: angles for bone, angles in result.items()
                if abs(angles[0]) > self.EPSILON_DEGREES or abs(angles[1]) > self.EPSILON_DEGREES}

    def joints(self, bone, held):
        key = bone, held
        joints = self._joint_sets.get(key)
        if joints is None:
            members = self.skeleton.descendants(bone).union(*(self.skeleton.descendants(name) for name in held))
            joints = self._joint_sets[key] = np.asarray(sorted(members), dtype=np.int64)
        return joints

    def adjuster(self, upper_held=()):
        """회전이 있으면 모델 공간 행렬을 고치는 함수를, 없으면 None을 돌려준다."""
        rotations = self.rotations()
        recoils = [recoil for recoil in self.recoils.values() if recoil.level > 0]
        if not rotations and not recoils:
            return None
        held = tuple(upper_held)
        order = sorted(rotations, key=lambda bone: self.skeleton.indices[bone])

        def adjust(model):
            # 부모 본부터 돌려 자식 피벗이 부모 회전을 따라가게 한다.
            for bone in order:
                pitch, roll = rotations[bone]
                rotation = _model_rotation(pitch, roll)
                pivot = model[self.skeleton.indices[bone], :3, 3].copy()
                transform = np.eye(4, dtype=np.float32)
                transform[:3, :3] = rotation
                transform[:3, 3] = pivot - rotation @ pivot
                joints = self.joints(bone, held)
                model[joints] = transform @ model[joints]
            for recoil in recoils:
                recoil.apply(model)
        return adjust


class PlayerPoseSampler:
    """플레이어 메시 카탈로그의 골격·동작과 본 로컬 앵커를 소유한다. 창·GL을 만들지 않는다."""

    def __init__(self, catalog_path, anchors_path):
        self.source = source = Path(catalog_path).resolve()
        catalog = json.loads(source.read_text(encoding="utf-8"))
        if catalog["version"] != 1:
            raise ValueError("지원하지 않는 플레이어 메시 카탈로그다.")
        self.motion_paths = {name: self._package_path(path) for name, path in catalog["motions"].items()}
        # 동작에 묶인 전투 표현(판정 위상 구간·찌르기/마무리 타격). 있으면 전투 설정보다 우선한다.
        self.combat_overrides = dict(catalog.get("combat", {}))
        unknown = set(self.combat_overrides) - {"active_phase_windows", "thrust_motions", "finishing_motion"}
        if unknown:
            raise ValueError("메시 카탈로그의 전투 항목을 알 수 없다: " + ", ".join(sorted(unknown)))
        player, = catalog["meshes"]["player"][:1]
        self.skeleton = MeshSkeleton(GltfAsset(self._package_path(player)))
        data = read_json(anchors_path)
        if data.get("version") != 1 or data.get("space") != "gltf_bone_local_m":
            raise ValueError("본 앵커의 좌표계·버전이 다르다.")
        self.anchors = {}
        for label, row in data["anchors"].items():
            if row["bone"] not in self.skeleton.indices:
                raise ValueError(f"골격에 없는 앵커 본이다. {label}/{row['bone']}")
            local = np.asarray(row["local_m"], dtype=np.float32)
            if local.shape != (3,) or not np.isfinite(local).all():
                raise ValueError(f"앵커 오프셋은 유한한 3축 m 값이어야 한다. {label}")
            self.anchors[label] = (self.skeleton.indices[row["bone"]], local)
        self.motions = {}
        self.blend = self.dynamics = None
        # 골격 밖 부착물(등 무장)이 보정 회전을 따라가게 할 월드 4x4 행렬. 보정이 없으면 None이다.
        self.attachment_offset = None
        self.frame = 0
        self._last_key = self._last_matrices = self._last_pose = None

    def configure(self, settings):
        """크로스페이드·스프링 보정을 켠다. 설정이 없으면 구운 동작을 그대로 쓴다."""
        if settings.get("version") != 1:
            raise ValueError("지원하지 않는 자세 보정 설정이다.")
        self.blend = PoseBlend(settings["blend"]) if "blend" in settings else None
        self.dynamics = PoseDynamics(settings, self.skeleton) if "lean" in settings else None
        self.reset()

    def reset(self):
        for part in (self.blend, self.dynamics):
            if part is not None:
                part.reset()
        self.frame += 1

    def observe(self, name, delta_seconds, velocity_mps, lower_yaw_degrees, events=()):
        """프레임마다 한 번, 화면에 표시할 동작과 이동 상태를 받아 보정 상태를 진행한다."""
        if self.blend is not None:
            self.blend.observe(name, delta_seconds)
        if self.dynamics is not None:
            self.dynamics.observe(delta_seconds, velocity_mps, lower_yaw_degrees, events)
        self.frame += 1

    def preview(self, name, seconds, loop, upper_yaw, lower_yaw, *, delta_seconds, velocity_mps,
                observed_yaw_degrees, events=(), lower=None, upper_held=()):
        """이번 프레임에 observe한 뒤 그릴 자세를 상태를 바꾸지 않고 미리 계산한다. 탄이 시작할 총신을 읽는다."""
        saved = (self.blend, self.dynamics, self.frame, self.attachment_offset,
                 self._last_key, self._last_matrices, self._last_pose)
        try:
            self.blend, self.dynamics = (None if part is None else part.fork() for part in saved[:2])
            self._last_key = None
            self.observe(name, delta_seconds, velocity_mps, observed_yaw_degrees, events)
            return self.matrices(name, seconds, loop, upper_yaw, lower_yaw, lower=lower, upper_held=upper_held)
        finally:
            (self.blend, self.dynamics, self.frame, self.attachment_offset,
             self._last_key, self._last_matrices, self._last_pose) = saved

    def _package_path(self, relative):
        path = (self.source.parent / relative).resolve()
        if not path.is_relative_to(self.source.parent):
            raise ValueError("메시 카탈로그 밖의 경로다.")
        return path

    def add_anchor(self, label, row):
        """설정이 정한 본 로컬 앵커를 더한다. 카탈로그 자료에 없는 부착 총신 끝에 쓴다."""
        if row["bone"] not in self.skeleton.indices:
            raise ValueError(f"골격에 없는 앵커 본이다. {label}/{row['bone']}")
        local = np.asarray(row["local_m"], dtype=np.float32)
        if local.shape != (3,) or not np.isfinite(local).all():
            raise ValueError(f"앵커 오프셋은 유한한 3축 m 값이어야 한다. {label}")
        self.anchors[label] = (self.skeleton.indices[row["bone"]], local)

    def has_motion(self, name):
        return name in self.motion_paths

    def motion(self, name):
        motion = self.motions.get(name)
        if motion is None:
            motion = self.motions[name] = SkinMotion.load(GltfAsset(self.motion_paths[name]), self.skeleton)
        return motion

    def matrices(self, name, seconds, loop, upper_yaw, lower_yaw, *, lower=None, upper_held=(), display=False):
        """메시 렌더와 같은 규칙으로 본 월드 행렬을 만든다. 같은 프레임·입력의 연속 호출은 재계산하지 않는다.

        display는 화면에 그릴 자세임을 뜻하며 다음 전환의 블렌드 시작 자세로 기록한다."""
        held = tuple(upper_held)
        key = (self.frame, name, float(seconds), bool(loop), float(upper_yaw), float(lower_yaw), lower, held)
        if key != self._last_key:
            lower_motion = (self.motion(lower[0]), *lower[1:]) if lower else None
            pose = self.skeleton.sample_pose(self.motion(name), seconds, loop, lower=lower_motion, upper_held=held)
            if self.blend is not None:
                pose = self.blend.apply(name, pose)
            adjust = self.dynamics.adjuster(held) if self.dynamics is not None else None
            captured = []
            if adjust is not None:
                joint = self.skeleton.indices[self.dynamics.attachment_bone]

                def capture(model, adjust=adjust):
                    before = model[joint].copy()
                    adjust(model)
                    captured.extend((joint, before, model[joint].copy()))
            result = self.skeleton.compose(pose, upper_yaw, lower_yaw, upper_held=held,
                                           model_adjust=capture if adjust is not None else None)
            offset = None
            if captured:
                joint, before, after = captured
                final = result[joint]
                # 보정 전후 모델 행렬 차이를 yaw 적용 후 월드 공간으로 옮긴다.
                offset = final @ np.linalg.inv(before) @ after @ np.linalg.inv(final)
            self._last_key, self._last_matrices, self._last_pose = key, result, pose
            self.attachment_offset = offset
        if display and self.blend is not None:
            self.blend.record(name, self._last_pose)
        return self._last_matrices

    def anchor_cm(self, matrices, label):
        """앵커의 투영 공간 좌표(cm, z 위)를 돌려준다. PoseAttachments의 점과 같은 공간이다."""
        joint, local = self.anchors[label]
        transform = matrices[joint]
        point = transform[:3, :3] @ local + transform[:3, 3]
        return float(point[0]) * M_TO_CM, float(point[2]) * M_TO_CM, float(point[1]) * M_TO_CM


class LivePoseAttachments(PoseAttachments):
    """구운 부착점 대신 실제 FK 포즈의 앵커를 읽는다. 샘플러에 없는 동작·앵커는 구운 값을 쓴다."""

    def __init__(self, catalog, sampler, held_bones, *, smooth=False, display_pixels_per_cm=None):
        super().__init__(catalog, smooth=smooth)
        # 메시를 실제로 그리는 배율. 판정이 쓰는 자세 카탈로그의 배율과 다를 수 있다.
        self.display_pixels_per_cm = display_pixels_per_cm or self.pixels_per_cm
        self.sampler = sampler
        self.held_bones = held_bones

    def project_matrices(self, matrices, label):
        """이미 계산한 자세의 앵커를 화면의 메시에 겹치는 root 기준 픽셀(배율 적용 전)로 옮긴다."""
        point = self.sampler.anchor_cm(matrices, label)
        return Vec2(sum(a*b for a, b in zip(point, self.right)) * self.display_pixels_per_cm,
                    -sum(a*b for a, b in zip(point, self.up)) * self.display_pixels_per_cm)

    def live(self, motion, label):
        return label in self.sampler.anchors and self.sampler.has_motion(motion) and motion in self.tracks

    def point(self, motion, seconds, label, *, fraction=1):
        if not self.live(motion, label):
            return super().point(motion, seconds, label, fraction=fraction)
        spec = self.tracks[motion]
        # 구운 트랙이 아니라 실제 메시 동작의 길이로 자른다. 다시 만든 동작의 길이가 달라도 끝까지 읽는다.
        duration = self.sampler.motion(motion).duration_seconds
        seconds = seconds % duration if spec["loop"] else min(duration, max(0, seconds))
        upper, lower = self.angles_at(fraction)
        matrices = self.sampler.matrices(motion, seconds, spec["loop"], upper, lower,
                                         upper_held=self.held_bones(motion))
        return self.sampler.anchor_cm(matrices, label)
