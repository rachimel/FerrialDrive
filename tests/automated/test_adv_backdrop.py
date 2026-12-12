"""ADV 정적 배경의 표시 구간을 검사한다."""

import unittest
from pathlib import Path

from ferrial_drive.adv_scene import AdvBackdrop, AdvScene


TUTORIAL = Path(__file__).resolve().parents[2] / "game" / "scenes"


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
        third = AdvScene.load(TUTORIAL / "scene_03.json")
        sixth = AdvScene.load(TUTORIAL / "scene_06.json").backdrop
        arts = [getattr(third.backdrop_at(p), "art", None) for p in (0, 6, 7, 26)]
        self.assertEqual(arts, ["bg09_training_corridor_v03.png", "bg09_training_corridor_v03.png",
                                "bg10_observation_room_v01.png", "bg10_observation_room_v01.png"])
        self.assertEqual((sixth.start_beat, sixth.end_beat), (0, None))

    def test_scene00_switches_street_state_at_title_card(self):
        scene = AdvScene.load(TUTORIAL / "scene_00.json")
        arts = [getattr(scene.backdrop_at(p), "art", None) for p in (3, 4, 8, 9, 17)]
        self.assertEqual(arts, [None, "scene00_street_a_v02.png", "scene00_street_a_v02.png",
                                "scene00_street_b_v02.png", "scene00_street_b_v02.png"])
        self.assertEqual(scene.backdrop.art, "scene00_street_a_v02.png")    # 첫 배경(배경 하나인 씬과 같은 뜻)
        self.assertEqual(scene.script("ko")[9].kind, "title_card")

    def test_scene02_switches_to_counter_at_first_dialogue(self):
        scene = AdvScene.load(TUTORIAL / "scene_02.json")
        arts = [getattr(scene.backdrop_at(p), "art", None) for p in (0, 1, 2, 15)]
        self.assertEqual(arts, ["scene02_recruit_wide_v07.png", "scene02_recruit_wide_v07.png",
                                "scene02_recruit_counter_v07.png", "scene02_recruit_counter_v07.png"])
        self.assertEqual(scene.script("ko")[2].kind, "dialogue")              # 담당관 첫 질문부터 창구 구도

    def test_single_backdrop_scene_uses_same_lookup(self):
        sixth = AdvScene.load(TUTORIAL / "scene_06.json")
        self.assertEqual(sixth.backdrop_at(0).art, sixth.backdrop.art)

    def test_backdrop_list_must_be_ordered_without_overlap(self):
        import json
        import tempfile
        base = json.loads((TUTORIAL / "scene_00.json").read_text(encoding="utf-8"))
        for rows in ([{"art": "b.png", "start_beat": 9}, {"art": "a.png", "start_beat": 4}],
                     [{"art": "a.png", "start_beat": 4, "end_beat": 10}, {"art": "b.png", "start_beat": 9}],
                     []):
            document = dict(base, backdrop=rows)
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "scene.json"
                path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
                with self.assertRaises(ValueError):
                    AdvScene.load(path)


if __name__ == "__main__":
    unittest.main()
