"""교전 중 마우스 가두기 조건과 SDL 호출 검사."""

from types import SimpleNamespace
import unittest

from ferrial_drive.combat.movement_application import MovementApplication
from game.application import GameApplication


def make_program(cls=MovementApplication):
    program = cls.__new__(cls)
    program.script, program.preview_hidden = (), False
    program.preview_control_path = program.stream_paths = None
    program.paused = False
    program.hud = SimpleNamespace(blocking=False)
    calls = []
    program.pico = SimpleNamespace(window="window", SDL_TRUE=1, SDL_FALSE=0, SDL_ENABLE="show", SDL_DISABLE="hide",
                                   SDL_SetWindowGrab=lambda window, grabbed: calls.append(grabbed),
                                   SDL_ShowCursor=calls.append)
    return program, calls


class MouseCaptureTest(unittest.TestCase):
    def test_grabs_once_and_releases_on_pause(self):
        program, calls = make_program()
        program.after_present()
        program.after_present()
        program.paused = True
        program.after_present()
        self.assertEqual(calls, [1, "hide", 0, "show"])

    def test_keeps_cursor_without_hud(self):
        program, calls = make_program()
        program.hud = None
        program.encounter_finished = lambda: False
        program.after_present()
        self.assertEqual(calls, [1, "show"])

    def test_released_while_hud_blocks_or_input_is_automated(self):
        for name, value in (("hud", SimpleNamespace(blocking=True)), ("script", ({"frame": 1},)),
                            ("preview_hidden", True), ("stream_paths", ("frame", "control"))):
            program, _ = make_program()
            setattr(program, name, value)
            self.assertFalse(program.wants_mouse_capture(), name)

    def test_game_releases_outside_encounter(self):
        program, _ = make_program(GameApplication)
        program.adv = program.new_game_started_at = None
        program.encounter_view = object()
        program.encounter = SimpleNamespace(result="running")
        self.assertTrue(program.wants_mouse_capture())
        program.encounter.result = "victory"
        self.assertFalse(program.wants_mouse_capture())
        program.encounter.result = "running"
        for name, value in (("adv", object()), ("encounter_view", None), ("new_game_started_at", 1.0)):
            previous = getattr(program, name)
            setattr(program, name, value)
            self.assertFalse(program.wants_mouse_capture(), name)
            setattr(program, name, previous)


if __name__ == "__main__":
    unittest.main()
