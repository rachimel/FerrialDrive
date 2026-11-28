"""스킨 메시의 Numba 계층 행렬을 NumPy 기준과 비교한다."""

import unittest

import numpy as np

from ferrial_drive.rendering.runtime_mesh import MeshSkeleton, _compiled_world_pose


class RuntimeMeshPoseTests(unittest.TestCase):
    @unittest.skipIf(_compiled_world_pose is None, "Numba를 사용할 수 없다.")
    def test_single_and_batched_pose_match_numpy(self):
        skeleton = MeshSkeleton.__new__(MeshSkeleton)
        skeleton.parents = (-1, 0, 1, 0)
        skeleton.joint_levels = [(np.array((1, 3)), np.array((0, 0))),
                                 (np.array((2,)), np.array((1,)))]
        skeleton.parent_indices = np.asarray(skeleton.parents, dtype=np.int64)
        skeleton._world_pose_kernel = _compiled_world_pose
        rotation = np.array(((0, 0, .1, .995), (.2, .1, 0, .97),
                             (.04, .2, .15, .96), (.1, 0, .2, .97)), dtype=np.float32)
        values = {
            "translation": np.array(((1, 2, 3), (2, 0, 1), (.5, .2, 0), (0, 4, -1)), dtype=np.float32),
            "rotation": rotation,
            "scale": np.array(((1, 1, 1), (1.1, .9, 1), (1, 1.2, 1), (.8, 1, 1)), dtype=np.float32),
        }
        for batches in (1, 8):
            pose = values if batches == 1 else {
                name: np.tile(array[None], (batches, 1, 1)) for name, array in values.items()
            }
            if batches != 1:
                pose["translation"][:, :, 0] += np.arange(batches, dtype=np.float32)[:, None] * .17
            skeleton._world_pose_kernel = None
            expected = skeleton.world_pose(pose)
            skeleton._world_pose_kernel = _compiled_world_pose
            actual = skeleton.world_pose(pose)
            self.assertEqual(actual.shape, expected.shape)
            np.testing.assert_allclose(actual, expected, rtol=1e-6, atol=1e-6)


if __name__ == "__main__":
    unittest.main()
