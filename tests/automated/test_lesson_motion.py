"""조작 데모 팝업 등장·퇴장 진행의 검사."""

import unittest
from types import SimpleNamespace

from ferrial_drive.ui.lesson_motion import (ENTER_ALPHA_SECONDS, ENTER_MOVE_SECONDS, EXIT_ALPHA_SECONDS,
                                            EXIT_MOVE_SECONDS, FULL, LessonMotion, LessonShot, Reveal)


def shot(name="a", seconds=0.0):
    return LessonShot(SimpleNamespace(lesson_id=name), None, seconds)


class RevealTests(unittest.TestCase):
    def test_enter_starts_hidden_and_offset_then_settles(self):
        alpha, dx, dy = Reveal(0.0).part(0.0, "down")
        self.assertEqual((alpha, dx, dy), (0.0, 0.0, -24.0))
        alpha, dx, dy = Reveal(ENTER_MOVE_SECONDS).part(0.0, "down")
        self.assertEqual((alpha, dx, dy), (1.0, 0.0, 0.0))
        self.assertEqual(FULL.part(0.5, "left"), (1.0, 0.0, 0.0))

    def test_delay_holds_an_element_back(self):
        early = Reveal(0.1).part(0.3, "right")
        self.assertEqual((early[0], early[1]), (0.0, 48.0))
        late = Reveal(0.3 + ENTER_ALPHA_SECONDS).part(0.3, "right")
        self.assertEqual(late[0], 1.0)

    def test_exit_ignores_delay_and_moves_the_other_way(self):
        alpha, dx, dy = Reveal(5.0, 0.0).part(0.47, "down")
        self.assertEqual((alpha, dx, dy), (1.0, 0.0, 0.0))
        alpha, dx, dy = Reveal(5.0, EXIT_MOVE_SECONDS).part(0.47, "down")
        self.assertEqual((alpha, dy), (0.0, -12.0))

    def test_unsided_part_only_fades(self):
        self.assertEqual(Reveal(0.0).part(0.0, None)[1:], (0.0, 0.0))


class LessonMotionTests(unittest.TestCase):
    def test_modal_enters_then_exits_with_the_last_shot(self):
        motion = LessonMotion()
        motion.update(0.1, shot("a", 1.0), None)
        motion.update(0.1, shot("a", 2.0), None)
        self.assertAlmostEqual(motion.modal.reveal.time_seconds, 0.2)
        motion.update(0.05, None, None)
        self.assertTrue(motion.modal.visible)
        self.assertEqual(motion.modal.shot.seconds, 2.0)  # 나가는 동안 마지막 장면을 그대로 그린다.
        motion.update(EXIT_ALPHA_SECONDS, None, None)
        self.assertFalse(motion.modal.visible)

    def test_card_waits_until_the_modal_has_left(self):
        motion = LessonMotion()
        motion.update(0.1, shot("m"), None)
        motion.update(0.0, None, shot("c"))
        self.assertFalse(motion.card.visible)
        motion.update(0.05, None, shot("c"))
        self.assertFalse(motion.card.visible)
        motion.update(EXIT_ALPHA_SECONDS, None, shot("c"))
        self.assertFalse(motion.modal.visible)
        motion.update(0.0, None, shot("c"))
        self.assertTrue(motion.card.visible)
        self.assertEqual(motion.card.reveal.time_seconds, 0.0)

    def test_reopening_the_modal_sends_the_card_out(self):
        motion = LessonMotion()
        motion.update(1.0, None, shot("c"))
        self.assertTrue(motion.card.visible)
        motion.update(0.05, shot("c"), shot("c"))
        self.assertIsNotNone(motion.card.leaving_seconds)

    def test_a_new_lesson_restarts_the_enter_clock(self):
        motion = LessonMotion()
        motion.update(1.0, shot("a"), None)
        motion.update(0.1, shot("b"), None)
        self.assertAlmostEqual(motion.modal.reveal.time_seconds, 0.1)

    def test_reset_hides_both_layers(self):
        motion = LessonMotion()
        motion.update(1.0, shot("a"), None)
        motion.reset()
        self.assertFalse(motion.modal.visible or motion.card.visible)

    def test_negative_or_non_finite_time_is_rejected(self):
        for seconds in (-0.1, float("inf"), float("nan")):
            with self.assertRaises(ValueError):
                LessonMotion().update(seconds, None, None)


if __name__ == "__main__":
    unittest.main()
