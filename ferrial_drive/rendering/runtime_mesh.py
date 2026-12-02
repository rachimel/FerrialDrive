"""Unreal에서 출력한 glTF 스킨과 모션을 게임 시간으로 평가한다."""

from dataclasses import dataclass
import json
from math import cos, radians, sin
from pathlib import Path

import numpy as np

try:
    from numba import config, njit
except ModuleNotFoundError as error:
    if error.name != "numba":
        raise
    njit = None


COMPONENTS = {5121: "u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
WIDTHS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
TRANSFORMS = ("translation", "rotation", "scale")


def _world_pose_rows(translation, rotation, scale, parents):
    batches, joints = rotation.shape[:2]
    result = np.empty((batches, joints, 4, 4), dtype=np.float32)
    for batch in range(batches):
        for joint in range(joints):
            x, y, z, w = rotation[batch, joint]
            sx, sy, sz = scale[batch, joint]
            local = np.empty((4, 4), dtype=np.float32)
            local[0, 0] = (1 - 2 * (y * y + z * z)) * sx
            local[0, 1] = 2 * (x * y - z * w) * sy
            local[0, 2] = 2 * (x * z + y * w) * sz
            local[1, 0] = 2 * (x * y + z * w) * sx
            local[1, 1] = (1 - 2 * (x * x + z * z)) * sy
            local[1, 2] = 2 * (y * z - x * w) * sz
            local[2, 0] = 2 * (x * z - y * w) * sx
            local[2, 1] = 2 * (y * z + x * w) * sy
            local[2, 2] = (1 - 2 * (x * x + y * y)) * sz
            for row in range(3):
                local[row, 3] = translation[batch, joint, row]
            for column in range(3):
                local[3, column] = 0
            local[3, 3] = 1
            parent = parents[joint]
            if parent < 0:
                result[batch, joint] = local
            else:
                for row in range(4):
                    for column in range(4):
                        value = np.float32(0)
                        for axis in range(4):
                            value += result[batch, parent, row, axis] * local[axis, column]
                        result[batch, joint, row, column] = value
    return result


_compiled_world_pose = (njit(cache=True)(_world_pose_rows)
                        if njit is not None and not config.DISABLE_JIT else None)


class GltfAsset:
    def __init__(self, source):
        self.source = Path(source).resolve()
        self.data = json.loads(self.source.read_text(encoding="utf-8"))
        if self.data["asset"]["version"] != "2.0" or self.data.get("extensionsRequired"):
            raise ValueError(f"지원하는 Unreal glTF 2.0 출력이 필요하다. {self.source.name}")
        self.buffers = [self.local_path(buffer["uri"]).read_bytes() for buffer in self.data["buffers"]]

    def local_path(self, relative):
        from urllib.parse import unquote

        path = (self.source.parent / unquote(relative)).resolve()
        if not path.is_relative_to(self.source.parent):
            raise ValueError(f"glTF 리소스가 패키지 밖을 가리킨다. {relative}")
        return path

    def array(self, index, *, normalize=True):
        accessor = self.data["accessors"][index]
        if "sparse" in accessor:
            raise ValueError("희소 glTF accessor는 지원하지 않는다.")
        view = self.data["bufferViews"][accessor["bufferView"]]
        dtype = np.dtype(COMPONENTS[accessor["componentType"]])
        width = WIDTHS[accessor["type"]]
        offset = accessor.get("byteOffset", 0)
        stride = view.get("byteStride", width * dtype.itemsize)
        count = accessor["count"]
        if count < 1 or offset + (count - 1) * stride + width * dtype.itemsize > view["byteLength"]:
            raise ValueError("glTF accessor의 범위가 잘못됐다.")
        buf = self.buffers[view["buffer"]]
        values = np.ndarray((count, width), dtype=dtype, buffer=buf,
                            offset=view.get("byteOffset", 0) + offset, strides=(stride, dtype.itemsize))
        if normalize and accessor.get("normalized"):
            return values.astype(np.float32) / np.iinfo(dtype).max
        return values


@dataclass(frozen=True, slots=True)
class SkinMotion:
    times: np.ndarray
    poses: dict

    @classmethod
    def load(cls, asset, skeleton):
        animation, = asset.data["animations"]
        samplers = animation["samplers"]
        timeline, = {row["input"] for row in samplers}
        times = asset.array(timeline).ravel().copy()
        if not np.isfinite(times).all() or np.any(np.diff(times) <= 0):
            raise ValueError("Unreal 동작의 키 시간 순서가 잘못됐다.")
        poses = {name: np.repeat(values[None, ...], len(times), axis=0)
                 for name, values in skeleton.bind_pose.items()}
        for channel in animation["channels"]:
            target = channel["target"]
            bone = asset.data["nodes"][target["node"]]["name"]
            transform = target["path"]
            if bone not in skeleton.indices or transform not in TRANSFORMS:
                raise ValueError(f"골격과 연결할 수 없는 동작 채널이다. {bone}/{transform}")
            sampler = samplers[channel["sampler"]]
            if sampler.get("interpolation", "LINEAR") != "LINEAR":
                raise ValueError("선형 보간으로 내보낸 Unreal 동작이 필요하다.")
            values = asset.array(sampler["output"])
            if len(times) != len(values):
                raise ValueError(f"동작의 키 시간과 값이 맞지 않는다. {bone}/{transform}")
            poses[transform][:, skeleton.indices[bone]] = values
        for name, values in poses.items():
            # 일정한 트랙은 첫 키만 소유하고 기존 샘플러에는 같은 배열 형태를 제공한다.
            bits = values.view(np.uint32)
            if np.all(bits == bits[:1]):
                poses[name] = np.broadcast_to(values[:1].copy(), values.shape)
        return cls(times, poses)

    @property
    def storage_bytes(self):
        return self.times.nbytes + sum(
            values[0].nbytes if values.strides[0] == 0 else values.nbytes
            for values in self.poses.values()
        )

    @property
    def duration_seconds(self):
        return float(self.times[-1])

    def sample(self, seconds, loop):
        if loop and self.duration_seconds > 0:
            seconds %= self.duration_seconds
        right = int(self.times.searchsorted(seconds, side="right"))
        if right == 0 or right == len(self.times):
            index = max(0, right - 1)
            return {name: values[index].copy() for name, values in self.poses.items()}
        left = right - 1
        weight = (seconds - self.times[left]) / (self.times[right] - self.times[left])
        first = {name: values[left] for name, values in self.poses.items()}
        second = {name: values[right] for name, values in self.poses.items()}
        return blend_skin_pose(first, second, weight)

    def sample_many(self, seconds, loop):
        seconds = np.asarray(seconds, dtype=np.float64)
        if loop and self.duration_seconds > 0:
            seconds = seconds % self.duration_seconds
        times = self.times
        if len(times) == 1:
            return {name: np.repeat(values[:1], len(seconds), axis=0) for name, values in self.poses.items()}
        right = times.searchsorted(seconds, side="right")
        ends = (right == 0) | (right == len(times))
        right = np.clip(right, 1, len(times) - 1)
        left = right - 1
        weight = (seconds.astype(times.dtype) - times[left]) / (times[right] - times[left])
        # 범위 밖에서는 원래 키를 그대로 복사한다.
        first = {name: values[left] for name, values in self.poses.items()}
        second = {name: values[right] for name, values in self.poses.items()}
        result = blend_skin_pose(first, second, np.clip(weight, 0, 1)[:, None, None])
        indices = np.where(seconds[ends] < times[0], 0, len(times) - 1)
        for name, values in self.poses.items():
            result[name][ends] = values[indices]
        return result


def blend_skin_pose(first, second, weight):
    result = {name: first[name] + (second[name] - first[name]) * weight
              for name in ("translation", "scale")}
    a, b = first["rotation"], second["rotation"]
    dot = np.sum(a * b, axis=-1, keepdims=True)
    b = np.where(dot < 0, -b, b)
    theta = np.arccos(np.clip(np.abs(dot), 0, 1))
    large = theta > .03
    denominator = np.where(large, np.sin(theta), 1)
    wa = np.where(large, np.sin((1 - weight) * theta) / denominator, 1 - weight)
    wb = np.where(large, np.sin(weight * theta) / denominator, weight)
    q = a * wa + b * wb
    result["rotation"] = q / np.linalg.norm(q, axis=-1, keepdims=True)
    return result


class MeshSkeleton:
    def __init__(self, asset):
        nodes = asset.data["nodes"]
        skin, = asset.data["skins"]
        joints = skin["joints"]
        parent_by_node = {child: index for index, node in enumerate(nodes) for child in node.get("children", ())}
        joint_by_node = {node: joint for joint, node in enumerate(joints)}
        self.parents = tuple(joint_by_node.get(parent_by_node.get(index), -1) for index in joints)
        self.indices = {nodes[index]["name"]: joint for joint, index in enumerate(joints)}
        if len(self.indices) != len(joints) or any(parent >= joint for joint, parent in enumerate(self.parents)):
            raise ValueError("Unreal 골격에서 본 순서 또는 이름이 중복됐다.")
        depths = []
        levels = {}
        for joint, parent in enumerate(self.parents):
            depth = 0 if parent < 0 else depths[parent] + 1
            depths.append(depth)
            if depth:
                levels.setdefault(depth, []).append(joint)
        self.joint_levels = [(np.asarray(rows), np.asarray([self.parents[row] for row in rows]))
                             for rows in levels.values()]
        self.bind_pose = {
            name: np.array([nodes[index].get(name, default) for index in joints], dtype=np.float32)
            for name, default in zip(TRANSFORMS, ((0, 0, 0), (0, 0, 0, 1), (1, 1, 1)))
        }
        self.parent_indices = np.asarray(self.parents, dtype=np.int64)
        self._world_pose_kernel = _compiled_world_pose
        if self._world_pose_kernel is not None:
            pose = self.bind_pose
            self._world_pose_kernel(pose["translation"][None], pose["rotation"][None],
                                    pose["scale"][None], self.parent_indices)
        # 행렬만 소유해 액세서의 뷰가 메시의 전체 glTF 버퍼를 붙잡지 않게 한다.
        inverse_bind = asset.array(skin["inverseBindMatrices"]).reshape(-1, 4, 4)
        self.inverse_bind = inverse_bind.transpose(0, 2, 1).copy(order="K")
        self.upper = self.descendants("waist")
        self._yaw_partition = None

    def descendants(self, name):
        member = self.indices.get(name, -2)
        result = set()
        for index, parent in enumerate(self.parents):
            if index == member or parent in result:
                result.add(index)
        return result

    def world_pose(self, values):
        rotation = values["rotation"]
        if (self._world_pose_kernel is not None and rotation.dtype == np.float32
                and rotation.ndim in (2, 3)):
            translation = np.ascontiguousarray(values["translation"])
            scale = np.ascontiguousarray(values["scale"])
            rotation = np.ascontiguousarray(rotation)
            if rotation.ndim == 2:
                return self._world_pose_kernel(translation[None], rotation[None], scale[None],
                                               self.parent_indices)[0]
            return self._world_pose_kernel(translation, rotation, scale, self.parent_indices)
        x, y, z, w = np.moveaxis(values["rotation"], -1, 0)
        matrices = np.zeros((*x.shape, 4, 4), dtype=np.float32)
        matrices[..., :3, :3] = np.moveaxis(np.array([
            (1 - 2*(y*y + z*z), 2*(x*y - z*w), 2*(x*z + y*w)),
            (2*(x*y + z*w), 1 - 2*(x*x + z*z), 2*(y*z - x*w)),
            (2*(x*z - y*w), 2*(y*z + x*w), 1 - 2*(x*x + y*y)),
        ]), (0, 1), (-2, -1)) * values["scale"][..., None, :]
        matrices[..., :3, 3] = values["translation"]
        matrices[..., 3, 3] = 1
        for joints, parents in self.joint_levels:
            matrices[..., joints, :, :] = matrices[..., parents, :, :] @ matrices[..., joints, :, :]
        return matrices

    def palette(self, matrices):
        return np.ascontiguousarray(matrices @ self.inverse_bind)

    def yaw_partition(self, upper_held=()):
        held = tuple(upper_held)
        partition = self._yaw_partition
        if partition is None or partition[0] != held:
            upper = self.upper.union(*(self.descendants(name) for name in held))
            partition = (held, sorted(upper), [joint for joint in range(len(self.parents)) if joint not in upper])
            self._yaw_partition = partition
        return partition[1], partition[2]

    def sample_pose(self, motion, seconds, loop, *, lower=None, upper_held=()):
        """yaw 적용 전 로컬 자세. lower가 있으면 하체 본만 그 동작으로 바꾼다."""
        pose = motion.sample(seconds, loop)
        if lower is not None:
            _, lower_joints = self.yaw_partition(upper_held)
            lower_motion, lower_seconds, lower_loop = lower
            other = lower_motion.sample(lower_seconds, lower_loop)
            for name in TRANSFORMS:
                pose[name][lower_joints] = other[name][lower_joints]
        return pose

    def posed(self, motion, seconds, loop, upper_yaw, lower_yaw, *, lower=None, upper_held=()):
        pose = self.sample_pose(motion, seconds, loop, lower=lower, upper_held=upper_held)
        return self.compose(pose, upper_yaw, lower_yaw, upper_held=upper_held)

    def compose(self, pose, upper_yaw, lower_yaw, *, upper_held=(), model_adjust=None):
        """로컬 자세를 월드 행렬로 만든다. model_adjust는 yaw 전 모델 공간 행렬을 제자리에서 고친다."""
        upper_joints, _ = self.yaw_partition(upper_held)
        model = self.world_pose(pose)
        if model_adjust is not None:
            model_adjust(model)
        matrices = yaw_matrix(lower_yaw) @ model
        if upper_joints and upper_yaw != lower_yaw:
            waist = matrices[self.indices["waist"], :3, 3]
            turn = yaw_matrix(upper_yaw - lower_yaw)
            turn[:3, 3] = waist - turn[:3, :3] @ waist
            matrices[upper_joints] = turn @ matrices[upper_joints]
        return matrices


def yaw_matrix(degrees):
    angle = radians(degrees)
    c, s = cos(angle), sin(angle)
    return np.array(((c, 0, -s, 0), (0, 1, 0, 0), (s, 0, c, 0), (0, 0, 0, 1)), dtype=np.float32)
