"""플레이어 골격 포즈를 GL 없이 평가해 렌더·판정·이펙트가 같은 자세를 공유하게 한다."""

import json
from pathlib import Path

import numpy as np

from ferrial_drive.json_io import read_json
from ferrial_drive.rendering.runtime_mesh import GltfAsset, MeshSkeleton, SkinMotion
from .upper_lower import PoseAttachments

M_TO_CM = 100.0


class PlayerPoseSampler:
    """플레이어 메시 카탈로그의 골격·동작과 본 로컬 앵커를 소유한다. 창·GL을 만들지 않는다."""

    def __init__(self, catalog_path, anchors_path):
        self.source = source = Path(catalog_path).resolve()
        catalog = json.loads(source.read_text(encoding="utf-8"))
        if catalog["version"] != 1:
            raise ValueError("지원하지 않는 플레이어 메시 카탈로그다.")
        self.motion_paths = {name: self._package_path(path) for name, path in catalog["motions"].items()}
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
        self._last_key = self._last_matrices = None

    def _package_path(self, relative):
        path = (self.source.parent / relative).resolve()
        if not path.is_relative_to(self.source.parent):
            raise ValueError("메시 카탈로그 밖의 경로다.")
        return path

    def has_motion(self, name):
        return name in self.motion_paths

    def motion(self, name):
        motion = self.motions.get(name)
        if motion is None:
            motion = self.motions[name] = SkinMotion.load(GltfAsset(self.motion_paths[name]), self.skeleton)
        return motion

    def matrices(self, name, seconds, loop, upper_yaw, lower_yaw, *, lower=None, upper_held=()):
        """메시 렌더와 같은 규칙으로 본 월드 행렬을 만든다. 같은 입력의 연속 호출은 재계산하지 않는다."""
        held = tuple(upper_held)
        key = (name, float(seconds), bool(loop), float(upper_yaw), float(lower_yaw), lower, held)
        if key == self._last_key:
            return self._last_matrices
        lower_motion = (self.motion(lower[0]), *lower[1:]) if lower else None
        result = self.skeleton.posed(self.motion(name), seconds, loop, upper_yaw, lower_yaw,
                                     lower=lower_motion, upper_held=held)
        self._last_key, self._last_matrices = key, result
        return result

    def anchor_cm(self, matrices, label):
        """앵커의 투영 공간 좌표(cm, z 위)를 돌려준다. PoseAttachments의 점과 같은 공간이다."""
        joint, local = self.anchors[label]
        transform = matrices[joint]
        point = transform[:3, :3] @ local + transform[:3, 3]
        return float(point[0]) * M_TO_CM, float(point[2]) * M_TO_CM, float(point[1]) * M_TO_CM


class LivePoseAttachments(PoseAttachments):
    """구운 부착점 대신 실제 FK 포즈의 앵커를 읽는다. 샘플러에 없는 동작·앵커는 구운 값을 쓴다."""

    def __init__(self, catalog, sampler, held_bones, *, smooth=False):
        super().__init__(catalog, smooth=smooth)
        self.sampler = sampler
        self.held_bones = held_bones

    def live(self, motion, label):
        return label in self.sampler.anchors and self.sampler.has_motion(motion) and motion in self.tracks

    def point(self, motion, seconds, label, *, fraction=1):
        if not self.live(motion, label):
            return super().point(motion, seconds, label, fraction=fraction)
        spec = self.tracks[motion]
        seconds = (seconds % spec["duration_seconds"] if spec["loop"]
                   else min(spec["duration_seconds"], max(0, seconds)))
        upper, lower = self.angles_at(fraction)
        matrices = self.sampler.matrices(motion, seconds, spec["loop"], upper, lower,
                                         upper_held=self.held_bones(motion))
        return self.sampler.anchor_cm(matrices, label)
