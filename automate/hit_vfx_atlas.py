"""총 피격 화염·먼지 플립북을 노이즈 계산만으로 만든다. 외부 이미지를 읽지 않고 창을 열지 않는다."""

import argparse
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ferrial_drive.assets.hit_vfx import (CELL_PIXELS as CELL, FRAME_COUNT as FRAMES, HIT_ATLAS_DIRECTORY,
                                         JET_ORIGIN_U as ORIGIN_U, VARIANT_COUNT as VARIANTS)

NOISE_SEED = 20261201


def lattice(seed):
    return np.random.default_rng(seed).random((256, 256)).astype(np.float32)


def noise(table, x, y):
    xi, yi = np.floor(x).astype(np.int64), np.floor(y).astype(np.int64)
    xf, yf = x - xi, y - yi
    xf, yf = xf * xf * (3 - 2 * xf), yf * yf * (3 - 2 * yf)
    a, b = table[yi & 255, xi & 255], table[yi & 255, (xi + 1) & 255]
    c, d = table[(yi + 1) & 255, xi & 255], table[(yi + 1) & 255, (xi + 1) & 255]
    return a + (b - a) * xf + (c - a) * yf + (a - b - c + d) * xf * yf


def fbm(table, x, y, octaves=5, gain=.55):
    total, weight, amplitude = 0, 0, 1.
    for octave in range(octaves):
        total = total + amplitude * noise(table, x + 17.3 * octave, y + 9.1 * octave)
        weight += amplitude
        x, y, amplitude = x * 2.03, y * 2.03, amplitude * gain
    return total / weight


def smooth(edge0, edge1, value):
    t = np.clip((value - edge0) / (edge1 - edge0), 0, 1)
    return t * t * (3 - 2 * t)


def ramp(value, stops):
    positions = [s[0] for s in stops]
    return np.stack([np.interp(value, positions, [s[1][i] for s in stops]) for i in range(4)], axis=-1)


FIRE_STOPS = ((0., (170, 112, 82, 0)), (.10, (188, 126, 92, 52)), (.24, (232, 154, 104, 148)),
              (.40, (255, 182, 122, 200)), (.58, (255, 206, 144, 224)), (.74, (255, 227, 172, 240)),
              (.88, (255, 243, 211, 250)), (1., (255, 255, 244, 255)))


def grid():
    axis = (np.arange(CELL) + .5) / CELL
    return np.meshgrid(axis, axis)


def fire_frame(table, variant, frame):
    """원점에서 갈라지며 뻗는 불길. 시간이 지나면 밖으로 밀리고 식으면서 찢어진다."""
    t = frame / (FRAMES - 1)
    u, v = grid()
    x, y = (u - ORIGIN_U), (v - .5)
    # 두 번 겹친 좌표 왜곡으로 혀 모양의 가장자리를 만든다.
    wx = fbm(table, u * 5 + variant * 11, v * 5 - t * 1.6) - .5
    wy = fbm(table, u * 5 - variant * 7 + 31, v * 5 + t * 1.2) - .5
    x, y = x + wx * (.10 + .10 * t), y + wy * (.13 + .12 * t)
    radius = np.hypot(x, y)
    angle = np.arctan2(y, x)
    growth = .52 + .48 * (1 - (1 - t) ** 2.4)
    # 갈래마다 방향·폭·길이를 정한다. 가운데 갈래가 가장 길다.
    rng = np.random.default_rng(100 + variant)
    reach = .19 * np.exp(-(angle / 1.9) ** 2) + .085
    tongues = [(rng.uniform(-.14, .14), .38, .70)]
    for side in (-1, 1, -1, 1, -1):
        tongues.append((side * rng.uniform(.35, 1.35), rng.uniform(.13, .27), rng.uniform(.30, .54)))
    for center, width, length in tongues:
        delta = np.angle(np.exp(1j * (angle - center)))
        reach = np.maximum(reach, length * np.exp(-(delta / width) ** 2))
    reach = reach * growth
    # 반지름 방향으로 흐르는 거친 결
    streak = fbm(table, angle * 6.5 + variant * 23, radius * 9 - t * 5.5, octaves=4)
    reach = reach * (.74 + .62 * streak)
    inside = (reach - radius) / np.maximum(reach, 1e-3)
    density = smooth(-.06, .34, inside)
    # 침식: 뒤쪽부터 구멍이 생기고 덩어리로 갈라진다.
    holes = fbm(table, u * 9 + 3 * variant, v * 9 - t * 3.4, octaves=4)
    erosion = smooth(.18, 1., t)
    density *= smooth(erosion * .78 - .12, erosion * .78 + .12, holes + (1 - erosion) * .30)
    hollow = smooth(.0, .30 * t + 1e-3, radius / np.maximum(reach, 1e-3))
    density *= 1 - (1 - hollow) * smooth(.35, .85, t)
    detail = fbm(table, u * 14 - t * 4, v * 14 + variant * 5, octaves=4)
    heat = np.clip(inside * 1.18 + (detail - .5) * .95 + (streak - .5) * .35, 0, 1)
    heat = np.clip(heat * (1.22 - .92 * t ** .8) + .10 * (1 - t), 0, 1)
    rgba = ramp(heat * smooth(0, .5, density), FIRE_STOPS)
    rgba[..., 3] *= density * (1 - smooth(.72, 1., t))
    return rgba


