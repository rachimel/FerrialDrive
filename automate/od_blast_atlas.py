"""Overdrive 총탄 에너지 폭발 플립북을 계산만으로 만든다. 외부 이미지를 읽지 않고 창을 열지 않는다.

잘게 마디진 결정 가시 위에 가는 전격을 겹치고, 가장자리를 살짝 풀어 옅은 분홍으로 올린다.
뒤에 깔리는 휜 칼날은 확대가 아니라 풀려 나가는 움직임이어야 해서 렌더러가 매 프레임 그린다.
"""

import argparse
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from automate.hit_vfx_atlas import ramp, smooth
from ferrial_drive.assets.overdrive_blast import (BLAST_ATLAS_DIRECTORY, BLAST_ATLAS_NAME, CELL_PIXELS as CELL,
                                                 FRAME_COUNT as FRAMES, VARIANT_COUNT as VARIANTS)

SUPERSAMPLE = 4
SIZE = CELL * SUPERSAMPLE
# 밝기 단계를 색과 불투명도로 바꾸는 표
ENERGY_STOPS = ((0., (70, 0, 28, 0)), (.12, (112, 0, 40, 105)), (.30, (190, 4, 52, 205)), (.48, (250, 18, 66, 240)),
                (.66, (255, 66, 112, 252)), (.80, (255, 148, 184, 255)), (.91, (255, 218, 232, 255)),
                (1., (255, 255, 255, 255)))
CRYSTAL_OPACITY, LIGHTNING_OPACITY = 1.0, .86
SOFTEN_PIXELS, OVERALL_OPACITY = .65, 1.22
PALE_COLOR, PALE_MIX = (255, 148, 184), .30
CRYSTAL_SEED, LIGHTNING_SEED = 21000, 22000


def pixel(x, y):
    return (x + .5) * SIZE, (y + .5) * SIZE


def polar(radius, angle):
    return np.cos(angle) * radius, np.sin(angle) * radius


class Layer:
    """밝기 단계를 겹쳐 칠하는 캔버스. 나중에 칠한 밝은 값이 안쪽 층이 된다. 좌표는 셀 크기가 1이고 중심이 0이다."""

    def __init__(self):
        self.canvas = Image.new("L", (SIZE, SIZE), 0)
        self.draw = ImageDraw.Draw(self.canvas)

    def polygon(self, points, level):
        if level > .02:
            self.draw.polygon([pixel(*point) for point in points], fill=int(255 * min(1., level)))

    def line(self, points, width, level):
        if level > .02 and width > .0004:
            self.draw.line([pixel(*point) for point in points], fill=int(255 * min(1., level)),
                           width=max(1, round(width * SIZE)))

    def read(self, blur=0.):
        image = self.canvas.filter(ImageFilter.GaussianBlur(blur * SIZE)) if blur else self.canvas
        return np.asarray(image.resize((CELL, CELL), Image.LANCZOS), dtype=float) / 255


def screen(*parts):
    result = np.ones((CELL, CELL))
    for part in parts:
        result *= 1 - np.clip(part, 0, 1)
    return 1 - result


def finish(energy, progress):
    rgba = ramp(np.clip(energy, 0, 1), ENERGY_STOPS)
    axis = (np.arange(CELL) + .5) / CELL - .5
    x, y = np.meshgrid(axis, axis)
    edge = np.minimum.reduce([x + .5, .5 - x, y + .5, .5 - y])
    rgba[..., 3] *= smooth(.004, .045, edge)
    rgba[..., 3] *= 1 - float(smooth(.68, 1., progress)) * .84
    return np.clip(rgba, 0, 255).astype(np.uint8)


