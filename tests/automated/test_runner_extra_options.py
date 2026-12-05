"""Runner 추가 옵션의 파싱·자식 전달·선택창 입력을 창 없이 확인한다."""

import json
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "Tools"))

from unit_test_runner.gui import DropSession, handle_browser_event, handle_preset_event, preset_layout, extra_field_top
from unit_test_runner.processes import RunningTest, prepare_test, split_extra_options


SOURCE = '''UNIT_TEST_ENTRYPOINT = "standalone"
UNIT_TEST_SUPPORTS_MUTE = True
UNIT_TEST_SUPPORTS_HARDWARE_BENCHMARK = True
UNIT_TEST_PRESETS = ({"id": "a", "label": "A", "args": ["--count", "1"]},)
import json, os, sys
from pathlib import Path
Path(__file__).with_name("seen.json").write_text(json.dumps(
    {"argv": sys.argv[1:], "env": os.environ.get("FDRIVE_SAMPLE"), "utf8": os.environ.get("PYTHONUTF8")}))
'''


class ExtraOptionTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="runner-extra-")
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.path = self.directory / "scenario.py"
        self.path.write_text(SOURCE, encoding="utf-8")
        keys = ("SDL_KEYDOWN", "SDL_TEXTINPUT", "SDL_MOUSEBUTTONDOWN", "SDL_BUTTON_LEFT", "SDLK_ESCAPE", "SDLK_UP",
                "SDLK_DOWN", "SDLK_PAGEUP", "SDLK_PAGEDOWN", "SDLK_RETURN", "SDLK_KP_ENTER", "SDLK_SPACE",
                "SDLK_b", "SDLK_v", "SDLK_TAB", "SDLK_BACKSPACE", "SDLK_F5", "SDL_MOUSEWHEEL")
        self.pico = SimpleNamespace(**{name: index for index, name in enumerate(keys)}, KMOD_CTRL=0xC0,
                                    SDL_GetClipboardText=lambda: b" FDRIVE_SAMPLE=pasted\r\n")
        self.start = Mock(return_value=Mock())
        self.session = DropSession(start=self.start)

    def send(self, **values):
        return handle_preset_event(self.session, SimpleNamespace(**values), self.pico, 1280, 720)

    def key(self, name, **values):
        return self.send(type=self.pico.SDL_KEYDOWN, key=getattr(self.pico, name), **values)

    def text(self, value):
        return self.send(type=self.pico.SDL_TEXTINPUT, text=value)

    def test_split_environment_and_arguments(self):
        self.assertEqual(split_extra_options("  "), ((), ()))
        env, args = split_extra_options('FDRIVE_SAMPLE=a=b EMPTY= --path "C:\\my dir\\x#1" --set KEY=value')
        self.assertEqual(env, (("FDRIVE_SAMPLE", "a=b"), ("EMPTY", "")))
        self.assertEqual(args, ("--path", "C:\\my dir\\x#1", "--set", "KEY=value"))
        for bad in ('--path "unclosed', "fdrive_sample=1", "stray --detail", "FDRIVE_SAMPLE=1 stray"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                split_extra_options(bad)

    def test_child_process_receives_environment_and_arguments(self):
        before = os.environ.get("FDRIVE_SAMPLE")
        plan = prepare_test(self.path, preset="a", extra="FDRIVE_SAMPLE=arrays --count 2")
        self.assertEqual(plan.command[-4:], ("--count", "1", "--count", "2"))
        child = RunningTest.start(plan)
        try:
            self.assertEqual(child.process.wait(timeout=30), 0, child.output_tail())
        finally:
            child.close()
        seen = json.loads((self.directory / "seen.json").read_text())
        self.assertEqual(seen, {"argv": ["--count", "1", "--count", "2"], "env": "arrays", "utf8": "1"})
        self.assertEqual(os.environ.get("FDRIVE_SAMPLE"), before)  # 부모 환경은 바꾸지 않는다.

    def test_typing_does_not_toggle_shortcuts_and_is_passed_on_launch(self):
        self.session.drop((self.path,))
        self.key("SDLK_TAB")
        self.assertTrue(self.session.extra_focused)
        for name, character in (("SDLK_b", "b"), ("SDLK_SPACE", " "), ("SDLK_v", "v")):
            self.key(name)
            self.text(character)
        self.assertFalse(self.session.muted or self.session.hardware_benchmark)
        self.assertEqual(self.session.extra, "b v")
        self.key("SDLK_BACKSPACE", repeat=True)
        self.assertEqual(self.session.extra, "b ")
        self.key("SDLK_BACKSPACE", mod=0x40)
        self.key("SDLK_v", mod=0x40)
        self.assertEqual(self.session.extra, "FDRIVE_SAMPLE=pasted")
        self.key("SDLK_RETURN", repeat=True)
        self.start.assert_not_called()
        self.key("SDLK_ESCAPE")  # 첫 Esc는 입력만 끝낸다.
        self.assertIsNotNone(self.session.pending_plan)
        self.key("SDLK_b")
        self.key("SDLK_RETURN")
        plan = self.start.call_args.args[0]
        self.assertEqual(plan.environment, (("FDRIVE_SAMPLE", "pasted"),))
        self.assertEqual(plan.command[-1], "--hardware-benchmark")
        # 같은 파일을 다시 열면 입력을 기억하고, 입력 중이 아닌 상태로 시작한다.
        self.session.drop((self.path,))
        self.assertEqual((self.session.extra, self.session.extra_focused), ("FDRIVE_SAMPLE=pasted", False))
        self.text("x")
        self.assertEqual(self.session.extra, "FDRIVE_SAMPLE=pasted")

    def test_bad_input_keeps_dialog_and_running_test(self):
        running = self.session.child = Mock()
        self.session.drop((self.path,))
        self.session.extra = "stray"
        self.key("SDLK_RETURN")
        self.assertIn("추가 옵션", self.session.error)
        self.assertIsNotNone(self.session.pending_plan)
        self.assertEqual(self.session.extra, "stray")
        self.start.assert_not_called()
        running.close.assert_not_called()
        self.session.extra = ""
        self.key("SDLK_RETURN")
        self.assertEqual(self.start.call_args.args[0].environment, ())
        self.assertIsNone(self.session.pending_plan)

    def test_combat_benchmark_without_instrumentation(self):
        launch = runpy.run_path(str(ROOT / "tests/combat_test_v1_5.py"))["launch_hardware_benchmark"]
        benchmark = SimpleNamespace(main=lambda: tuple(sys.argv[1:]), split_instrumentation=runpy.run_path(str(ROOT / "tests/hardware_profile_benchmark.py"))["split_instrumentation"])
        instrumented = {"--detail", "--memory-paths"}
        for extra, expected in (((), instrumented), (("--no-instrumentation",), set())):
            argv = ["combat", "--enemy-count", "1000", "--hardware-benchmark", *extra]
            with patch.object(sys, "argv", argv), patch.dict(sys.modules, hardware_profile_benchmark=benchmark):
                command = launch()
            self.assertEqual(expected, (instrumented | {"--no-gpu-timer"}) & set(command))
            self.assertNotIn("--no-instrumentation", command)
            self.assertNotIn("--hardware-benchmark", command)
            self.assertIn("--no-resource-limits", command)  # 계측 선택은 장면 기본값을 바꾸지 않는다.
        argv = ["combat", "--hardware-benchmark", "--no-instrumentation", "--detail"]
        with patch.object(sys, "argv", argv), patch.dict(sys.modules, hardware_profile_benchmark=benchmark), \
                self.assertRaises(SystemExit):
            launch()

    def test_tutorial_benchmark_routes_to_training_scene(self):
        launch = runpy.run_path(str(ROOT / "tests/tutorial_training_test.py"))["launch_hardware_benchmark"]
        benchmark = SimpleNamespace(main=lambda: tuple(sys.argv[1:]), split_instrumentation=runpy.run_path(str(ROOT / "tests/hardware_profile_benchmark.py"))["split_instrumentation"])
        options = ["--checkpoint", "training_02", "--hardware-benchmark", "--mute"]
        with patch.object(sys, "argv", ["tutorial"]), patch.dict(sys.modules, hardware_profile_benchmark=benchmark):
            self.assertEqual(launch(options), ("--scenario", "training", "--detail", "--memory-paths",
                                               "--checkpoint", "training_02", "--mute"))
            self.assertEqual(launch([*options, "--no-instrumentation"]),
                             ("--scenario", "training", "--checkpoint", "training_02", "--mute"))

    def test_click_focus_and_browser_ignores_key_repeat(self):
        self.session.drop((self.path,))
        plan = self.session.pending_plan
        x, y, width, height = preset_layout(1280, 720, 1)
        top = extra_field_top(y, plan)
        self.assertLess(top + 34, y + height - 18)
        click = dict(type=self.pico.SDL_MOUSEBUTTONDOWN, button=self.pico.SDL_BUTTON_LEFT)
        self.send(x=x + 200, y=top + 10, **click)
        self.assertTrue(self.session.extra_focused)
        self.send(x=x + 40, y=y + 20, **click)
        self.assertFalse(self.session.extra_focused)
        browser = Mock()
        repeated = SimpleNamespace(type=self.pico.SDL_KEYDOWN, key=self.pico.SDLK_RETURN, repeat=True)
        self.assertIsNone(handle_browser_event(browser, repeated, self.pico, 1280))
        browser.activate.assert_not_called()


if __name__ == "__main__":
    unittest.main()