def smoke_frame(table, variant, frame, *, jet):
    """작은 덩어리 여럿이 뭉친 먼지. 위에서 비춘 명암을 구워 둔다. jet은 분출 축으로 길게 뻗는다."""
    t = frame / (FRAMES - 1)
    u, v = grid()
    wx = fbm(table, u * 6 + variant * 13 + 40, v * 6 - t) - .5
    wy = fbm(table, u * 6 - variant * 5 + 80, v * 6 + t) - .5
    x, y = u + wx * .12, v + wy * .12
    rng = np.random.default_rng((500 if jet else 300) + variant)
    spread = 1 - (1 - t) ** 2.2
    density = np.zeros_like(u)
    light = np.zeros_like(u)
    count = 11 if jet else 10
    for index in range(count):
        f = index / (count - 1)
        if jet:
            cx = ORIGIN_U + (.04 + .62 * f) * (.45 + .55 * spread) + rng.uniform(-.03, .03)
            cy = .5 + rng.uniform(-1, 1) * (.015 + .085 * f) * (.4 + .6 * spread)
            size = (.045 + .075 * f * rng.uniform(.7, 1.2)) * (.65 + .55 * spread)
        else:
            direction, distance = rng.uniform(0, 2 * np.pi), rng.uniform(.0, .2) * (.35 + .65 * spread)
            cx, cy = .5 + np.cos(direction) * distance, .5 + np.sin(direction) * distance * .85
            size = rng.uniform(.085, .165) * (.55 + .6 * spread)
        dx, dy = (x - cx) / size, (y - cy) / size
        body = np.clip(1 - (dx * dx + dy * dy), 0, 1)
        lobe = smooth(0, .7, body)
        shade = np.clip(.5 - dy * .46 - dx * .16, 0, 1)  # 위쪽이 밝다.
        light = light * (1 - lobe * .8) + shade * lobe * .8
        density = 1 - (1 - density) * (1 - lobe * .86)
    grain = fbm(table, u * 17 + variant * 3, v * 17 - t * 2, octaves=5, gain=.62)
    erosion = smooth(.3, 1.16, t)
    density *= smooth(erosion * .70 - .2, erosion * .74 + .24, grain + (1 - erosion) * .30)
    density *= .68 + .64 * fbm(table, u * 8 + 7, v * 8 + variant, octaves=3)
    tone = np.clip(.22 + .74 * light + (grain - .5) * .55, 0, 1)
    rgba = np.zeros((CELL, CELL, 4), dtype=np.float32)
    rgba[..., :3] = (tone * 255)[..., None]
    rgba[..., 3] = np.clip(density, 0, 1) * 255 * (1 - smooth(.5, 1., t) * .74)
    return rgba


def border_fade(rgba):
    u, v = grid()
    edge = np.minimum.reduce([u, 1 - u, v, 1 - v])
    rgba[..., 3] *= smooth(.004, .05, edge)
    return rgba


MAKERS = {"hit_fire": fire_frame,
          "hit_smoke": lambda *args: smoke_frame(*args, jet=False),
          "hit_dust_jet": lambda *args: smoke_frame(*args, jet=True)}


def build_atlas(name):
    table = lattice(NOISE_SEED)
    atlas = np.zeros((CELL * VARIANTS, CELL * FRAMES, 4), dtype=np.uint8)
    for variant in range(VARIANTS):
        for frame in range(FRAMES):
            rgba = border_fade(MAKERS[name](table, variant, frame))
            atlas[variant * CELL:(variant + 1) * CELL, frame * CELL:(frame + 1) * CELL] = np.clip(rgba, 0, 255)
    return atlas


def write_preview(images, path):
    """흙바닥 색 위에 세 아틀라스를 이어 놓은 검토 이미지."""
    sheet = Image.new("RGBA", (CELL * FRAMES, sum(image.height + 8 for image in images.values())), (95, 78, 60, 255))
    top = 0
    for name, image in images.items():
        sheet.alpha_composite(image, (0, top))
        ImageDraw.Draw(sheet).text((4, top + 4), name, fill="white")
        top += image.height + 8
    path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(path)


def prepare(directory, preview=None):
    directory.mkdir(parents=True, exist_ok=True)
    images, files = {}, {}
    for name in MAKERS:
        images[name] = Image.fromarray(build_atlas(name), "RGBA")
        target = directory / f"{name}.png"
        images[name].save(target)
        files[target.name] = hashlib.sha256(target.read_bytes()).hexdigest()
    manifest = dict(generator="automate/hit_vfx_atlas.py", noise_seed=NOISE_SEED, cell_pixels=CELL,
                    frames=FRAMES, variants=VARIANTS, jet_origin_u=ORIGIN_U, sha256=files)
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    if preview:
        write_preview(images, preview)
    return dict(manifest, directory=str(directory))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-directory", type=Path, default=HIT_ATLAS_DIRECTORY)
    parser.add_argument("--preview", type=Path, help="검토 이미지를 함께 저장한다.")
    args = parser.parse_args()
    print(json.dumps(prepare(args.output_directory.resolve(), args.preview), ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()
