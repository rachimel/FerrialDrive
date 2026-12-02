"""ADV 배경 공통 코어(투영·선·레이어 합성·요소별 시드·실행기·구역 차이)를 검사한다."""

import json
import math
from pathlib import Path
import shutil
import tempfile
import unittest

import numpy as np
from PIL import Image

from Tools.adv_background.camera import Camera
from Tools.adv_background.canvas import Canvas, LineStyle
from Tools.adv_background.layers import LayerStack, Workers
from Tools.adv_background.seeds import element_rng
from Tools.adv_background.check_region_diff import region_diff

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "samples" / "adv_background" / "basic_street" / "scene.json"
SCENE00_CAMERA = {
    "base_size": [1672, 941], "output_width": 1920, "supersample": 3, "focal_px": 1312.0,
    "center_px": [836.0, 520.0], "eye_m": 1.6, "yaw": {"atan": [501, 1312.0]},
    "zoom": {"k": 1.5, "pivot": [1050.0, 435.0], "target": [940.0, 345.0]}, "near_m": 0.6,
}

try:
    import psd_tools  # noqa: F401
    HAS_PSD = True
except ImportError:
    HAS_PSD = False


class CameraTests(unittest.TestCase):
    def setUp(self):
        self.camera = Camera.from_config(SCENE00_CAMERA)

    def test_matches_scene00_builder_constants(self):
        rs = 1920 / 1672
        self.assertEqual((self.camera.width, self.camera.height), (1920, int(941 * rs)))
        self.assertEqual(self.camera.focal, 1312.0 * 1.5 * rs)
        self.assertEqual(self.camera.cx, (940.0 + 1.5 * (836.0 - 1050.0)) * rs)
        self.assertEqual(self.camera.hy, (345.0 + 1.5 * (520.0 - 435.0)) * rs)
        self.assertEqual(self.camera.yaw, math.atan(501 / 1312.0))

    def test_eye_height_projects_to_horizon(self):
        for s, l in ((10, 0), (40, -5), (120, 3)):
            self.assertAlmostEqual(self.camera.project((s, l, self.camera.eye))[1], self.camera.hy)

    def test_far_road_line_approaches_vanishing_point(self):
        x, y = self.camera.project((1e6, 0, 0))
        vx, vy = self.camera.vanishing_point()
        self.assertAlmostEqual(x, vx, delta=1.0)
        self.assertAlmostEqual(y, vy, delta=1.0)

    def test_clip_near_cuts_segment_at_near_plane(self):
        a, b = (-5.0, 0.0, 0.0), (20.0, 0.0, 0.0)
        clipped = self.camera.clip_near([a, b], closed=False)
        self.assertAlmostEqual(self.camera.depth(*clipped[0][:2]), self.camera.near)
        self.assertEqual(clipped[-1], b)


class LineAndLayerTests(unittest.TestCase):
    def setUp(self):
        config = dict(SCENE00_CAMERA, output_width=320)
        self.camera = Camera.from_config(config)

    def test_depth_bands(self):
        style = LineStyle()
        self.assertEqual([style.depth_width(z) for z in (2, 8, 23.9, 24, 500)], [4.6, 2.5, 2.5, 1.1, 1.1])

    def test_stroke_tapers_and_draws(self):
        canvas = Canvas(self.camera)
        canvas.stroke((6, -2, 0), (30, -2, 0))
        alpha = np.asarray(canvas.done())[..., 3]
        self.assertGreater(int((alpha > 0).sum()), 0)

    def test_blend_modes_and_threads_match(self):
        w, h = 16, 12
        base = Image.new("RGBA", (w, h), (200, 100, 50, 255))
        mult = Image.new("RGBA", (w, h), (128, 128, 128, 128))
        scr = Image.new("RGBA", (w, h), (64, 64, 64, 255))
        results = []
        for threads in (1, 4):
            stack = LayerStack(w, h, Workers(threads))
            stack.add("a", "base", base)
            stack.add("a", "mult", mult, "multiply")
            stack.add("a", "screen", scr, "screen")
            results.append(np.asarray(stack.composite()))
            stack.workers.close()
        np.testing.assert_array_equal(results[0], results[1])
        b = np.array([200, 100, 50]) / 255
        gray, alpha = 128 / 255, 128 / 255
        multiplied = b * (1 - alpha) + (b * gray) * alpha      # 곱하기, 알파 반
        expected = 1 - (1 - multiplied) * (1 - 64 / 255)        # 스크린, 불투명
        np.testing.assert_allclose(results[0][0, 0] / 255, expected, atol=1 / 255)

    def test_rejects_unknown_blend(self):
        stack = LayerStack(4, 4)
        with self.assertRaises(ValueError):
            stack.add("a", "x", Image.new("RGBA", (4, 4)), "overlay")


