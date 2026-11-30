"""기본 도형 슬롯 PNG 준비
미사일·카운터·빈 슬롯과 가드 상태 문양을 설정 색상과 크기로 출력한다. 게임 에셋을 사용하지 않는다.
"""

import json
from math import hypot
from pathlib import Path

from PIL import Image, ImageDraw


def glyph_center_y(config, canvas):
    """문양은 패널보다 위에 그려지므로, 패널 중앙은 문양 좌표에서 그만큼 아래다."""
    settings = config["v2"]["style"]["shared_swap_slot"]
    drawn = settings["diameter_pixels"] - settings["glyph_inset_pixels"] * 2
    return canvas / 2 + settings["glyph_lift_pixels"] * canvas / drawn


def build_centered_missile_glyph(config, size, color):
    """흐린 분사 꼬리를 뺀 또렷한 몸통의 중심을 패널 중앙에 맞춘다."""
    canvas = 1000
    glyph = build_missile_glyph(canvas, color)
    left, top, right, bottom = glyph.getchannel("A").point(lambda value: 255 if value > 140 else 0).getbbox()
    result = Image.new("RGBA", glyph.size)
    offset = round(canvas / 2 - (left + right) / 2), round(glyph_center_y(config, canvas) - (top + bottom) / 2)
    result.paste(glyph, offset)
    return result.resize((size, size), Image.Resampling.LANCZOS)


def build_missile_glyph(size, color):
    """장비 모양 대신 기능을 보여 주는 3연장 미사일. 가운데가 앞에 오고 양옆은 작고 흐리다."""
    canvas = 1000
    rgb = tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))
    image = Image.new("RGBA", (canvas, canvas))
    for dx, dy, opacity, scale in ((-205, -45, .72, .86), (205, 85, .72, .86), (0, -20, 1, 1)):
        piece = Image.new("RGBA", image.size)
        draw = ImageDraw.Draw(piece)
        ink = lambda alpha=1: (*rgb, round(255 * alpha))
        draw.polygon(((500, 150), (556, 268), (556, 285), (444, 285), (444, 268)), fill=ink())
        draw.rectangle((444, 305, 556, 610), fill=ink())
        draw.polygon(((444, 500), (370, 645), (370, 690), (444, 635)), fill=ink())
        draw.polygon(((556, 500), (630, 645), (630, 690), (556, 635)), fill=ink())
        draw.polygon(((462, 635), (538, 635), (500, 700)), fill=ink(.8))
        draw.polygon(((482, 722), (518, 722), (500, 880)), fill=ink(.5))
        if scale != 1:
            small = piece.resize((round(canvas * scale),) * 2, Image.Resampling.LANCZOS)
            piece = Image.new("RGBA", image.size)
            piece.alpha_composite(small, ((canvas - small.width) // 2,) * 2)
        piece = piece.rotate(-38, resample=Image.Resampling.BICUBIC, translate=(dx, dy))
        piece.putalpha(piece.getchannel("A").point(lambda value: round(value * opacity)))
        image.alpha_composite(piece)
    return image.resize((size, size), Image.Resampling.LANCZOS)


def build_counter_glyph(config, size, color):
    """흐린 입사선이 바닥에 부딪혀 밝은 화살표로 튕겨 나간다. 특정 무기를 그리지 않는다.

    긴 변은 번갈아 표시하는 미사일 문양의 영역에 맞추고 슬롯 패널의 중앙에 놓는다.
    """
    canvas = 1000
    rgb = tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))
    image = Image.new("RGBA", (canvas, canvas))
    draw = ImageDraw.Draw(image)

    def ink(alpha=1):
        return (*rgb, round(255 * alpha))

    def band(a, b, width, fill):
        length = hypot(b[0] - a[0], b[1] - a[1])
        nx, ny = -(b[1] - a[1]) / length * width / 2, (b[0] - a[0]) / length * width / 2
        draw.polygon(((a[0] + nx, a[1] + ny), (b[0] + nx, b[1] + ny),
                      (b[0] - nx, b[1] - ny), (a[0] - nx, a[1] - ny)), fill=fill)

    start, hit, tip = (190, 270), (445, 640), (840, 205)
    band(start, hit, 62, ink(.55))
    origin = hit[0] - 14, hit[1] + 10
    length = hypot(tip[0] - origin[0], tip[1] - origin[1])
    ux, uy = (tip[0] - origin[0]) / length, (tip[1] - origin[1]) / length
    head, head_width = 215, 270
    neck = tip[0] - ux * head, tip[1] - uy * head
    band(origin, neck, 78, ink())
    draw.polygon((tip, (neck[0] - uy * head_width / 2, neck[1] + ux * head_width / 2),
                  (neck[0] + uy * head_width / 2, neck[1] - ux * head_width / 2)), fill=ink())
    left, _, right, _ = image.getchannel("A").getbbox()
    slant, y, height = 28, 755, 56
    draw.polygon(((left + slant, y), (right, y), (right - slant, y + height), (left, y + height)), fill=ink())

    def visible_box(source):
        return source.getchannel("A").point(lambda value: 255 if value > 40 else 0).getbbox()

    missile = visible_box(build_missile_glyph(canvas, color))
    span = max(missile[2] - missile[0], missile[3] - missile[1])
    piece = image.crop(visible_box(image))
    scale = span / max(piece.size)
    piece = piece.resize((round(piece.width * scale), round(piece.height * scale)), Image.Resampling.LANCZOS)
    center_y = glyph_center_y(config, canvas)
    result = Image.new("RGBA", image.size)
    result.alpha_composite(piece, (round(canvas / 2 - piece.width / 2), round(center_y - piece.height / 2)))
    return result.resize((size, size), Image.Resampling.LANCZOS)


