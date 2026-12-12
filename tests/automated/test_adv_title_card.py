"""ADV 제목 카드의 시간표와 장면 데이터를 검사한다."""

import json
import tempfile
import unittest
from pathlib import Path

from ferrial_drive.adv_scene import AdvScene
from ferrial_drive.audio.effects import SoundEffects
from ferrial_drive.ui.adv_title_card import EXIT_SECONDS, START_DELAY_SECONDS, TitleCard


TUTORIAL = Path(__file__).resolve().parents[2] / "game" / "scenes"
TEXT = "몇 주 후\n루비아 공화국 국경 인근\n도시 벨란"


def visible_text(title):
    return "".join(glyph.character for glyph in title.glyphs() if glyph.opacity)


class AdvTitleCardTests(unittest.TestCase):
    def test_types_lines_in_order(self):
        title = TitleCard(TEXT)
        self.assertEqual(visible_text(title), "")
        title.advance(START_DELAY_SECONDS + 0.13)
        self.assertEqual(visible_text(title), "몇 ")
        self.assertEqual(title.cursor(), (0, 2))
        title.advance(title.typed_seconds - title.elapsed_seconds - 0.01)
        self.assertFalse(title.typed)
        title.advance(0.02)
        self.assertTrue(title.typed)
        self.assertEqual(visible_text(title), TEXT.replace("\n", ""))

    def test_finish_typing_clears_highlight(self):
        title = TitleCard(TEXT)
        title.finish_typing()
        self.assertEqual(visible_text(title), TEXT.replace("\n", ""))
        self.assertFalse(any(glyph.hot for glyph in title.glyphs()))

    def test_exit_fades_upward_from_left(self):
        title = TitleCard(TEXT)
        title.start_exit()
        self.assertIsNone(title.cursor())
        title.advance(EXIT_SECONDS / 2)
        body = [glyph for glyph in title.glyphs() if glyph.line == 1]
        opacities = [glyph.opacity for glyph in body]
        self.assertEqual(opacities, sorted(opacities))
        self.assertLess(opacities[0], opacities[-1])
        self.assertLess(body[0].offset_y, body[-1].offset_y)
        self.assertFalse(title.gone)
        title.advance(EXIT_SECONDS)
        self.assertTrue(title.gone)
        self.assertEqual(visible_text(title), "")

    def test_second_exit_request_keeps_progress(self):
        title = TitleCard(TEXT)
        title.start_exit()
        title.advance(0.2)
        title.start_exit()
        self.assertEqual(title.exit_seconds, 0.2)

    def test_campaign_scenes_open_with_location_in_both_languages(self):
        for number, line_count in ((1, 3), (2, 2), (3, 2), (4, 2), (6, 2)):
            scene = AdvScene.load(TUTORIAL / f"scene_0{number}.json")
            for beats in scene.scripts.values():
                self.assertEqual((beats[0].kind, len(beats[0].text.split("\n"))),
                                 ("title_card", line_count), scene.scene_id)

    def test_title_cards_match_between_languages(self):
        # SCENE 04는 기초 훈련(장소·TRAINING 01~03)과 종합 평가(종합 모의전·SIMULATION START)를 함께 담는다.
        expected = {"00": [9], "01": [0], "02": [0], "03": [0], "04": [0, 10, 24, 45, 89, 113],
                    "05_result": [], "06": [0, 27, 28]}
        for number, positions in expected.items():
            scene = AdvScene.load(TUTORIAL / f"scene_{number}.json")
            for language, beats in scene.scripts.items():
                found = [index for index, beat in enumerate(beats) if beat.kind == "title_card"]
                self.assertEqual(found, positions, (number, language))

    def test_typed_count_skips_spaces(self):
        title = TitleCard(TEXT)
        self.assertEqual(title.typed_count, 0)
        title.advance(START_DELAY_SECONDS + 0.13)
        self.assertEqual(title.typed_count, 1)
        title.finish_typing()
        self.assertEqual(title.typed_count, sum(not ch.isspace() for ch in TEXT))

    def test_typewriter_bank_plays_recorded_sample(self):
        root = Path(__file__).resolve().parents[2]
        directory = root / "data" / "source" / "audio" / "sources" / "mechanical"
        if not (directory / "typewriter.wav").is_file():
            self.skipTest("typewriter.wav 원본이 없다.")
        effects = SoundEffects(root / "game" / "adv_sound_bank.json", directory, offline=True,
                               warn_missing_files=False)
        try:
            if effects.disabled_reason:
                self.skipTest(effects.disabled_reason)
            self.assertTrue(effects.play("title_card_key"))
            self.assertTrue(effects.play("title_card_key"))
            self.assertTrue(any(effects.mixer.render(2048)))
        finally:
            effects.close()

    def test_rejects_empty_title_card_line(self):
        document = {"id": "probe", "revision": 1,
                    "scripts": {"ko": [{"kind": "title_card", "text": "몇 주 후\n\n벨란"}]}}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "scene.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaises(ValueError):
                AdvScene.load(path)


if __name__ == "__main__":
    unittest.main()
