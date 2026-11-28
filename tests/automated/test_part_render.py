"""독립 파츠 출력의 원본 시각·방향·끝점과 입력 거부 규약을 검사한다."""

import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from automate.unreal.part_capture_sharing import capture_plans
from automate.unreal.part_render import project_point, schedule
from automate.unreal.part_render_catalog import combine
from automate.unreal.pose_table import upper_bone_names


class PartScheduleTests(unittest.TestCase):
    def test_each_direction_keeps_source_duration_and_last_pose(self):
        motions = {"attack": {"frame_count": 6, "animation_asset": "/Game/Source", "loop": False},
                   "run": {"frame_count": 4, "animation_asset": "/Game/Run", "loop": True}}
        rows, count = schedule(motions, [0, 3])
        self.assertEqual(count, 24)
        self.assertEqual([row["start"] for row in rows], [0, 7, 14, 19])
        self.assertEqual([row["yaw_degrees"] for row in rows], [0, 135, 0, 135])
        self.assertEqual(rows[0]["duration_seconds"], .5)
        self.assertEqual(rows[2]["source_frame_count"], 4)
        self.assertEqual(rows[2]["count"], 5)

    def test_invalid_direction_or_sample_rate_is_rejected(self):
        motion = {"run": {"frame_count": 4, "animation_asset": "/Game/Run"}}
        for directions in ([], [0, 0], [-1], [8], [True]):
            with self.subTest(directions=directions), self.assertRaises(ValueError):
                schedule(motion, directions)
        for fps in (True, 24.0, 60):
            with self.subTest(fps=fps), self.assertRaises(ValueError):
                schedule(motion, [0], fps=fps)
        motion["run"]["fps"] = 24
        with self.assertRaises(ValueError):
            schedule(motion, [0])

    def test_more_output_samples_keep_the_authored_motion_duration(self):
        for fps in (24, 30):
            rows, count = schedule({"attack": {"frame_count": 6, "animation_asset": "/Game/Source"}}, [0], fps=fps)
            self.assertEqual(count, fps // 2 + 1)
            self.assertEqual(rows[0]["duration_seconds"], .5)
            self.assertEqual((rows[0]["count"] - 1) / fps, rows[0]["duration_seconds"])
        with self.assertRaises(ValueError):
            schedule({"odd": {"frame_count": 5, "animation_asset": "/Game/Source"}}, [0], fps=30)

    def test_anchor_projection_keeps_screen_axes_and_depth_translation(self):
        camera = {"position": [0, 100, 0], "target": [0, 0, 0], "width_cm": 100}
        self.assertEqual(project_point([10, 0, 20], camera, [100, 100]), [60, 30, 100])
        self.assertEqual(project_point([10, 10, 20], camera, [100, 100]), [60, 30, 90])

    def test_baked_hip_fire_gun_tracks_the_holding_hand_group(self):
        plan = {"bones": [{"name": name, "parent": parent} for name, parent in (
            ("Root", None), ("waist", "Root"), ("hand_r", "waist"), ("weapon_gun", "Root"),
        )]}
        self.assertTrue({"hand_r", "weapon_gun"} <= upper_bone_names(plan, [], motion="gun_hip_fire"))
        self.assertNotIn("weapon_gun", upper_bone_names(plan, [], motion="gun_holster"))


class PartCaptureSharingTests(unittest.TestCase):
    def test_moving_shadow_caster_prevents_static_part_sharing(self):
        class Animation:
            def __init__(self, moving):
                self.moving = moving

        def pose(animation, bone, time, extract_root_motion):
            x = time if animation.moving and bone == "leg" else 0
            return SimpleNamespace(translation=SimpleNamespace(x=x, y=0, z=0),
                                   rotation=SimpleNamespace(x=0, y=0, z=0, w=1),
                                   scale3d=SimpleNamespace(x=1, y=1, z=1))

        animations = {"idle": Animation(False), "walk": Animation(True)}
        fake_unreal = SimpleNamespace(AnimSequence=Animation, load_asset=animations.get,
                                     AnimationLibrary=SimpleNamespace(get_bone_pose_for_time=pose))
        definitions = {name: {"animation_asset": name, "frame_count": 4} for name in animations}
        segments, _ = schedule(definitions, [0], fps=24)
        metadata = {"segments": segments, "plan_only": True}
        rig = {"bones": [{"name": "body", "parent": "Root"}, {"name": "leg", "parent": "Root"}]}
        with patch.dict("sys.modules", unreal=fake_unreal):
            shared = capture_plans(metadata, rig, {"body": [{"bone": "body"}]}, definitions)
        self.assertEqual(shared["body"]["frame_count"], 12)
        self.assertFalse(shared["body"]["samples"][-1][2])
        self.assertEqual(metadata["pose_only_sharing_frame_counts"]["body"], 3)


class PartDepthTests(unittest.TestCase):
    def test_crossing_parts_change_order_per_pixel_and_keep_edge_alpha(self):
        import numpy as np
        from ferrial_drive.rendering.part_composition import compose_depth_layers
        red = np.array([[[1, 0, 0, 1], [1, 0, 0, .5]]], dtype=np.float32)
        blue = np.array([[[0, 0, 1, 1], [0, 0, 1, 1]]], dtype=np.float32)
        result = compose_depth_layers([(red, np.array([[2, 1]])), (blue, np.array([[1, 2]]))])
        np.testing.assert_allclose(result, [[[0, 0, 1, 1], [.5, 0, .5, 1]]])

    def test_translated_surface_moves_depth_with_color_and_preserves_endpoints(self):
        import numpy as np
        from ferrial_drive.rendering.part_composition import interpolate_depth_layer
        a, b = np.zeros((3, 7, 4), np.float32), np.zeros((3, 7, 4), np.float32)
        a[1, 1] = [1, 0, 0, 1]
        b[1, 3] = [1, 0, 0, 1]
        forward = np.zeros((3, 7, 2), np.float32)
        forward[..., 0] = 2
        da, db = np.full((3, 7), np.inf), np.full((3, 7), np.inf)
        da[1, 1], db[1, 3] = 100, 120
        color, depth = interpolate_depth_layer(a, b, forward, -forward, da, db, .5)
        np.testing.assert_allclose(color[1, 2], [1, 0, 0, 1], atol=.0001)
        self.assertAlmostEqual(depth[1, 2], 110, places=3)
        first, first_depth = interpolate_depth_layer(a, b, forward, -forward, da, db, 0)
        np.testing.assert_array_equal(first, a)
        np.testing.assert_array_equal(first_depth, da)


class PartCatalogTests(unittest.TestCase):
    def make_member(self, root, folder, name, fps, *, digest="unchanged"):
        path = root / folder / "part_catalog.json"
        path.parent.mkdir(parents=True)
        (path.parent / "clip.json").write_text('{"pairs": []}', encoding="utf-8")
        row = {"version": 1, "type": "independent_part_motion", "size": [4, 4], "pivot": [2, 0],
               "pixel_scale": 1, "parts": ["body"], "decoder": {"scale": 2},
               "depth_units": "Unreal centimeters", "depth_encoding": "little_endian_float32_zlib",
               "source_sha256": {"source.json": digest}, "fps": fps,
               "ownership": {name: {"body": "upper"}},
               "clips": {name + "/d0": {"parts": {"body": {"clip": "clip.json"}}}}}
        path.write_text(json.dumps(row), encoding="utf-8")
        return path

    def test_combines_mixed_rates_without_copying_or_changing_members(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            a = self.make_member(root, "slow", "idle", 24)
            b = self.make_member(root, "fast", "attack", 30)
            originals = a.read_bytes(), b.read_bytes()
            output = root / "part_catalog.json"
            result = combine([a, b], output)
            catalog = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(result["sample_rates"], [24, 30])
            self.assertEqual(catalog["clips"]["attack/d0"]["fps"], 30)
            self.assertEqual(catalog["clips"]["idle/d0"]["parts"]["body"]["clip"], "slow/clip.json")
            self.assertEqual((a.read_bytes(), b.read_bytes()), originals)
            with self.assertRaises(FileExistsError):
                combine([a, b], output)

    def test_duplicate_motion_and_different_source_hash_are_rejected_before_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            a = self.make_member(root, "a", "idle", 24)
            b = self.make_member(root, "b", "idle", 48)
            c = self.make_member(root, "c", "attack", 48, digest="changed")
            for source in (b, c):
                output = root / (source.parent.name + "_combined.json")
                with self.assertRaises(ValueError):
                    combine([a, source], output)
                self.assertFalse(output.exists())
