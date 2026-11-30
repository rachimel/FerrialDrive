"""ADV 정적 배경의 표시 구간을 검사한다."""

import unittest
from pathlib import Path

from ferrial_drive.adv_scene import AdvBackdrop, AdvScene


TUTORIAL = Path(__file__).resolve().parents[2] / "docs" / "tutorial"


class AdvBackdropTests(unittest.TestCase):
    def test_without_end_shows_until_scene_end(self):
        backdrop = AdvBackdrop("art.png", 5)
        self.assertEqual([backdrop.visible_at(p) for p in (4, 5, 999)], [False, True, True])

    def test_end_beat_is_exclusive(self):
        backdrop = AdvBackdrop("art.png", 0, 11)
        self.assertEqual([backdrop.visible_at(p) for p in (0, 10, 11)], [True, True, False])

    def test_end_must_follow_start(self):
        for end in (3, 2, "5", True):
            with self.assertRaises(ValueError):
                AdvBackdrop("art.png", 3, end)

    def test_campaign_scenes_load_corridor_ranges(self):
        third = AdvScene.load(TUTORIAL / "scene_03.json").backdrop
        sixth = AdvScene.load(TUTORIAL / "scene_06.json").backdrop
        self.assertEqual((third.start_beat, third.end_beat), (0, 11))
        self.assertEqual((sixth.start_beat, sixth.end_beat), (0, None))


if __name__ == "__main__":
    unittest.main()
