"""시나리오 선택의 비실행 판별·취소 보존·인자 전달·시작 전 재검사를 확인한다."""

import json
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "Tools"))

from unit_test_runner.browser import FileBrowser
from unit_test_runner.gui import (
    DropSession, PRESET_OPTIONS_OFFSET, PRESET_ROW_HEIGHT, PRESET_ROW_TOP, handle_preset_event, preset_layout,
)
from unit_test_runner.processes import prepare_test, run_file


PRESETS = (
    {"id": "combat", "label": "Combat", "args": ["--scenario", "combat", "--detail"]},
    {"id": "movement", "label": "Movement", "args": ["--scenario", "sword", "--detail"]},
)


class PresetTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="runner-presets-")
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.path = self.directory / "scenario.py"
        self.source = 'UNIT_TEST_ENTRYPOINT = "standalone"\nUNIT_TEST_PRESETS = ' + repr(PRESETS) + "\n"
        self.path.write_text(self.source + 'raise RuntimeError("부모 실행 금지")\n', encoding="utf-8")
        keys = ("SDL_KEYDOWN", "SDL_MOUSEBUTTONDOWN", "SDL_BUTTON_LEFT", "SDLK_ESCAPE",
                "SDLK_UP", "SDLK_DOWN", "SDLK_RETURN", "SDLK_KP_ENTER", "SDLK_SPACE", "SDLK_b",
                "SDL_TEXTINPUT", "SDLK_TAB", "SDLK_BACKSPACE", "SDLK_v", "KMOD_CTRL")
        self.pico = SimpleNamespace(**{name: index for index, name in enumerate(keys)})

    def test_prepare_and_browser_read_choices_without_executing_source(self):
        plan = prepare_test(self.path, preset="movement")
        self.assertEqual(plan.command[-3:], ("--scenario", "sword", "--detail"))
        self.assertEqual([item.preset_id for item in plan.presets], ["combat", "movement"])
        browser = FileBrowser(self.directory)
        self.assertTrue(next(entry for entry in browser.entries if entry.path == self.path).runnable)

    def test_invalid_or_dynamic_metadata_is_disabled_consistently(self):
        for metadata in ("make_choices()", "[]", "[{'id': 'a'}]", repr((PRESETS[0], PRESETS[0])),
                         "[{'id':'a','label':'A','args':[123]}]",
                         "[{'id':'a','label':'A','args':[],'cli_only':1}]"):
            self.path.write_text('UNIT_TEST_ENTRYPOINT="standalone"\nUNIT_TEST_PRESETS=' + metadata, encoding="utf-8")
            with self.subTest(metadata=metadata), self.assertRaises(ValueError):
                prepare_test(self.path)
            browser = FileBrowser(self.directory)
            self.assertFalse(next(entry for entry in browser.entries if entry.path == self.path).runnable)

    def session(self):
        previous = Mock()
        start = Mock(return_value=Mock())
        session = DropSession(start=start)
        session.child = previous
        return session, previous, start

    def key(self, session, key):
        return handle_preset_event(session, SimpleNamespace(type=self.pico.SDL_KEYDOWN, key=key),
                                   self.pico, 1280, 720)

    def test_open_and_cancel_preserve_active_child(self):
        session, previous, start = self.session()
        session.drop((self.path,))
        self.assertIsNotNone(session.pending_plan)
        previous.close.assert_not_called()
        start.assert_not_called()
        self.assertTrue(self.key(session, self.pico.SDLK_ESCAPE))
        self.assertIsNone(session.pending_plan)
        self.assertIs(session.child, previous)
        previous.close.assert_not_called()

    def test_keyboard_selection_passes_only_selected_arguments(self):
        session, previous, start = self.session()
        session.drop((self.path,))
        self.key(session, self.pico.SDLK_DOWN)
        self.key(session, self.pico.SDLK_RETURN)
        previous.close.assert_called_once()
        self.assertEqual(start.call_args.args[0].command[-3:], ("--scenario", "sword", "--detail"))
        self.assertIsNone(session.pending_plan)

    def test_mouse_selection_uses_same_launch_path(self):
        session, previous, start = self.session()
        session.drop((self.path,))
        x, y, _, _ = preset_layout(1280, 720, 2)
        event = SimpleNamespace(type=self.pico.SDL_MOUSEBUTTONDOWN, button=self.pico.SDL_BUTTON_LEFT,
                                x=x + 40, y=y + 76 + 44 + 20)
        self.assertTrue(handle_preset_event(session, event, self.pico, 1280, 720))
        self.assertEqual(start.call_args.args[0].command[-3:], ("--scenario", "sword", "--detail"))

    def test_source_changed_during_selection_is_rechecked_before_replacement(self):
        session, previous, start = self.session()
        session.drop((self.path,))
        self.path.write_text('UNIT_TEST_ENTRYPOINT="standalone"\n', encoding="utf-8")
        with patch("unit_test_runner.gui.traceback.print_exc"):
            session.launch_selected()
        self.assertIn("실행 옵션이 없다", session.error)
        previous.close.assert_not_called()
        start.assert_not_called()

    def test_mute_checkbox_is_per_launch_and_passes_the_flag_to_the_child(self):
        self.path.write_text(self.source + "UNIT_TEST_SUPPORTS_MUTE = True\n", encoding="utf-8")
        session, previous, start = self.session()
        session.drop((self.path,))
        self.assertFalse(session.muted)
        x, y, _, _ = preset_layout(1280, 720, len(PRESETS))
        event = SimpleNamespace(type=self.pico.SDL_MOUSEBUTTONDOWN, button=self.pico.SDL_BUTTON_LEFT,
                                x=x + 34, y=y + PRESET_ROW_TOP + len(PRESETS) * PRESET_ROW_HEIGHT
                                + PRESET_OPTIONS_OFFSET + 15)
        self.assertTrue(handle_preset_event(session, event, self.pico, 1280, 720))
        previous.close.assert_not_called()
        start.assert_not_called()
        self.key(session, self.pico.SDLK_DOWN)
        self.key(session, self.pico.SDLK_RETURN)
        self.assertEqual(start.call_args.args[0].command[-4:], ("--scenario", "sword", "--detail", "--mute"))
        session.drop((self.path,))
        self.key(session, self.pico.SDLK_RETURN)
        self.assertNotIn("--mute", start.call_args.args[0].command)

    def test_mute_only_dialog_and_changed_capability(self):
        source = 'UNIT_TEST_ENTRYPOINT = "standalone"\n'
        self.path.write_text(source + "UNIT_TEST_SUPPORTS_MUTE = True\n", encoding="utf-8")
        session, previous, start = self.session()
        session.drop((self.path,))
        self.key(session, self.pico.SDLK_SPACE)
        self.path.write_text(source, encoding="utf-8")
        with patch("unit_test_runner.gui.traceback.print_exc"):
            self.key(session, self.pico.SDLK_RETURN)
        self.assertIn("무음 옵션을 지원하지 않는다", session.error)
        previous.close.assert_not_called()
        start.assert_not_called()

    def test_actual_child_receives_preset_and_frame_limit(self):
        self.path.write_text(self.source + 'import json, sys\nfrom pathlib import Path\n'
                             'Path(__file__).with_suffix(".json").write_text(json.dumps(sys.argv[1:]))\n', encoding="utf-8")
        self.assertEqual(run_file(self.path, frame_limit=3, preset="combat"), 0)
        self.assertEqual(json.loads(self.path.with_suffix(".json").read_text()),
                         ["--scenario", "combat", "--detail", "--frames", "3"])

    def test_benchmark_choices_are_interactive_and_unlimited(self):
        for preset in ("combat", "movement", "combat_native", "mesh_full_180", "combat_180"):
            plan = prepare_test(ROOT / "tests/hardware_profile_benchmark.py", preset=preset)
            self.assertNotIn("--auto", plan.command)
            self.assertNotIn("--frames", plan.command)
            self.assertIn("--detail", plan.command)

    def test_benchmark_dialog_shows_180_and_1000(self):
        path = ROOT / "tests/combat_test_v1_5.py"
        session, previous, start = self.session()
        session.drop((path,))
        self.assertEqual([preset.preset_id for preset in session.pending_plan.presets],
                         ["standard", "combat_180", "combat_500", "crowd_1000"])
        self.assertTrue(session.pending_plan.supports_hardware_benchmark)
        self.key(session, self.pico.SDLK_DOWN)
        self.key(session, self.pico.SDLK_b)
        self.key(session, self.pico.SDLK_RETURN)
        previous.close.assert_called_once()
        command = start.call_args.args[0].command
        self.assertEqual(command[5:], prepare_test(path, preset="combat_180", hardware_benchmark=True).command[5:])
        self.assertIn("--hardware-benchmark", command)
        self.assertNotIn("--hardware-benchmark", prepare_test(path, preset="combat_180").command)
        browser = FileBrowser(ROOT / "tests")
        self.assertNotIn(ROOT / "tests/hardware_profile_benchmark.py", [entry.path for entry in browser.entries])

    def test_combat_benchmark_checkbox_keeps_mute_independent(self):
        path = ROOT / "tests/combat_test_v1_5.py"
        session, _, start = self.session()
        session.drop((path,))
        x, y, _, _ = preset_layout(1280, 720, 4)
        options_y = y + PRESET_ROW_TOP + 4 * PRESET_ROW_HEIGHT + PRESET_OPTIONS_OFFSET + 15
        event = lambda px: SimpleNamespace(type=self.pico.SDL_MOUSEBUTTONDOWN,
                                           button=self.pico.SDL_BUTTON_LEFT, x=px, y=options_y)
        handle_preset_event(session, event(x + 190), self.pico, 1280, 720)
        self.assertTrue(session.hardware_benchmark)
        self.assertFalse(session.muted)
        handle_preset_event(session, event(x + 34), self.pico, 1280, 720)
        self.assertTrue(session.muted)
        self.key(session, self.pico.SDLK_RETURN)
        command = start.call_args.args[0].command
        self.assertIn("--hardware-benchmark", command)
        self.assertIn("--mute", command)
        session.drop((path,))
        self.assertFalse(session.hardware_benchmark)
        self.assertFalse(session.muted)

    def test_tutorial_dialog_offers_benchmark_for_each_start(self):
        path = ROOT / "tests/tutorial_training_test.py"
        plan = prepare_test(path, preset="training_03", hardware_benchmark=True)
        self.assertTrue(plan.supports_hardware_benchmark)
        self.assertEqual(plan.command[-3:], ("--checkpoint", "training_03", "--hardware-benchmark"))

    def test_combat_benchmark_flag_routes_each_count(self):
        path = ROOT / "tests/combat_test_v1_5.py"
        launch = runpy.run_path(str(path))["launch_hardware_benchmark"]
        benchmark = SimpleNamespace(main=lambda: tuple(sys.argv), split_instrumentation=runpy.run_path(str(ROOT / "tests/hardware_profile_benchmark.py"))["split_instrumentation"])
        for count, expected in ((None, ()), ("180", ("--quality", "medium", "--upscale-aa", "off")),
                                ("1000", ("--no-resource-limits", "--gpu-profile", "none"))):
            options = ["--hardware-benchmark", "--mute"]
            if count is not None:
                options.extend(("--enemy-count", count))
            with self.subTest(count=count), patch.dict(sys.modules, {"hardware_profile_benchmark": benchmark}), \
                    patch.object(sys, "argv", [str(path), *options]):
                command = launch()
            self.assertEqual(command[1:5], ("--scenario", "combat", "--detail", "--memory-paths"))
            self.assertIn("--mute", command)
            for value in expected:
                self.assertIn(value, command)

    def test_crowd_presets_launch_the_same_formation_with_optional_mute(self):
        for name in ("combat_test_v1_5.py", "hardware_profile_benchmark.py"):
            with self.subTest(name=name):
                path = ROOT / "tests" / name
                plan = prepare_test(path, preset="crowd_1000")
                self.assertTrue(plan.supports_mute)
                self.assertNotIn("--mute", plan.command)
                command = prepare_test(path, preset="crowd_1000", mute=True).command
                self.assertEqual(command[command.index("--enemy-count") + 1], "1000")
                self.assertEqual(command[command.index("--enemy-spacing-m") + 1], "24")
                self.assertIn("--mute", command)
                self.assertNotIn("--auto", command)
                self.assertEqual(command[command.index("--player-hp") + 1], "100000")

    def test_combat_1000_preset_starts_with_high_hp(self):
        path = ROOT / "tests/combat_test_v1_5.py"
        plan = prepare_test(path, preset="crowd_1000")
        self.assertEqual([preset.preset_id for preset in plan.presets],
                         ["standard", "combat_180", "combat_500", "crowd_1000"])
        self.assertEqual(plan.command[plan.command.index("--player-hp") + 1], "100000")

    def test_sword_balance_preset_keeps_csv_and_mute(self):
        path = ROOT / "tests/sword_movement_test.py"
        command = prepare_test(path, preset="balance").command
        self.assertIn("--balance-csv", command)
        self.assertNotIn("--mute", command)
        self.assertEqual(prepare_test(path, preset="balance", mute=True).command[-2:], ("--balance-csv", "--mute"))


if __name__ == "__main__":
    unittest.main()
