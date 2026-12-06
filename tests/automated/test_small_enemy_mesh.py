"""소형 적 3D 메시 후보의 형상·본 배정·포즈 표 검사. GPU와 게임 에셋 없이 공개 도형으로 실행한다."""

import unittest

import numpy as np

from ferrial_drive.rendering.small_enemy_mesh import (BONES, CAMERA_ELEVATION_DEGREES, CLIP_INDEX, CLIPS,
                                                      MATERIALS, ROLES, UPPER_BONE, WALK_FRAMES, BlockoutGeometry,
                                                      _bone_of, _pick_area, bake_clips, bake_walk, demo_operations,
                                                      hidden_triangles)


class SmallEnemyMeshTest(unittest.TestCase):
    def setUp(self):
        self.geometry = BlockoutGeometry(demo_operations())

    def test_ranges_cover_shared_lower_and_each_role(self):
        ranges = self.geometry.ranges
        self.assertEqual(set(ranges), {"lower", *ROLES})
        shadow = self.geometry.shadow_ranges
        lod = self.geometry.lod_ranges
        self.assertEqual(set(shadow), set(ranges))
        self.assertEqual(set(lod), set(ranges))
        low = self.geometry.low_ranges
        self.assertEqual(set(low), set(ranges))
        total = sum(count for group in (ranges, shadow, lod, low) for _, count in group.values())
        self.assertEqual(total, len(self.geometry.positions))
        for group in ranges:
            self.assertLess(shadow[group][1], ranges[group][1])
            self.assertLessEqual(shadow[group][1], lod[group][1])
            self.assertLessEqual(lod[group][1], ranges[group][1])
        # 시연 상체는 상자뿐이라 줄지 않는다. 링 로프트가 있는 하체는 줄어야 한다.
        self.assertLess(lod["lower"][1], ranges["lower"][1])
        self.assertLess(low["lower"][1], lod["lower"][1])
        self.assertEqual(self.geometry.detail_ranges, (ranges, lod, low))
        for _, count in ranges.values():
            self.assertGreater(count, 0)
            self.assertEqual(count % 3, 0)

    def test_lod_keeps_glow_material(self):
        start, count = self.geometry.lod_ranges["lower"]
        materials = set(self.geometry.attributes[start:start + count, 1].astype(int))
        self.assertIn(MATERIALS.index("Glow"), materials)

    def test_shared_vertices_rebuild_same_triangles(self):
        vertices, indices = self.geometry.shared_vertices()
        self.assertEqual(len(indices), len(self.geometry.positions))
        self.assertLess(len(vertices), len(self.geometry.positions))
        original = np.hstack((self.geometry.positions, self.geometry.normals, self.geometry.attributes))
        self.assertTrue(np.array_equal(vertices[indices], original))

    def test_hidden_triangles_are_downward_and_skip_death(self):
        poses, info = bake_clips(self.geometry)
        # 시연 도형도 공격 숙임 + 피격 기울기면 바닥이 보일 수 있어 숨김이 없다. 걷기만·기울기 없음으로 본다.
        walk_only = tuple(name for name, _, _ in CLIPS if name != "walk")
        hidden = hidden_triangles(self.geometry, poses, info, skip_clips=walk_only, tilt_degrees=0)
        normals_z = self.geometry.normals[0::3, 2]
        self.assertTrue(hidden.any())
        # 숨긴 면은 모두 쉬는 자세에서 아래를 향한다. 위를 향한 면은 숨기지 않는다.
        self.assertTrue(np.all(normals_z[hidden] < 0))
        self.assertFalse(hidden[normals_z > 0].any())
        # 모든 동작을 넣으면(사망 포함) 숨김이 같거나 줄어든다.
        everything = hidden_triangles(self.geometry, poses, info, skip_clips=(), tilt_degrees=0)
        self.assertTrue(np.all(hidden | ~everything))
        self.assertLessEqual(everything.sum(), hidden.sum())

    def test_hidden_rule_matches_camera_geometry(self):
        # 법선이 수직 아래면 고도 e 카메라는 어느 yaw에서도 못 본다. 기울기·여유를 다 쓰면 경계를 넘는다.
        poses, info = bake_clips(self.geometry)
        steep = hidden_triangles(self.geometry, poses, info, tilt_degrees=0, margin_degrees=0)
        loose = hidden_triangles(self.geometry, poses, info, tilt_degrees=90 - CAMERA_ELEVATION_DEGREES,
                                 margin_degrees=1)
        self.assertGreaterEqual(steep.sum(), loose.sum())
        self.assertFalse(loose.any())
        self.assertIn("death", CLIP_INDEX)

    def test_pick_area_keeps_widest_quad_of_hexagon(self):
        angles = np.linspace(0, 2 * np.pi, 6, endpoint=False)
        ring = np.column_stack((np.cos(angles), np.sin(angles), np.zeros(6)))
        picked = _pick_area([ring, ring + (0, 0, 1)], 4)
        self.assertEqual(len(picked[0]), 4)
        # 정육각형에서 고른 4점 사각형 넓이는 최대값 sqrt(3)이어야 한다(반올림 균등 추출은 더 작다).
        polygon = picked[0]
        area = np.linalg.norm(np.cross(polygon, np.roll(polygon, -1, axis=0)).sum(axis=0)) / 2
        self.assertAlmostEqual(area, np.sqrt(3), places=5)

    def test_bone_assignment_by_part_name(self):
        self.assertEqual(_bone_of("Assault_Pelvis"), 0)
        self.assertEqual(_bone_of("Assault_LegFL_ShoulderPin"), 1)
        self.assertEqual(_bone_of("Assault_LegFL_Femur"), 2)
        self.assertEqual(_bone_of("Assault_LegBR_Tibia"), 12)
        self.assertEqual(_bone_of("Ranged_Barrel"), UPPER_BONE)
        self.assertEqual(_bone_of("Ranged_SideLightL"), 0)
        with self.assertRaises(ValueError):
            _bone_of("Assault_LegFL_Unknown")

    def test_normals_are_unit_length(self):
        lengths = np.linalg.norm(self.geometry.normals, axis=1)
        self.assertTrue(np.allclose(lengths, 1, atol=1e-5))

    def test_walk_table_shape_and_body_rigidity(self):
        table = bake_walk(self.geometry)
        self.assertEqual(table.shape, (WALK_FRAMES, BONES, 4, 4))
        self.assertEqual(table.dtype, np.float32)
        # 열 우선 저장: 마지막 행이 아니라 마지막 열 블록(전치 후 행 3)이 이동이다.
        matrices = table.transpose(0, 1, 3, 2)
        self.assertTrue(np.allclose(matrices[:, :, 3], (0, 0, 0, 1), atol=1e-6))
        rotations = matrices[:, :, :3, :3]
        identity = np.einsum("fbij,fbkj->fbik", rotations, rotations)
        self.assertTrue(np.allclose(identity, np.eye(3), atol=1e-5))

    def test_swing_leg_lifts_foot(self):
        table = bake_walk(self.geometry).transpose(0, 1, 3, 2).astype(float)
        foot = np.append(self.geometry.pivots["FL"]["foot"], 1)
        tibia = 1 + 0 * 3 + 2
        heights = [(table[frame, tibia] @ foot)[2] for frame in range(WALK_FRAMES)]
        # FL은 위상 0~0.5에서 든다. 들린 프레임의 발이 정지 프레임보다 높다.
        self.assertGreater(max(heights[1:WALK_FRAMES // 2]), heights[0] + .05)

    def test_clip_table_ranges(self):
        table, info = bake_clips(self.geometry)
        self.assertEqual(len(info), len(CLIPS))
        for (name, seconds, loop), (start, frames, looped, fps) in zip(CLIPS, info):
            self.assertEqual(bool(looped), loop)
            # 단발 클립은 끝 자세까지 포함한다: 마지막 프레임 시각이 클립 길이다.
            last = (frames if loop else frames - 1) / fps
            self.assertAlmostEqual(last, seconds, places=5)
        end = info[-1][0] + info[-1][1]
        self.assertEqual(table.shape[0], end)
        self.assertTrue(np.all(np.diff(info[:, 0]) == info[:-1, 1]))

    def test_death_lowers_body(self):
        table, info = bake_clips(self.geometry)
        matrices = table.transpose(0, 1, 3, 2)
        start, frames = int(info[-1][0]), int(info[-1][1])
        self.assertLess(matrices[start + frames - 1, 0, 2, 3], matrices[start, 0, 2, 3] - .3)


if __name__ == "__main__":
    unittest.main()
