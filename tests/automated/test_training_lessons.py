"""조작 데모 수업, 키 배정표, 연습 카드를 피하는 방향 표시의 검사."""

import unittest
from pathlib import Path
from types import SimpleNamespace

from ferrial_drive.combat.key_bindings import KeyBindings
from ferrial_drive.level.training_lessons import CONFIRM_DELAY_SECONDS, LessonBoard, load_lessons
from ferrial_drive.ui.course_marker import edge_anchor
from ferrial_drive.ui.lesson_popup import LessonClip, load_clip

MAP = Path(__file__).resolve().parents[2] / "game/tutorial_map.json"


class KeyBindingTests(unittest.TestCase):
    def test_input_and_hints_read_the_same_table(self):
        bindings = KeyBindings({"move_up": ("SDLK_UP",), "boost": ("SDLK_LCTRL",)})
        pico = SimpleNamespace(SDLK_UP=1, SDLK_LCTRL=2, SDLK_w=3)
        self.assertEqual(bindings.action(pico, 1), "move_up")
        self.assertEqual(bindings.action(pico, 2), "boost")
        self.assertIsNone(bindings.action(pico, 3))
        self.assertEqual(bindings.labels("move"), ("↑", "A", "S", "D"))
        self.assertEqual(KeyBindings().labels("boost"), ("Space",))
        self.assertEqual(KeyBindings().labels("attack"), ("LMB",))

    def test_one_key_cannot_serve_two_actions(self):
        with self.assertRaises(ValueError):
            KeyBindings({"boost": ("SDLK_q",)})


class LessonBoardTests(unittest.TestCase):
    def setUp(self):
        self.board = LessonBoard(load_lessons(MAP, "ko"))

    def confirm(self):
        self.board.update(CONFIRM_DELAY_SECONDS)
        return self.board.confirm()

    def test_pages_then_card_until_every_action_is_done(self):
        self.board.open_objective("dash")
        self.assertEqual(self.board.modal.lesson_id, "dash")
        self.assertFalse(self.board.confirm())  # 지시를 넘기던 클릭으로는 닫히지 않는다.
        self.assertTrue(self.confirm())
        self.assertEqual(self.board.modal.lesson_id, "boost")
        self.assertIsNone(self.board.card("dash", set()))
        self.assertTrue(self.confirm())
        self.assertIsNone(self.board.modal)
        self.assertEqual(self.board.card("dash", set()).lesson_id, "dash")
        self.assertEqual(self.board.card("dash", {"move", "dash"}).lesson_id, "boost")
        self.assertIsNone(self.board.card("dash", {"move", "dash", "boost"}))
        self.board.open_objective("dash")
        self.assertIsNone(self.board.modal)  # 본 수업은 다시 띄우지 않는다.
        self.assertTrue(self.board.reopen("dash", set()))
        self.assertEqual(self.board.modal.lesson_id, "dash")

    def test_objective_without_lessons_shows_nothing(self):
        self.board.open_objective("arena_entry")
        self.assertIsNone(self.board.modal)
        self.assertIsNone(self.board.card("arena_entry", set()))

    def test_overdrive_lesson_leaves_no_practice_card(self):
        self.board.open_objective("wave_assault")
        self.assertEqual(self.board.modal.lesson_id, "overdrive")
        self.assertTrue(self.confirm())
        self.assertIsNone(self.board.card("wave_assault", set()))

    def test_assault_is_taught_before_the_break_and_its_card_carries_over(self):
        self.board.open_objective("break")
        self.assertEqual(self.board.modal.lesson_id, "assault")
        self.assertTrue(self.confirm())
        self.assertEqual(self.board.card("break", set()).lesson_id, "assault")
        # Break 순간에는 팝업 없이 연습 카드만 다음 목표로 이어진다.
        self.board.follow("break_assault")
        self.assertIsNone(self.board.modal)
        self.assertEqual(self.board.card("break_assault", set()).lesson_id, "assault")
        self.assertIsNone(self.board.card("break_assault", {"assault"}))

    def test_follow_leaves_unseen_lessons_for_the_popup(self):
        self.board.open_objective("move_marker")
        self.assertTrue(self.confirm())
        self.board.follow("dash")
        self.assertEqual(self.board.objective, "move_marker")
        self.board.open_objective("dash")
        self.assertEqual(self.board.modal.lesson_id, "dash")

    def test_each_new_control_has_a_demo_lesson(self):
        expected = {"move_marker": ("move", {"move"}), "melee_targets": ("melee", {"swap", "melee"}),
                    "guard_block": ("guard", {"guard"}), "counter": ("counter", {"counter"}),
                    "break": ("assault", {"assault"}), "break_assault": ("assault", {"assault"}), "wave_assault": ("overdrive", {"overdrive"})}
        for objective, (lesson_id, practices) in expected.items():
            (lesson,) = self.board.lessons[objective]
            self.assertEqual(lesson.lesson_id, lesson_id)
            self.assertEqual(lesson.clip, lesson_id)
            self.assertEqual({row.practice for row in lesson.rows}, practices)

    def test_descriptions_use_polite_sentences(self):
        for lessons in self.board.lessons.values():
            for lesson in lessons:
                self.assertTrue(lesson.description.endswith("니다."), lesson.description)


class LessonClipTests(unittest.TestCase):
    def test_frames_loop_over_the_grid(self):
        clip = LessonClip(Path("x.jpg"), 8, 640, 360, 15.0, tuple(frozenset() for _ in range(20)))
        self.assertEqual(clip.frame(0), 0)
        self.assertEqual(clip.frame(20 / 15 + 0.01), 0)
        source = clip.source(9)
        self.assertEqual((source.x, source.y, source.width, source.height), (640, 360, 640, 360))
        crop = clip.source(0, 0.5)
        self.assertEqual((crop.x, crop.y, crop.width, crop.height), (160, 90, 320, 180))

    def test_missing_clip_is_optional(self):
        self.assertIsNone(load_clip(MAP.parent, "no_such_clip"))


class CardKeepOutTests(unittest.TestCase):
    def test_edge_marker_moves_below_or_left_of_the_card(self):
        card = (1480, 440)
        self.assertGreater(edge_anchor((3000, 100), 1920, 1080, keep_out_right=card)[1], 440)
        self.assertLess(edge_anchor((1800, -900), 1920, 1080, keep_out_right=card)[0], 1480)


if __name__ == "__main__":
    unittest.main()
