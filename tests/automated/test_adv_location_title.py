"""ADV 장소 자막의 시간표와 장면 데이터를 검사한다."""

import json
import tempfile
import unittest
from pathlib import Path

from ferrial_drive.adv_scene import AdvScene
from ferrial_drive.ui.adv_location_title import EXIT_SECONDS, START_DELAY_SECONDS, LocationTitle


TUTORIAL = Path(__file__).resolve().parents[2] / "docs" / "tutorial"
TEXT = "몇 주 후\n루비아 공화국 국경 인근\n도시 벨란"


def visible_text(title):
    return "".join(glyph.character for glyph in title.glyphs() if glyph.opacity)


class AdvLocationTitleTests(unittest.TestCase):
    def test_types_lines_in_order(self):
        title = LocationTitle(TEXT)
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
        title = LocationTitle(TEXT)
        title.finish_typing()
        self.assertEqual(visible_text(title), TEXT.replace("\n", ""))
        self.assertFalse(any(glyph.hot for glyph in title.glyphs()))

    def test_exit_fades_upward_from_left(self):
        title = LocationTitle(TEXT)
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
        title = LocationTitle(TEXT)
        title.start_exit()
        title.advance(0.2)
        title.start_exit()
        self.assertEqual(title.exit_seconds, 0.2)

    def test_campaign_scenes_open_with_location_in_both_languages(self):
        for number, line_count in ((1, 3), (2, 2), (3, 2), (4, 2), (6, 2)):
            scene = AdvScene.load(TUTORIAL / f"scene_0{number}.json")
            for beats in scene.scripts.values():
                self.assertEqual((beats[0].kind, len(beats[0].text.split("\n"))),
                                 ("location", line_count), scene.scene_id)

    def test_rejects_empty_location_line(self):
        document = {"id": "probe", "revision": 1,
                    "scripts": {"ko": [{"kind": "location", "text": "몇 주 후\n\n벨란"}]}}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "scene.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaises(ValueError):
                AdvScene.load(path)


if __name__ == "__main__":
    unittest.main()
