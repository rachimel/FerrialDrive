"""로딩화면의 글자·이미지를 CPU에서 RGBA로 굽는다. 렌더 스레드를 시작하기 전과 진행 알림 때 메인 스레드가 호출한다."""

from math import ceil
from pathlib import Path
from random import Random

from PIL import Image, ImageDraw, ImageFont

from .scene import LOGO_WIDTH, MECH_HEIGHT, MECH_WIDTH, TIP_WIDTH, Sprite, Tip


PADDING = 2


class Baker:
    """`pixels[key] = (폭, 높이, RGBA bytes)`를 채우고 논리 좌표 Sprite를 돌려준다."""

    def __init__(self, settings, base_directory, scale):
        self.settings, self.base, self.scale = settings, Path(base_directory), scale
        self.pixels = {}
        self.fonts = {}

    def path(self, value):
        return (self.base / value).resolve()

    def font(self, role, size):
        key = role, size
        if key not in self.fonts:
            self.fonts[key] = ImageFont.truetype(str(self.path(self.settings["fonts"][role])),
                                                 max(1, round(size * self.scale)))
        return self.fonts[key]

    def _store(self, key, image):
        self.pixels[key] = (image.width, image.height, image.tobytes())

    def text(self, key, value, role, size, spacing=0):
        """흰 글자. 기준점은 왼쪽·세로 가운데다."""
        font, gap = self.font(role, size), spacing * self.scale
        left, top, right, bottom = font.getbbox(value or " ", anchor="lm")
        advance = font.getlength(value) + gap * len(value)
        width = ceil(max(right, advance) - min(0, left)) + PADDING * 2
        height = ceil(bottom - top) + PADDING * 2
        mask = Image.new("L", (width, height))
        draw = ImageDraw.Draw(mask)
        origin_x, origin_y = PADDING - min(0, left), PADDING - top
        if gap:
            x = origin_x
            for char in value:
                draw.text((x, origin_y), char, 255, font, anchor="lm")
                x += font.getlength(char) + gap
        else:
            draw.text((origin_x, origin_y), value, 255, font, anchor="lm")
        image = Image.new("RGBA", mask.size, (255, 255, 255, 0))
        image.putalpha(mask)
        self._store(key, image)
        s = self.scale
        return Sprite(key, width / s, height / s, -origin_x / s, -origin_y / s, advance / s)

    def wrap(self, value, role, size, width):
        font, lines, line = self.font(role, size), [], ""
        for word in value.split(" "):
            candidate = f"{line} {word}" if line else word
            if font.getlength(candidate) > width * self.scale and line:
                lines.append(line)
                line = word
            else:
                line = candidate
        return lines + [line]

    def tip(self, index, row):
        tag, title, body = row
        prefix = f"tip{index}"
        return Tip(self.text(prefix + "tag", "// " + tag, "bold", 13, spacing=2),
                   self.text(prefix + "title", title, "bold", 27),
                   tuple(self.text(f"{prefix}line{n}", line, "body", 17)
                         for n, line in enumerate(self.wrap(body, "body", 17, TIP_WIDTH))))

    def _resized(self, image, width, height):
        size = max(1, round(width * self.scale)), max(1, round(height * self.scale))
        return image.resize(size, Image.Resampling.LANCZOS)

    def sprites(self):
        result = {}
        for digit in "0123456789":
            result["digit" + digit] = self.text("digit" + digit, digit, "bold", 52)
        for count in (1, 2, 3):
            result[f"link{count}"] = self.text(f"link{count}", "SYSTEM LINK" + "." * count, "bold", 11, spacing=2)
        images = self.settings["images"]
        logo = self.path(images["logo"])
        if logo.is_file():
            x, y, w, h = images["logo_crop"]
            with Image.open(logo) as source:
                height = LOGO_WIDTH * h / w
                self._store("logo", self._resized(source.convert("RGBA").crop((x, y, x + w, y + h)),
                                                  LOGO_WIDTH, height))
            result["logo"] = Sprite("logo", LOGO_WIDTH, height)
        else:
            sprite = self.text("logo", "FERRIAL DRIVE", "bold", LOGO_WIDTH / 10)
            result["logo"] = Sprite("logo", sprite.width, sprite.height)
        for name in ("mech_body", "mech_rim"):
            path = self.path(images[name])
            if path.is_file():
                with Image.open(path) as source:
                    alpha = self._resized(source.convert("RGBA").getchannel("A"), MECH_WIDTH, MECH_HEIGHT)
                image = Image.new("RGBA", alpha.size, (255, 255, 255, 0))
                image.putalpha(alpha)
                self._store(name, image)
                result[name] = Sprite(name, MECH_WIDTH, MECH_HEIGHT)
        return result

    def tips(self, random=None):
        rows = self.settings["tips"]
        chosen = (random or Random()).sample(rows, min(len(rows), self.settings["tips_per_loading"]))
        return tuple(self.tip(index, row) for index, row in enumerate(chosen))
