"""로제 스탠딩의 표시·분위기 판정과 대본의 분위기 지정을 창 없이 확인한다. 모델 파일은 쓰지 않는다."""

import json
import unittest
from pathlib import Path

from ferrial_drive.adv_scene import AdvBeat, AdvScene
from ferrial_drive.training_reactions import load_reactions
from ferrial_drive.ui.portrait_state import HIDE, PortraitConfig, PortraitState

ROOT = Path(__file__).resolve().parents[2]
TUTORIAL = ROOT / "docs" / "tutorial"
CONFIG = PortraitConfig.load(ROOT / "game" / "rose_portrait.json", ROOT)
POSES = json.loads((ROOT / "Tools" / "portrait_editor" / "rose_pose_values.json").read_text(encoding="utf-8"))
SCENES = ("scene_03", "scene_04", "scene_05", "scene_05_defeat", "scene_05_result", "scene_06")


def line(speaker="", portrait="", kind="dialogue"):
    return AdvBeat(kind, "대사", speaker=speaker, portrait=portrait)


class PortraitStateTests(unittest.TestCase):
    def test_instructor_line_shows_and_reply_keeps_the_mood(self):
        state = CONFIG.resolve((line("로제", "glare"), line("주인공")))
        self.assertEqual(state, PortraitState(True, "glare"))

    def test_title_card_offscreen_voice_and_hide_remove_the_portrait(self):
        for beat in (line(kind="title_card"), line("로제(멀리서)"), line(kind="narration", portrait=HIDE)):
            self.assertFalse(CONFIG.resolve((line("로제"), beat)).visible)

    def test_unknown_evidence_keeps_the_previous_state(self):
        previous = PortraitState(True, "smile")
        self.assertEqual(CONFIG.resolve((line("주인공"),), previous), previous)
        self.assertFalse(CONFIG.resolve((line("주인공"),)).visible)

    def test_unknown_mood_falls_back_to_default(self):
        self.assertEqual(CONFIG.resolve((line("로제", "missing"),)).mood, CONFIG.default_mood)

    def test_moods_refer_to_existing_poses(self):
        poses = {pose["id"] for pose in POSES["poses"]}
        for name, mood in CONFIG.moods.items():
            self.assertIn(mood["pose"], poses, name)

    def test_every_instructor_line_names_a_known_mood_in_both_languages(self):
        for name in SCENES:
            scene = AdvScene.load(TUTORIAL / f"{name}.json")
            korean, english = scene.scripts["ko"], scene.scripts["en"]
            self.assertEqual([beat.portrait for beat in korean], [beat.portrait for beat in english], name)
            for beat in (*korean, *english):
                if beat.portrait:
                    self.assertIn(beat.portrait, {*CONFIG.moods, HIDE}, name)
                if beat.speaker in CONFIG.speakers:
                    self.assertIn(beat.portrait, CONFIG.moods, f"{name}: {beat.text}")

    def test_reaction_lines_carry_moods(self):
        reactions = load_reactions(TUTORIAL / "scene_04_reactions.json", "ko")
        tiers = [tier for kind in reactions.kinds.values() for tier in (*kind.tiers, kind.game_over)]
        for tier in (*tiers, *reactions.praise_tiers, reactions.game_over):
            for speaker, text, mood in tier:
                if speaker in CONFIG.speakers:
                    self.assertIn(mood, CONFIG.moods, text)

    def test_comm_settings_and_compact_window_stay_above_the_dialogue_speaker(self):
        self.assertLessEqual(CONFIG.comm_speakers, CONFIG.speakers)
        layout = CONFIG.layouts["compact"]
        self.assertEqual(len(layout.face_anchor), 2)
        x, y, _, height = layout.rect_px
        # 화자 이름은 y 763부터 그린다. 통신창은 대화창 위에 두고 글자를 가리지 않는다.
        self.assertEqual(x, 200)
        self.assertLessEqual(y + height, 763)

    def test_offscreen_and_onscreen_range_of_scene_03(self):
        beats = AdvScene.load(TUTORIAL / "scene_03.json").scripts["ko"]
        visible = [CONFIG.resolve(beats[:index + 1]).visible for index in range(len(beats))]
        self.assertFalse(any(visible[:12]))
        self.assertTrue(all(visible[12:40]))
        self.assertFalse(visible[40])


if __name__ == "__main__":
    unittest.main()
