"""메시 동작 길이에 맞춘 공격 클립 재시간 조정을 검사한다."""

import unittest

from ferrial_drive.assets.sprites import SpriteClip, SpriteFrame
from ferrial_drive.combat.player_mesh_data import PlayerClipResource


def clip(frames, fps=30, duration_ms=None):
    return SpriteClip(fps, tuple(SpriteFrame((0, 0, 1, 1), (0, 0), duration_ms) for _ in range(frames)))


class PlayerClipRetimeTests(unittest.TestCase):
    def setUp(self):
        self.resource = PlayerClipResource({"combo_01/e": clip(15), "combo_01/s": clip(15),
                                            "combo_04/e": clip(4, duration_ms=50), "idle_loop/e": clip(30)})

    def test_named_motions_match_requested_seconds(self):
        result = self.resource.retimed({"combo_01": 0.75, "combo_04": 0.8})
        self.assertAlmostEqual(result.clips["combo_01/e"].duration_ms, 750)
        self.assertAlmostEqual(result.clips["combo_01/s"].duration_ms, 750)
        self.assertAlmostEqual(result.clips["combo_04/e"].duration_ms, 800)
        self.assertEqual(len(result.clips["combo_01/e"].frames), 15)

    def test_other_motions_are_unchanged_and_source_is_kept(self):
        result = self.resource.retimed({"combo_01": 0.75})
        self.assertIs(result.clips["idle_loop/e"], self.resource.clips["idle_loop/e"])
        self.assertAlmostEqual(self.resource.clips["combo_01/e"].duration_ms, 500)

    def test_non_positive_length_is_rejected(self):
        with self.assertRaises(ValueError):
            self.resource.retimed({"combo_01": 0})


if __name__ == "__main__":
    unittest.main()
