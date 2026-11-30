"""컨셉 아트를 타이틀에 번갈아 표시할 흑백 투명 이미지로 변환한다.

`data/source/images/title_concepts/`의 PNG·WebP·JPG를 파일 이름순으로 읽어
`data/runtime/images/ui/title_concepts/`에 출력한다. 투명 배경은 그대로 쓰고, 불투명 그림은 네
모서리와 이어진 단색 배경을 지운다. 그림의 사용 권리는 넣는 사람이 확인한다.
"""

from argparse import ArgumentParser
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "data/source/images/title_concepts"
OUTPUT = ROOT / "data/runtime/images/ui/title_concepts"
SUFFIXES = (".png", ".webp", ".jpg", ".jpeg")
HEIGHT_PIXELS = 900
MAX_WIDTH_PIXELS = 1100
# 배경으로 볼 색 차이의 허용 범위(0~255).
BACKGROUND_TOLERANCE = 18
# 출력 밝기의 범위. 어두운 선도 배경에서 읽히고 밝은 면이 메뉴보다 튀지 않게 한다.
DARKEST, BRIGHTEST = 28, 215


def cut_background(image):
    """불투명 그림의 네 모서리와 이어진 비슷한 색을 투명하게 만든다."""
    rgb = image.convert("RGB")
    marker = (255, 0, 254)
    filled = rgb.copy()
    width, height = rgb.size
    for corner in ((0, 0), (width - 1, 0), (0, height - 1), (width - 1, height - 1)):
        if filled.getpixel(corner) != marker:
            ImageDraw.floodfill(filled, corner, marker, thresh=BACKGROUND_TOLERANCE)
    difference = ImageChops.difference(filled, Image.new("RGB", rgb.size, marker)).split()
    mask = ImageChops.lighter(ImageChops.lighter(difference[0], difference[1]), difference[2])
    alpha = mask.point(lambda value: 255 if value else 0).filter(ImageFilter.GaussianBlur(.8))
    result = rgb.convert("RGBA")
    result.putalpha(alpha)
    return result


def convert(path):
    with Image.open(path) as opened:
        image = ImageOps.exif_transpose(opened).convert("RGBA")
    if image.getchannel("A").getextrema()[0] == 255:
        image = cut_background(image)
    box = image.getchannel("A").point(lambda value: 255 if value > 8 else 0).getbbox()
    if box is None:
        raise ValueError(f"배경을 지우면 남는 그림이 없다: {path.name}")
    image = image.crop(box)
    scale = min(HEIGHT_PIXELS / image.height, MAX_WIDTH_PIXELS / image.width)
    image = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))),
                         Image.Resampling.LANCZOS)
    alpha = image.getchannel("A")
    gray = ImageOps.autocontrast(image.convert("L"), cutoff=1, mask=alpha.point(lambda v: 255 if v > 128 else 0))
    gray = gray.point(lambda value: DARKEST + value * (BRIGHTEST - DARKEST) // 255)
    return Image.merge("RGBA", (gray, gray, gray, alpha))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    paths = sorted(path for path in args.source.glob("*") if path.suffix.lower() in SUFFIXES)
    if not paths:
        parser.error(f"변환할 그림이 없다: {args.source}")
    args.output.mkdir(parents=True, exist_ok=True)
    for path in paths:
        result = convert(path)
        result.save(args.output / f"{path.stem}.png")
        print(path.name, result.size)


if __name__ == "__main__":
    main()
