"""오류 검사 켬·끔 비교의 실행 순서·제외 판정·집계를 벤치마크 실행 없이 검사한다."""

import importlib.util
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ferrial_drive.diagnostics import gl_error_check_ab as ab


ROOT = Path(__file__).resolve().parents[2]


def load_benchmark():
    spec = importlib.util.spec_from_file_location("hardware_profile_benchmark_under_test",
                                                  ROOT / "tests/hardware_profile_benchmark.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(active, work=(1.0,) * 301, alive=10, status="completed"):
    frames = [{"work_ms": value, "update_ms": 1.0, "draw_submit_ms": value - 1, "draw_call_ms": value - 1,
               "alive_enemies": alive} for value in work]
    return {"status": status, "completed": status == "completed", "check_active": active,
            "frames": frames, "breakdown": {}}


class GlErrorCheckComparisonTests(unittest.TestCase):
    def test_order_alternates_and_command_separates_instrumentation(self):
        self.assertEqual([(number, name) for number, name, _ in ab.run_order(3)],
                         [(1, "on"), (1, "off"), (2, "off"), (2, "on"), (3, "on"), (3, "off")])
        plain, detail = ab.command("plain", "out"), ab.command("detail", "out")
        self.assertIn("--no-gpu-timer", plain)
        self.assertNotIn("--detail", plain)
        self.assertIn("--detail", detail)
        self.assertNotIn("--no-gpu-timer", detail)

    def test_rejects_wrong_state_unfinished_run_and_different_game(self):
        reference = ab.states(run(True))
        self.assertEqual(ab.run_problems(run(True), "on", reference), [])
        self.assertEqual(ab.run_problems(run(False), "off", reference), [])
        self.assertEqual(len(ab.run_problems(run(True), "off", reference)), 1)
        self.assertEqual(len(ab.run_problems(run(None), "on", reference)), 1)
        self.assertEqual(len(ab.run_problems(run(True, alive=9), "on", reference)), 1)
        self.assertIn("측정 미완료", ab.run_problems(run(True, status="error"), "on", reference))

    def test_plain_metrics_use_only_attack_frames(self):
        values = ab.metrics(run(True, work=(100.0,) * 300 + (10.0, 20.0)), "plain")
        self.assertEqual((values["work_ms"], values["work_p95_ms"]), (15.0, 20.0))

    def test_comparison_pairs_rounds_and_flags_mixed_direction(self):
        pairs, rows = ab.compare({(1, "on"): {"a": 10.0, "b": 5.0}, (1, "off"): {"a": 8.0, "b": 6.0},
                                  (2, "on"): {"a": 12.0, "b": 5.0}, (2, "off"): {"a": 9.0, "b": 4.0},
                                  (3, "on"): {"a": 99.0, "b": 99.0}})
        first, second = rows
        self.assertEqual(pairs, 2)
        self.assertEqual((first["on"], first["off"], first["difference"], first["same_sign"]), (11.0, 8.5, -2.5, True))
        self.assertEqual((second["difference_min"], second["difference_max"], second["same_sign"]), (-1.0, 1.0, False))
        text = ab.render_summary("plain", [{"round": 1, "name": "on", "power": "x", "problems": []}], rows, pairs)
        self.assertIn("| a | 11.00 | 8.50 | -2.50 [-3.00, -2.00] |", text)

    def test_full_flow_through_real_benchmark_parent_without_game(self):
        benchmark = load_benchmark()

        def child(command, **options):
            # 게임을 띄우는 자식만 대신한다. 인자 해석·출력 폴더 생성·보고서 작성은 실제 부모가 한다.
            output = Path(command[command.index("--output", command.index("--worker")) + 1])
            report = {"status": "completed", "pyopengl_per_call_error_check": os.environ[ab.ENVIRONMENT] != "0",
                      "benchmark": {"completed": True, "frames": [
                          {"work_ms": 10.0, "update_ms": 1.0, "draw_submit_ms": 8.0, "draw_call_ms": 7.5,
                           "present_ms": .1, "interval_ms": 10.0, "alive_enemies": 5, "enemy_projectiles": 0,
                           "combat_result": "running"} for _ in range(650)]}}
            (output / "report.json").write_text(json.dumps(report), encoding="utf-8")
            return 0, {"enabled": False}

        def run_parent(command, *, env, stdout, **options):
            with patch.dict(os.environ, env), patch("sys.argv", command[1:]),                     patch("ferrial_drive.diagnostics.resource_limits.run_gated_child", child),                     patch("ferrial_drive.diagnostics.benchmark_report.write_flamegraph", return_value=False):
                return SimpleNamespace(returncode=benchmark.main())

        with TemporaryDirectory() as directory:
            command = ab.command

            def command_with_real_script(mode, output):
                argv = command(mode, output)
                argv[1] = str(ROOT / "tests/hardware_profile_benchmark.py")
                return argv

            with patch.object(ab, "ROOT", Path(directory)), patch.object(ab, "command", command_with_real_script),                     patch.object(ab, "power_mode", return_value=ab.BEST_PERFORMANCE),                     patch.object(ab, "source_fingerprint", return_value="same"),                     patch.object(ab.subprocess, "run", run_parent), patch("builtins.print"):
                self.assertEqual(ab.main(["--rounds", "2"]), 0)
            summary, = Path(directory).glob("output/performance/*_glcheck_plain/summary.json")
            result = json.loads(summary.read_text(encoding="utf-8"))
            self.assertEqual((result["pairs"], [row["problems"] for row in result["records"]]), (2, [[]] * 4))
            self.assertEqual(len(list(summary.parent.glob("r*_o*/limits_final.json"))), 4)


if __name__ == "__main__":
    unittest.main()