def crystal(variant, frame):
    """좁은 가시. 면을 반씩 나눠 칠하고, 터진 뒤에는 마디로 끊어진다."""
    t = frame / (FRAMES - 1)
    rng = np.random.default_rng(CRYSTAL_SEED + variant)
    out = 1 - (1 - t) ** 3.6
    detach = float(smooth(.16, .92, t))
    thin = 1 - float(smooth(.30, .98, t)) * .86
    gap = float(smooth(.12, .5, t))
    layer = Layer()
    for index in range(12):
        major = index % 4 == 0
        angle = index / 12 * 2 * np.pi + variant * .7 + rng.uniform(-.18, .18)
        length = rng.uniform(.31, .40) if major else rng.uniform(.15, .29)
        width = rng.uniform(.020, .028) if major else rng.uniform(.008, .016)
        shoulder = rng.uniform(.30, .46)
        tip = length * (.46 + .56 * out)
        base = tip * detach * .84
        span = tip - base
        mid = base + span * shoulder
        half = width * thin
        ax, ay = polar(1., angle)

        def at(radius, side):
            return ax * radius - ay * side, ay * radius + ax * side

        def wide(radius):
            if radius < mid:
                return half * (radius - base) / max(1e-6, mid - base)
            return half * (tip - radius) / max(1e-6, tip - mid)

        # 길이 방향 세 마디. 시간이 지나면 마디 사이가 벌어진다.
        cuts = (base, base + span * .40, base + span * .68, tip)
        for piece, (start, end) in enumerate(zip(cuts, cuts[1:])):
            start += span * .045 * gap if piece else 0
            end -= span * .045 * gap if piece < 2 else 0
            if end <= start:
                continue
            stations = [start] + ([mid] if start < mid < end else []) + [end]
            for side, level in ((1, .60 if (index + piece) % 2 else .50), (-1, .46 if (index + piece) % 2 else .40)):
                edge = [at(radius, side * max(0., wide(radius))) for radius in stations]
                layer.polygon([at(start, 0)] + edge + [at(end, 0)], level)
            # 밝은 심은 긴 가시의 안쪽 두 마디에만 둔다.
            if not major or piece == 2:
                continue
            inner_end = start + (end - start) * .82
            middle = (start + inner_end) / 2
            half_core = max(0., wide(middle)) * .18
            layer.polygon([at(start, 0), at(middle, half_core), at(inner_end, 0), at(middle, -half_core)], .74)
    # 가시 사이의 잔결정
    for index in range(16):
        angle, distance = rng.uniform(0, 2 * np.pi), rng.uniform(.14, .46)
        size, spin = rng.uniform(.006, .015), rng.uniform(-3, 3)
        cx, cy = polar(distance * out, angle)
        scale = size * float(smooth(.05, .2, t)) * (1 - float(smooth(.58, 1., t)))
        points = []
        for reach, turn in ((1.8, 0), (.46, 2.0), (.9, np.pi), (.46, -2.0)):
            dx, dy = polar(scale * reach, angle + spin * t + turn)
            points.append((cx + dx, cy + dy))
        layer.polygon(points, (.44, .56, .70)[index % 3])
    core = Layer()
    heart = .066 * (1 - float(smooth(.06, .48, t)))
    teeth = np.random.default_rng(CRYSTAL_SEED + 500 + variant)
    jag = [(teeth.uniform(1.2, 2.2) if i % 2 == 0 else teeth.uniform(.5, .82), teeth.uniform(-.1, .1))
           for i in range(22)]
    for level, scale in ((.8, 1.2), (1., .84)):
        core.polygon([polar(heart * scale * reach, i / 22 * 2 * np.pi + shift + variant * .4)
                      for i, (reach, shift) in enumerate(jag)], level)
    sharp = screen(layer.read(), core.read(.011) * .94)
    glow = screen(layer.read(.014) * .50, core.read(.038) * .96)
    return finish(np.maximum(sharp, glow * .74), t)


def jagged(rng, start, angle, length, steps, wobble):
    points = [start]
    for index in range(1, steps + 1):
        radius = length * index / steps
        side = rng.uniform(-wobble, wobble) if index < steps else 0
        bx, by = polar(radius, angle)
        points.append((start[0] + bx - np.sin(angle) * side, start[1] + by + np.cos(angle) * side))
    return points


