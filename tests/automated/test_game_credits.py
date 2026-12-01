"""타이틀 크레딧 문안과 롤 위치를 확인한다."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from game.credits import CREDITS_PATH, LINE_STYLES, CreditRoll, credit_lines

HEIGHT = 984


class CreditRollTests(unittest.TestCase):
    def setUp(self):
        self.roll = CreditRoll()

    def test_every_entry_and_language_is_listed(self):
        data = json.loads(CREDITS_PATH.read_text(encoding="utf-8"))
        for language in ("ko", "en"):
            texts = [text for _, text, _ in credit_lines(data, language)[0]]
            self.assertTrue(all(texts), language)
            for section in data["sections"]:
                for entry in section["entries"]:
                    self.assertTrue(any(entry["name"] in text for text in texts), entry["name"])
        self.assertIn("Atlas  |  Prismatic Tone", [text for _, text, _ in credit_lines(data, "ko")[0]])

    def test_lines_rise_from_the_bottom_and_loop(self):
        self.assertEqual(self.roll.visible_lines("ko", HEIGHT), [])
        self.roll.update(2)
        first = self.roll.visible_lines("ko", HEIGHT)
        self.assertEqual(first[0][0], "title")
        self.assertAlmostEqual(first[0][2], HEIGHT - 2 * self.roll.speed)
        _, total = self.roll.layout("ko")
        self.roll.offset_pixels += total + HEIGHT
        self.assertEqual(self.roll.visible_lines("ko", HEIGHT), [])

    def test_edges_fade_and_wheel_stops_at_start(self):
        self.roll.offset_pixels = HEIGHT
        for kind, _, top, opacity in self.roll.visible_lines("ko", HEIGHT):
            self.assertTrue(0 < opacity <= 1)
            self.assertTrue(-LINE_STYLES[kind][1] <= top <= HEIGHT)
        self.roll.scroll(-10_000)
        self.assertEqual(self.roll.offset_pixels, 0)

    def test_every_character_has_a_glyph_in_its_font(self):
        # 크레딧 글꼴(SUITE)에 없는 문자는 빈칸으로 그려진다. 예: em dash, Š
        import pico2d.pico2d as pico

        initialized = pico.TTF_WasInit()
        if not initialized:
            self.assertEqual(pico.TTF_Init(), 0)
        root = Path(__file__).resolve().parents[2]
        paths = {"Regular": root / "data/fonts/SUITE-otf/SUITE-Regular.otf",
                 "Bold": root / "data/fonts/SUITE-otf/SUITE-Bold.otf"}
        fonts = {name: pico.TTF_OpenFont(str(path).encode("utf-8"), 24) for name, path in paths.items()}
        try:
            self.assertTrue(all(fonts.values()))
            data = json.loads(CREDITS_PATH.read_text(encoding="utf-8"))
            for language in ("ko", "en"):
                for kind, text, _ in credit_lines(data, language)[0]:
                    font = fonts["Bold" if kind == "section" else "Regular"]
                    missing = {ch for ch in text if not ch.isspace() and not pico.TTF_GlyphIsProvided(font, ord(ch))}
                    self.assertFalse(missing, f"{text}: {sorted(missing)}")
        finally:
            for font in fonts.values():
                if font:
                    pico.TTF_CloseFont(font)
            if not initialized:
                pico.TTF_Quit()

    def test_invalid_data_is_rejected(self):
        data = json.loads(CREDITS_PATH.read_text(encoding="utf-8"))
        broken = [dict(data, scroll_pixels_per_second=0), dict(data, sections=[]),
                  dict(data, sections=[{"title": "x", "entries": [{"name": ""}]}])]
        with TemporaryDirectory() as folder:
            for index, value in enumerate(broken):
                path = Path(folder) / f"{index}.json"
                path.write_text(json.dumps(value), encoding="utf-8")
                with self.subTest(index=index), self.assertRaises(ValueError):
                    CreditRoll(path)


if __name__ == "__main__":
    unittest.main()