class SeedTests(unittest.TestCase):
    def test_element_streams_are_stable_and_independent(self):
        first = [element_rng("scene", "wall_01").random() for _ in range(2)]
        self.assertEqual(first[0], first[1])
        a = element_rng("scene", "wall_01")
        b = element_rng("scene", "wall_02")
        before = b.random()
        b2 = element_rng("scene", "wall_02")
        for _ in range(50):
            a.random()                                   # 다른 요소의 소비량은 영향이 없다
        self.assertEqual(before, b2.random())
        self.assertNotEqual(element_rng("scene", "wall_01").random(), element_rng("scene", "wall_01", 1).random())

    def test_empty_id_rejected(self):
        with self.assertRaises(ValueError):
            element_rng("scene", "")


class RegionDiffTests(unittest.TestCase):
    def test_reports_change_outside_allowed_box(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "a.png", Path(tmp) / "b.png"
            img = np.zeros((20, 30, 3), np.uint8)
            Image.fromarray(img).save(a)
            img[2:4, 2:4] = 200                           # 허용 구역 안
            img[15, 25] = 200                             # 허용 구역 밖
            Image.fromarray(img).save(b)
            report, _, _ = region_diff(a, b, [(0, 0, 10, 10)])
            self.assertEqual(report["changed_pixels"], 5)
            self.assertEqual(report["outside_pixels"], 1)
            self.assertEqual(report["outside_bbox"], [25, 15, 26, 16])


class PlanTests(unittest.TestCase):
    def setUp(self):
        from Tools.adv_background.scene import load_scene
        self.config = load_scene(SAMPLE)

    def test_sample_plan_passes(self):
        from Tools.adv_background.plan import validate
        self.assertEqual(validate(self.config), [])

    def test_detects_missing_reason_and_broken_links(self):
        from Tools.adv_background.plan import validate
        plan = self.config["plan"]
        plan["elements"][0]["reason"] = ""
        plan["elements"][0]["connects"] = ["ghost"]
        plan["focus"] = "nowhere"
        plan["pass_plan"] = [p for p in plan["pass_plan"] if p["pass"] != "buildings"]
        plan["budget_versions"] = 12
        problems = " / ".join(validate(self.config))
        for needle in ("reason", "ghost", "focus nowhere", "buildings의 pass_plan", "left_row를 그리는 패스", "budget"):
            self.assertIn(needle, problems)

    def test_checklist_reads_common_and_selected_conditions(self):
        from Tools.adv_background.plan import required_checklist
        common = {i for i, _, scope in required_checklist([]) }
        with_damage = {i for i, _, _ in required_checklist(["파손"])}
        self.assertIn("P1", common)
        self.assertNotIn("F5", common)
        self.assertTrue({"F5", "F9", "F12"} <= with_damage)
        self.assertNotIn("V1", with_damage)                         # SCENE 00 고유는 자동으로 넣지 않는다

    def test_render_lists_checklist(self):
        from Tools.adv_background.plan import render
        text = render(self.config, [])
        self.assertIn("- [ ] P1", text)
        self.assertIn("- [ ] X1", text)
        self.assertNotIn("검사 미통과", text)


class SketchTests(unittest.TestCase):
    def test_shadow_falls_away_from_sun(self):
        from Tools.adv_background.sketch import ground_shadow
        box = [10, 12, 0, 2, 0, 6]
        hull = ground_shadow(box, {"azimuth_deg": 90, "elevation_deg": 45})   # 해가 +l(오른쪽)
        self.assertLess(min(l for _, l in hull), 0 - 5.9)                        # 그림자는 -l로 높이만큼

    def test_roof_visibility_follows_eye_height(self):
        from Tools.adv_background.sketch import visible_faces
        camera = Camera.from_config(SCENE00_CAMERA)
        self.assertNotIn("top", visible_faces([20, 30, -9, -6, 0, 12], camera))
        self.assertIn("top", visible_faces([20, 30, -9, -6, 0, 1.0], camera))

    def test_adv_constants_match_game_source(self):
        import ast
        from Tools.adv_background import sketch
        tree = ast.parse((ROOT / "ferrial_drive" / "ui" / "adv_application.py").read_text(encoding="utf-8"))
        values = {}
        for node in tree.body:
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                values[node.targets[0].id] = node.value
        bottom = ast.literal_eval(values["DIALOGUE_BOTTOM_PIXELS"])
        self.assertEqual(ast.literal_eval(values["GRADIENT_TOP_PIXELS"]), sketch.ADV_GRADIENT_TOP_PIXELS)
        area = values["TEXT_AREA"]
        x, y, w = (ast.literal_eval(a) for a in area.args[:3])
        self.assertEqual((x, y, w, bottom - y), sketch.ADV_TEXT_AREA)
        self.assertIn("1.35", ast.unparse(tree))                    # 그러데이션 지수

    def test_sketch_writes_gate_material(self):
        from Tools.adv_background.sketch import run
        with tempfile.TemporaryDirectory() as tmp:
            data = run(SAMPLE, tmp, width=480)
            names = sorted(p.name for p in Path(tmp).iterdir())
            self.assertEqual(names, ["basic_street_sketch_composition.png", "basic_street_sketch_game_mock.png",
                                     "basic_street_sketch_report.json", "basic_street_sketch_sheet.png",
                                     "basic_street_sketch_values.png"])
            row = next(e for e in data["elements"] if e["id"] == "left_row")
            self.assertFalse(row["top_visible"])
            self.assertEqual(data["focus"]["id"], "left_row")


def copy_sample(tmp):
    """샘플을 임시 폴더로 복사하고 출력·검수 폴더를 그 안으로 돌린다."""
    src = Path(tmp) / "scene"
    shutil.copytree(SAMPLE.parent, src)
    config = json.loads((src / "scene.json").read_text(encoding="utf-8"))
    config["output"]["dir"] = "out"
    config["review"] = {"dir": "review"}
    (src / "scene.json").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    return src / "scene.json"


class LoopTests(unittest.TestCase):
    def test_change_flags_detect_outside_and_protected(self):
        from Tools.adv_background.loop import change_flags
        before = Image.new("RGB", (20, 10))
        after = before.copy()
        after.putpixel((2, 2), (200, 0, 0))                     # 담당 구역 안
        after.putpixel((15, 5), (200, 0, 0))                    # 보호 요소 위
        cover = np.zeros((10, 20), bool)
        cover[:, :10] = True
        protect = np.zeros((10, 20), bool)
        protect[:, 12:] = True
        flags, changed = change_flags(before, after, cover, protect)
        self.assertEqual(int(changed.sum()), 2)
        self.assertEqual(flags["must_not_cover_pixels"], 1)
        self.assertGreater(flags["outside_cover_ratio"], 0)
        global_flags, _ = change_flags(before, after, np.zeros((10, 20), bool), protect)
        self.assertTrue(global_flags["global_pass"])
        self.assertNotIn("outside_cover_ratio", global_flags)

    def test_same_approach_twice_stops_and_new_approach_resets(self):
        from Tools.adv_background.loop import record, status
        with tempfile.TemporaryDirectory() as tmp:
            scene = copy_sample(tmp)
            record(scene, "buildings", "fix", "flat-windows", ["F1"], "창이 평면")
            self.assertFalse(status(scene)["stop"])
            record(scene, "buildings", "fix", "flat-windows", ["F1"], "여전히 평면")
            result = status(scene)
            self.assertTrue(result["stop"])
            self.assertIn("flat-windows", result["signals"][0])
            record(scene, "buildings", "fix", "recessed-frames", ["F1"], "단면이 얕다")
            row = next(p for p in status(scene)["passes"] if p["pass"] == "buildings")
            self.assertEqual((row["same_approach_fails"], row["approach"]), (1, "recessed-frames"))
            record(scene, "buildings", "pass", "recessed-frames")
            self.assertFalse(status(scene)["stop"])

    def test_budget_reached_with_open_items_stops(self):
        from Tools.adv_background.loop import record, status
        with tempfile.TemporaryDirectory() as tmp:
            scene = copy_sample(tmp)
            out = scene.parent / "out"
            out.mkdir()
            for version in range(1, 11):
                (out / f"basic_street_v{version:02d}_report.json").write_text("{}", encoding="utf-8")
            record(scene, "light", "fix", "warm-wash", ["C8"])
            result = status(scene)
            self.assertEqual(result["versions_saved"], 10)
            self.assertTrue(result["stop"])
            self.assertIn("C8", " ".join(result["signals"]))

    def test_record_requires_approach_and_known_verdict(self):
        from Tools.adv_background.loop import record
        with tempfile.TemporaryDirectory() as tmp:
            scene = copy_sample(tmp)
            with self.assertRaises(SystemExit):
                record(scene, "buildings", "fix", "")
            with self.assertRaises(SystemExit):
                record(scene, "buildings", "maybe", "x")

    def test_brief_carries_criteria_and_previous_fixes(self):
        from Tools.adv_background.loop import brief, record
        with tempfile.TemporaryDirectory() as tmp:
            scene = copy_sample(tmp)
            record(scene, "buildings", "fix", "flat-windows", ["F1"], "창 단면이 없다")
            text = brief(scene, "buildings")
            for needle in ("build_buildings", "left_row", "창이 벽 안에 있다", "덮으면 안 되는 요소: road",
                           "창 단면이 없다", "flat-windows", "ctx.rng"):
                self.assertIn(needle, text)

    def test_packet_builds_review_material(self):
        from Tools.adv_background.loop import packet
        with tempfile.TemporaryDirectory() as tmp:
            scene = copy_sample(tmp)
            data = packet(scene, "buildings", width=240)
            folder = Path(data["packet"])
            self.assertEqual(folder.name, "attempt_01")
            self.assertEqual(sorted(p.name for p in folder.iterdir()),
                             ["after.png", "before.png", "checklist.md", "diff_map.png", "game_mock.png",
                              "packet.json", "zoom_2x.png"])
            self.assertEqual(data["flags"]["must_not_cover_pixels"], 0)
            self.assertEqual(data["flags"]["outside_cover_ratio"], 0.0)
            with self.assertRaises(SystemExit):                  # 기록 전 같은 시도 폴더를 덮지 않는다
                packet(scene, "buildings", width=240)


@unittest.skipUnless(HAS_PSD, "psd-tools가 없다: Tools/adv_background/requirements.txt")
class BuildTests(unittest.TestCase):
    def test_sample_builds_and_round_trips(self):
        from Tools.adv_background.build import run
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(run(SAMPLE, width=240, threads=2, out_dir=tmp), 0)
            report = json.loads((Path(tmp) / "basic_street_v01_report.json").read_text(encoding="utf-8"))
            self.assertTrue(report["check"]["ok"])
            self.assertEqual([p["id"] for p in report["passes"]], ["sky", "ground", "buildings", "light", "guide"])
            with self.assertRaises(SystemExit):              # 같은 판은 덮어쓰지 않는다
                run(SAMPLE, width=240, out_dir=tmp)

    def test_until_writes_preview_only(self):
        from Tools.adv_background.build import run
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(run(SAMPLE, until="ground", width=240, out_dir=tmp), 0)
            names = sorted(p.name for p in Path(tmp).iterdir())
            self.assertEqual(names, ["basic_street_v01_until_ground.png"])

    def test_sky_is_independent_layer(self):
        from Tools.adv_background.build import run
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "scene"
            shutil.copytree(SAMPLE.parent, src)
            config = json.loads((src / "scene.json").read_text(encoding="utf-8"))
            config["passes"] = [p for p in config["passes"] if p["id"] != "sky"]
            (src / "scene.json").write_text(json.dumps(config), encoding="utf-8")
            self.assertEqual(run(src / "scene.json", width=240, out_dir=Path(tmp) / "out"), 0)


if __name__ == "__main__":
    unittest.main()
