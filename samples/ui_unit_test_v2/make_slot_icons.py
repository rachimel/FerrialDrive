"""기본 도형 슬롯 PNG 준비
미사일·카운터·빈 슬롯과 가드 상태 문양을 설정 색상과 크기로 출력한다. 게임 에셋을 사용하지 않는다.
"""

import json
from pathlib import Path

from PIL import Image, ImageDraw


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
        for mirror in (False, True):
            shape = tuple((1 - u if mirror else u, v) for u, v in
                          ((.20, .26), (.27, .19), (.39, .24), (.41, .63), (.32, .72), (.23, .65)))
            fill(shape, .14)
            stroke(shape + shape[:1], .9)
            for y in (.32, .44):
                stroke(tuple((1 - u if mirror else u, v) for u, v in ((.24, y), (.37, y + .025))), .7)
        fill(((.46, .36), (.54, .36), (.54, .77), (.46, .77)), .7)
        for shape in (((.35, .61), (.46, .69)), ((.65, .61), (.54, .69))):
            stroke(shape, .8)
    elif kind == "counter":
        shield = ((.27, .24), (.73, .24), (.68, .61), (.5, .8), (.32, .61))
        stroke(shield + shield[:1], .85)
        stroke(((.38, .56), (.61, .38)), 1)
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