def build_slot_icon(config, kind, *, include_panel=True):
    style = config["v2"]["style"]
    settings, colors = style["shared_swap_slot"], config["colors"]
    diameter = settings["diameter_pixels"]
    samples = 4
    size = diameter * samples
    image = Image.new("RGBA", (size, size))

    def rgba(color, opacity):
        return (*tuple(int(color[i:i + 2], 16) for i in (1, 3, 5)), round(255 * opacity))

    def layer():
        surface = Image.new("RGBA", image.size)
        return surface, ImageDraw.Draw(surface)

    surface, draw = layer()
    border = style["weapon_card"]["auxiliary_border_pixels"] * samples
    bounds = (border / 2, border / 2, size - border / 2 - 1, size - border / 2 - 1)
    draw.ellipse(bounds, fill=rgba(colors["panel_surface"], style["surface_opacity"]),
                 outline=(None if kind == "panel" else rgba(colors["ui_accent"], style["weapon_card"]["auxiliary_border_opacity"])),
                 width=round(border))
    if include_panel:
        image.alpha_composite(surface)

    def points(shape):
        return tuple((size * (0.5 + (u - 0.5) * settings["icon_scale"]),
                      size * (0.5 + (v - 0.5) * settings["icon_scale"])) for u, v in shape)

    def stroke(shape, opacity):
        surface, draw = layer()
        draw.line(points(shape), fill=rgba(colors["text"], opacity),
                  width=round(settings["icon_stroke_pixels"] * samples), joint="curve")
        image.alpha_composite(surface)

    def fill(shape, opacity):
        surface, draw = layer()
        draw.polygon(points(shape), fill=rgba(colors["text"], opacity))
        image.alpha_composite(surface)

    if kind == "back_weapon":
        image.alpha_composite(build_centered_missile_glyph(config, size, colors["text"]))
    elif kind == "counter":
        image.alpha_composite(build_counter_glyph(config, size, colors["text"]))
    return image.resize((diameter * 2, diameter * 2), Image.Resampling.LANCZOS)


def build_guard_icon(config, *, broken=False):
    """가드 상태용 흰색 방패 문양. 색과 투명도는 표시할 때 입힌다."""
    settings = config["v2"]["style"]["guard_icon"]
    samples = 4
    output = settings["size_pixels"] * 2
    size = output * samples
    image = Image.new("RGBA", (size, size))
    outer = ((.50, .06), (.68, .12), (.87, .14), (.86, .42), (.80, .62), (.68, .80), (.50, .95),
             (.32, .80), (.20, .62), (.14, .42), (.13, .14), (.32, .12))
    # 안쪽 면은 가운데 세로선을 경계로 좌우 밝기를 나눈다.
    inner = tuple((.5 + (u - .5) * .64, .47 + (v - .47) * .64) for u, v in outer)
    inner_halves = (inner[:7], inner[6:] + inner[:1])
    crack = ((.50, .05), (.43, .30), (.59, .45), (.41, .63), (.55, .74), (.50, .95))

    def white(opacity):
        return 255, 255, 255, round(255 * opacity)

    def shield(scale=1.0):
        surface = Image.new("RGBA", image.size)
        draw = ImageDraw.Draw(surface)

        def pixels(shape):
            return tuple(((.5 + (u - .5) * scale) * size, (.5 + (v - .5) * scale) * size) for u, v in shape)

        draw.polygon(pixels(outer), fill=white(.16))
        draw.line(pixels(outer + outer[:2]), fill=white(1), width=round(size * .085 * scale), joint="curve")
        for half, opacity in zip(inner_halves, (.55, .85)):
            draw.polygon(pixels(half), fill=white(opacity))
        return surface

    if not broken:
        image.alpha_composite(shield(.95))
    else:
        # 균열을 경계로 두 조각을 나누고 벌린 뒤 반대 방향으로 기울인다.
        for side, angle, shift in ((0, 7, (-.075, .02)), (1, -7, (.075, -.02))):
            edge = 0 if side == 0 else 1
            outline = ((edge, 0),) + crack[:1] + crack[1:] + ((.50, 1), (edge, 1))
            mask = Image.new("L", image.size)
            ImageDraw.Draw(mask).polygon(tuple((u * size, v * size) for u, v in outline), fill=255)
            piece = Image.new("RGBA", image.size)
            # 벌어지고 기운 조각이 이미지 밖으로 잘리지 않게 줄여서 그린다.
            piece.paste(shield(.82), (0, 0), mask)
            piece = piece.rotate(angle, resample=Image.Resampling.BICUBIC,
                                 translate=(round(shift[0] * size), round(shift[1] * size)))
            image.alpha_composite(piece)
        draw = ImageDraw.Draw(image)
        for shard in (((.50, .02), (.57, .13), (.47, .16)), ((.47, .83), (.55, .87), (.45, .98))):
            draw.polygon(tuple((u * size, v * size) for u, v in shard), fill=white(.95))
    return image.resize((output, output), Image.Resampling.LANCZOS)


def main():
    directory = Path(__file__).resolve().parent
    config = json.loads((directory / "ui_config.json").read_text(encoding="utf-8"))
    settings = config["v2"]["style"]["shared_swap_slot"]
    images = {**settings["images"], "panel": settings["panel_image"]}
    for kind, path in images.items():
        destination = directory / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        build_slot_icon(config, kind, include_panel=not Path(path).stem.endswith("_glyph")).save(destination)
    for state, path in config["v2"]["style"]["guard_icon"]["images"].items():
        build_guard_icon(config, broken=state == "broken").save(directory / path)


if __name__ == "__main__":
    main()
