"""소형 적 3D 메시 후보의 형상·본 배정·포즈 표 검사. GPU와 게임 에셋 없이 공개 도형으로 실행한다."""

import unittest

import numpy as np

from ferrial_drive.rendering.small_enemy_mesh import (BONES, CLIPS, LEGS, MATERIALS, ROLES, TEXTURED, UPPER_BONE,
                                                      VERTEX_FLOATS, WALK_FRAMES, BlockoutGeometry, PartMeshGeometry,
                                                      _bone_of, _pick_area, bake_clips, bake_walk, demo_operations,
                                                      load_pose_table, retarget_pose_table)


def synthetic_part_lower(scale=1.3):
    """공개 시연 블록아웃의 하체를 배율만 바꿔 부품 하체 배열로 만든다(관절 위치가 다른 형상)."""
    source = BlockoutGeometry(demo_operations())
    start, count = source.ranges["lower"]
    section = slice(start, start + count)
    lower = {"positions": source.positions[section] * scale, "normals": source.normals[section],
             "uvs": np.zeros((count, 2), np.float32),
             "tangents": np.tile(np.array((1, 0, 0, 1), np.float32), (count, 1)),
             "attributes": np.column_stack((source.attributes[section, 0], np.full(count, TEXTURED))).astype(np.float32)}
    for leg in LEGS:
        pivot = source.pivots[leg]
        lower[f"pivot_{leg}_hip_yaw_pivot"] = pivot["turret"] * scale
        lower[f"pivot_{leg}_thigh_pivot"] = pivot["shoulder"] * scale
        lower[f"pivot_{leg}_knee_pivot"] = pivot["knee"] * scale
        lower[f"pivot_{leg}_knee_axis"] = pivot["knee_axis"]
    return source, lower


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
        original = self.geometry.interleaved()
        self.assertEqual(original.shape[1], VERTEX_FLOATS)
        self.assertTrue(np.array_equal(vertices[indices], original))

    def test_part_mesh_lifts_uppers_and_shares_lower(self):
        source, lower = synthetic_part_lower()
        geometry = PartMeshGeometry(lower, source)
        count = len(lower["positions"])
        for ranges in (geometry.ranges, geometry.lod_ranges, geometry.low_ranges, geometry.shadow_ranges):
            self.assertEqual(ranges["lower"], (0, count))
            self.assertEqual(set(ranges), {"lower", *ROLES})
        body_top = lower["positions"][lower["attributes"][:, 0] == 0][:, 2].max()
        self.assertAlmostEqual(float(geometry.upper_pivot[2]), float(body_top), places=5)
        start, length = geometry.ranges["assault"]
        source_start, _ = source.ranges["assault"]
        lift = geometry.positions[start, 2] - source.positions[source_start, 2]
        self.assertAlmostEqual(float(lift), float(body_top - source.upper_pivot[2]), places=4)
        self.assertEqual(geometry.interleaved().shape, (len(geometry.positions), VERTEX_FLOATS))
        self.assertEqual(set(geometry.attributes[:count, 1].astype(int)), {TEXTURED})

    def test_part_upper_replaces_role_in_every_range(self):
        source, lower = synthetic_part_lower()
        count = 6
        upper = {"positions": np.random.default_rng(0).random((count, 3)).astype(np.float32),
                 "normals": np.tile(np.array((0, 0, 1), np.float32), (count, 1)),
                 "uvs": np.zeros((count, 2), np.float32),
                 "tangents": np.tile(np.array((1, 0, 0, 1), np.float32), (count, 1)),
                 "attributes": np.tile(np.array((UPPER_BONE, TEXTURED), np.float32), (count, 1))}
        textures = {"basecolor": "b.png", "normal": "n.png", "energy": "e.png"}
        geometry = PartMeshGeometry(lower, source, uppers={"assault": {"arrays": upper, "textures": textures}})
        part_range = geometry.ranges["assault"]
        self.assertEqual(part_range[1], count)
        for ranges in (geometry.ranges, geometry.lod_ranges, geometry.low_ranges, geometry.shadow_ranges):
            self.assertEqual(ranges["assault"], part_range)
        start = part_range[0]
        np.testing.assert_allclose(geometry.positions[start:start + count], upper["positions"])
        self.assertEqual(geometry.role_textures, {"assault": textures})
        # 나머지 역할은 블록아웃 상체를 그대로 올려 쓴다.
        self.assertEqual(geometry.ranges["ranged"][1], source.ranges["ranged"][1])
        bad = dict(upper, attributes=upper["attributes"].copy())
        bad["attributes"][0, 0] = 0
        with self.assertRaises(ValueError):
            PartMeshGeometry(lower, source, uppers={"assault": {"arrays": bad}})
        with self.assertRaises(ValueError):
            PartMeshGeometry(lower, source, uppers={"tank": {"arrays": upper}})

    def test_part_mesh_rejects_upper_bone_in_lower(self):
        source, lower = synthetic_part_lower()
        lower["attributes"] = lower["attributes"].copy()
        lower["attributes"][0, 0] = UPPER_BONE
        with self.assertRaises(ValueError):
            PartMeshGeometry(lower, source)

    def test_retarget_matches_procedural_pose_of_target(self):
        source, lower = synthetic_part_lower()
        target = PartMeshGeometry(lower, source)
        table, _ = bake_clips(source)
        expected, _ = bake_clips(target)
        moved = retarget_pose_table(table, source, target)
        self.assertEqual(moved.shape, table.shape)
        np.testing.assert_allclose(moved, expected, atol=1e-5)

    def test_pick_area_keeps_widest_quad_of_hexagon(self):
        angles = np.linspace(0, 2 * np.pi, 6, endpoint=False)
        ring = np.column_stack((np.cos(angles), np.sin(angles), np.zeros(6)))
        picked = _pick_area([ring, ring + (0, 0, 1)], 4)
        self.assertEqual(len(picked[0]), 4)
        # 정육각형에서 고른 4점 사각형 넓이는 최대값 sqrt(3)이어야 한다(반올림 균등 추출은 더 작다).
        polygon = picked[0]
        area = np.linalg.norm(np.cross(polygon, np.roll(polygon, -1, axis=0)).sum(axis=0)) / 2
        self.assertAlmostEqual(area, np.sqrt(3), places=5)

    def test_pose_table_file_round_trip_and_validation(self):
        import tempfile
        from pathlib import Path

        table, info = bake_clips(self.geometry)
        names = np.array([name for name, _, _ in CLIPS])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "pose_table.npz"
            np.savez(path, table=table, info=info, clips=names)
            loaded, loaded_info, loaded_names = load_pose_table(path)
            self.assertTrue(np.array_equal(loaded, table))
            self.assertTrue(np.array_equal(loaded_info, info))
            self.assertEqual(loaded_names, tuple(names))
            broken = Path(folder) / "broken.npz"
            np.savez(broken, table=table[:, :3], info=info, clips=names)
            with self.assertRaises(ValueError):
                load_pose_table(broken)
            short = Path(folder) / "short.npz"
            np.savez(short, table=table[:10], info=info, clips=names)
            with self.assertRaises(ValueError):
                load_pose_table(short)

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