def lightning(variant, frame):
    """가는 전격 다섯 가닥. 프레임마다 꺾임을 다시 뽑아 깜빡이게 한다."""
    t = frame / (FRAMES - 1)
    out = 1 - (1 - t) ** 3.2
    shape = np.random.default_rng(LIGHTNING_SEED + variant)
    flicker = np.random.default_rng(LIGHTNING_SEED + 500 + variant * 100 + frame)
    life = 1 - float(smooth(.44, .96, t))
    outer, inner = Layer(), Layer()
    for index in range(5):
        angle = index / 5 * 2 * np.pi + variant * .5 + .3 + shape.uniform(-.24, .24)
        length = (shape.uniform(.38, .48) if index % 2 == 0 else shape.uniform(.25, .36)) * (.5 + .52 * out)
        path = jagged(flicker, (0., 0.), angle, length, 11, .024)
        skip = int(float(smooth(.20, .9, t)) * 8)
        for step in range(skip, len(path) - 1):
            taper = (1 - step / len(path)) * .75 + .25
            outer.line(path[step:step + 2], .0058 * taper * (.55 + .45 * life), .62)
            inner.line(path[step:step + 2], .0019 * taper * (.6 + .4 * life), .80)
        if index % 2 == 0:
            fork = int(flicker.integers(max(1, skip), len(path) - 2)) if skip < len(path) - 2 else len(path) - 3
            branch = jagged(flicker, path[fork], angle + flicker.choice((-1, 1)) * flicker.uniform(.5, 1.1),
                            length * flicker.uniform(.16, .30), 5, .012)
            outer.line(branch, .0030, .48)
            inner.line(branch, .0012, .68)
    sharp = screen(outer.read(), inner.read())
    glow = screen(outer.read(.008) * 1.25, inner.read(.004) * .8)
    return finish(np.maximum(sharp * (.45 + .55 * life), glow * .66 * (.35 + .65 * life)), t)


def over(base, top, opacity):
    """직선 알파 합성."""
    a = top[..., 3:].astype(float) / 255 * opacity
    b = base[..., 3:].astype(float) / 255
    alpha = a + b * (1 - a)
    color = (top[..., :3] * a + base[..., :3] * b * (1 - a)) / np.maximum(alpha, 1e-6)
    return np.clip(np.concatenate((color, alpha * 255), axis=-1) + .5, 0, 255).astype(np.uint8)


def frame_image(variant, frame):
    image = np.zeros((CELL, CELL, 4), dtype=np.uint8)
    for maker, opacity in ((crystal, CRYSTAL_OPACITY), (lightning, LIGHTNING_OPACITY)):
        image = over(image, maker(variant, frame), opacity)
    # 가장자리를 살짝 푼다. 색 번짐을 막으려고 미리 곱한 알파로 흐린다.
    alpha = image[..., 3:].astype(float) / 255
    stacked = np.concatenate((image[..., :3] * alpha, image[..., 3:]), axis=-1).astype(np.uint8)
    soft = np.asarray(Image.fromarray(stacked, "RGBA").filter(ImageFilter.GaussianBlur(SOFTEN_PIXELS)), dtype=float)
    color = np.clip(soft[..., :3] / np.maximum(soft[..., 3:] / 255, 1e-3), 0, 255)
    color += ((np.array(PALE_COLOR, dtype=float) - color) * PALE_MIX
              * np.clip(1 - (color[..., 1:2] - 142) / 110, 0, 1))
    return np.clip(np.concatenate((color, soft[..., 3:] * OVERALL_OPACITY), axis=-1), 0, 255).astype(np.uint8)


def build_atlas():
    atlas = np.zeros((CELL * VARIANTS, CELL * FRAMES, 4), dtype=np.uint8)
    for variant in range(VARIANTS):
        for frame in range(FRAMES):
            atlas[variant * CELL:(variant + 1) * CELL, frame * CELL:(frame + 1) * CELL] = frame_image(variant, frame)
    return atlas


def prepare(directory, preview=None):
    directory.mkdir(parents=True, exist_ok=True)
    image = Image.fromarray(build_atlas(), "RGBA")
    target = directory / f"{BLAST_ATLAS_NAME}.png"
    image.save(target)
    manifest = dict(generator="automate/od_blast_atlas.py", cell_pixels=CELL, frames=FRAMES, variants=VARIANTS,
                    sha256={target.name: hashlib.sha256(target.read_bytes()).hexdigest()})
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    if preview:
        # 흙바닥 색 위에 놓은 검토 이미지
        sheet = Image.new("RGBA", image.size, (95, 78, 60, 255))
        sheet.alpha_composite(image)
        preview.parent.mkdir(parents=True, exist_ok=True)
        sheet.resize((image.width // 2, image.height // 2), Image.LANCZOS).save(preview)
    return dict(manifest, directory=str(directory))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-directory", type=Path, default=BLAST_ATLAS_DIRECTORY)
    parser.add_argument("--preview", type=Path, help="검토 이미지를 함께 저장한다.")
    args = parser.parse_args()
    print(json.dumps(prepare(args.output_directory.resolve(), args.preview), ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()
