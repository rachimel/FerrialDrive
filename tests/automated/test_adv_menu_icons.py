"""ADV 하단 메뉴의 아이콘 대응, 원본 픽셀, 버튼 영역을 확인한다."""

from types import SimpleNamespace
import unittest

from ferrial_drive.ui.adv_application import AdvApplication
from ferrial_drive.ui.adv_menu_icons import (
    ICON_LABEL_PIXELS, ICON_ONLY_PIXELS, ICON_SHAPES, ICON_TEXTURE_SCALE, icon_pixels,
)


def menu_buttons(language):
    app = AdvApplication(language, mute=True)
    app.playback = SimpleNamespace(language=language, current=object())
    app.menu_progress = 1.0
    return app._buttons()


class AdvMenuIconTests(unittest.TestCase):
    def test_every_menu_button_has_an_icon_and_keeps_its_click_area(self):
        for language, settings_label in (("ko", "설정"), ("en", "Settings")):
            buttons = menu_buttons(language)
            self.assertEqual([button.action for button in buttons], list(ICON_SHAPES))
            self.assertEqual({(button.rect.width, button.rect.height) for button in buttons}, {(140, 38)})
            self.assertEqual(buttons[-1].label, settings_label)

    def test_icons_are_distinct_white_masks_inside_their_texture(self):
        for size in (ICON_LABEL_PIXELS, ICON_ONLY_PIXELS):
            side = size * ICON_TEXTURE_SCALE
            masks = set()
            for action in ICON_SHAPES:
                pixels = icon_pixels(action, side)
                self.assertEqual(len(pixels), side * side * 4)
                self.assertEqual(set(pixels[0::4]) | set(pixels[1::4]) | set(pixels[2::4]), {255})
                alpha = pixels[3::4]
                self.assertEqual(max(alpha), 255, action)
                # 가장자리 한 줄을 비워 선형 보간에서 도형이 잘리지 않게 한다.
                edges = alpha[:side] + alpha[-side:] + alpha[0::side] + alpha[side - 1::side]
                self.assertEqual(max(edges), 0, action)
                masks.add(alpha)
            self.assertEqual(len(masks), len(ICON_SHAPES))


if __name__ == "__main__":
    unittest.main()
