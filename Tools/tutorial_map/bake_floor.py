"""ambientCG 재질을 튜토리얼 바닥용 컬러 타일로 굽는다.

노멀·AO·거칠기를 고정 광원으로 컬러에 합쳐 실시간 조명 없이 금속 질감을 남긴다.
실행: py -3.14 Tools/tutorial_map/bake_floor.py
"""

from ctypes import c_void_p, string_at
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "data/source/textures/ambientcg"
OUTPUT = ROOT / "data/runtime/images/textures/ambientcg/tutorial_floor"
# 자동문 앞면 원본(AI 생성, Git 제외). 1536×1024에서 문 띠의 행과 칸의 열 범위만 쓴다. 가운데 이음새는 x=768이다.
DOOR_SOURCE = ROOT / "data/source/textures/generated/tutorial_door/door.png"
DOOR_ROWS = (274, 747)
DOOR_COLUMNS = {"door_lead": (768, 960), "gate_face": (960, 1536)}
# 윗면 재질로 쓰는 앞면의 평평한 판(원본의 행·열 범위)과 표시등 색
DOOR_PLATE = ((356, 444), (960, 1536))
DOOR_LIGHT, DOOR_GLOW = (218, 246, 255), (104, 158, 176)
# 세로 문의 남쪽 끝면은 폭 방향 가운데를 배경색으로 덮어 안쪽이 보이지 않게 막는다.
# 끝면의 화면 폭은 64px이고 어둠은 가운데에서 36px 거리에서 사라진다.
END_SHADE_COLOR, END_SHADE_ALPHA, END_SHADE_REACH = (11, 14, 18), 235 / 255, 36 / 64
sys.path.insert(0, str(ROOT))
MAP_PATH = ROOT / "game/tutorial_map.json"
# 라이트맵은 한 텍셀을 이 배수로 나눠 계산한 뒤 면적 평균으로 줄인다.
LIGHT_SAMPLES = 4

# 타일 하나를 패널 4×4로 나눈다. 패널은 게임 화면에서 정사각형(확대 1.0에서 128px)이며,
# 월드 크기는 맵 JSON의 tile_m이 바닥 투영에 맞춰 세로를 늘려 정한다.
PANEL_COUNT = 4
PANEL_SIZE = (128, 128)
LIGHT_DIRECTION = (-0.45, 0.55, 0.70)
DECKS = {
    # 이름: (목표 평균 밝기, RGB 색조)
    "deck": (82.0, (0.94, 0.99, 1.07)),
    "deck_dark": (58.0, (0.95, 0.99, 1.06)),
}
# 아래 타일은 모두 확대 1.0의 화면 픽셀 크기다.
HAZARD_SIZE = (256, 256)
BORDER_SIZE = (64, 32)
GATE_SIZE = (128, 64)
GATE_BRIGHTNESS = 66.0
BORDER_BRIGHTNESS = 118.0
HAZARD_COLOR = (196, 158, 38)
# 출발·도착 방: 사각 금속 타일 원본(6×6칸)에서 얼룩이 적은 칸을 골라 패널 하나에 한 칸씩 놓는다.
END_BRIGHTNESS, END_TINT = 92.0, (0.93, 1.0, 1.08)
END_SOURCE_GRID, END_SOURCE_MARGIN, END_SOURCE_CROP = 6, 5, 160
END_DETAIL = 0.07  # 평균에서 벗어난 밝기의 상한 비율. 밝은 얼룩과 점을 누른다.


def load_rgb(pico, path):
    from ferrial_drive.rendering.pico_interpolation import read_rgba_image

    width, height, pixels = read_rgba_image(pico, path)
    return np.frombuffer(pixels, np.uint8).reshape(height, width, 4)[..., :3].astype(np.float32) / 255


def save_rgba(pico, path, rgba):
    height, width = rgba.shape[:2]
    data = np.ascontiguousarray(rgba, np.uint8)
    surface = pico.SDL_CreateRGBSurfaceWithFormatFrom(
        data.ctypes.data_as(c_void_p), width, height, 32, width * 4, pico.SDL_PIXELFORMAT_RGBA32)
    if not surface:
        raise RuntimeError("출력 표면 생성 실패")
    try:
        if pico.IMG_SavePNG(surface, str(path).encode("utf-8")) != 0:
            raise OSError(f"PNG 저장 실패: {path}")
    finally:
        pico.SDL_FreeSurface(surface)


def downsample(image, width, height):
    """면적 평균 축소. 원본 변의 길이는 목표의 정수배여야 한다."""
    rows, columns = image.shape[:2]
    if rows % height or columns % width:
        raise ValueError(f"정수배 축소가 아니다: {columns}x{rows} -> {width}x{height}")
    shaped = image.reshape(height, rows // height, width, columns // width, -1)
    return shaped.mean(axis=(1, 3))


def shade_material(pico, asset_id):
    folder = SOURCE / asset_id
    maps = {name: load_rgb(pico, folder / f"{asset_id}_1K-JPG_{name}.jpg")
            for name in ("Color", "NormalGL", "AmbientOcclusion", "Roughness")}
    normal = maps["NormalGL"] * 2 - 1
    normal /= np.linalg.norm(normal, axis=2, keepdims=True)
    light = np.array(LIGHT_DIRECTION, np.float32)
    light /= np.linalg.norm(light)
    half = light + np.array((0, 0, 1), np.float32)
    half /= np.linalg.norm(half)
    # 평평한 면의 밝기를 1로 두고 돌기의 기울기만 밝고 어둡게 만든다.
    diffuse = 1 + (np.clip(normal @ light, 0, None) - light[2]) * 1.1
    gloss = 1 - maps["Roughness"][..., 0]
    specular = np.clip(normal @ half, 0, None) ** 24 * gloss
    occlusion = 0.35 + 0.65 * maps["AmbientOcclusion"][..., 0]
    shaded = maps["Color"] * (diffuse * occlusion)[..., None] + specular[..., None] * 0.16
    return np.clip(shaded, 0, 1)


def finish_panel(panel):
    """모든 바닥 패널이 공유하는 이음새·모서리 볼트."""
    panel_width, panel_height = PANEL_SIZE
    panel[:2, :] *= 0.45
    panel[:, :2] *= 0.45
    panel[2, 2:] *= 1.28
    panel[2:, 2] *= 1.18
    for bolt_x in (8, panel_width - 8):
        for bolt_y in (6, panel_height - 5):
            panel[bolt_y - 1:bolt_y, bolt_x - 2:bolt_x + 2] *= 1.5
            panel[bolt_y:bolt_y + 2, bolt_x - 2:bolt_x + 2] *= 0.5
    return panel


def assemble(panels):
    rows = [np.concatenate(panels[index:index + PANEL_COUNT], axis=1)
            for index in range(0, len(panels), PANEL_COUNT)]
    return with_alpha(np.concatenate(rows, axis=0) * 255)


def bake_deck(shaded, brightness, tint, seed=20261130):
    panel_width, panel_height = PANEL_SIZE
    random = np.random.default_rng(seed)
    scale = brightness / 255 / shaded.mean()
    panels = []
    for _ in range(PANEL_COUNT * PANEL_COUNT):
        # 순환 이동은 광원 방향을 유지한 채 같은 흠집의 반복 위치를 바꾼다.
        shift = tuple(int(value) for value in random.integers(0, shaded.shape[0], 2))
        panel = downsample(np.roll(shaded, shift, axis=(0, 1)), panel_width, panel_height)
        panels.append(finish_panel(panel * scale * random.uniform(0.92, 1.08) * np.array(tint, np.float32)))
    return assemble(panels)


def source_cells(color):
    """원본의 타일 칸 안쪽을 잘라 흑백으로 만든다. 칸 사이의 원본 줄눈은 버린다."""
    gray = color @ np.array((0.299, 0.587, 0.114), np.float32)
    pitch = gray.shape[0] / END_SOURCE_GRID
    cells = []
    for row in range(END_SOURCE_GRID):
        for column in range(END_SOURCE_GRID):
            top = round(row * pitch) + END_SOURCE_MARGIN
            left = round(column * pitch) + END_SOURCE_MARGIN
            cells.append(gray[top:top + END_SOURCE_CROP, left:left + END_SOURCE_CROP])
    return cells


def calm_panel(cell):
    """160px 칸을 패널 크기로 줄이고, 칸 안의 큰 명암과 튀는 점을 누른다."""
    panel_width, panel_height = PANEL_SIZE
    # 4배 확대 뒤 5배 면적 평균: 160 -> 128
    resized = downsample(np.repeat(np.repeat(cell, 4, axis=0), 4, axis=1)[..., None], panel_width, panel_height)[..., 0]
    coarse = downsample(resized[..., None], 4, 4)[..., 0]
    positions = (np.arange(panel_width) + 0.5) / panel_width * 4 - 0.5
    horizontal = np.stack([np.interp(positions, np.arange(4), line) for line in coarse])
    background = np.stack([np.interp(positions, np.arange(4), line) for line in horizontal.T], axis=1)
    flat = resized - (background - resized.mean()) * 0.75
    ratio = flat / flat.mean() - 1
    return 1 + END_DETAIL * np.tanh(ratio / END_DETAIL * 0.6)


def bake_end_deck(color, seed=20261201):
    cells = source_cells(color)
    # 밝은 쪽으로 가장 덜 튀는 칸부터 고른다.
    calm = sorted(cells, key=lambda cell: np.percentile(cell, 98) - np.median(cell))[:PANEL_COUNT * PANEL_COUNT]
    random = np.random.default_rng(seed)
    tint = np.array(END_TINT, np.float32)
    panels = []
    for index in random.permutation(len(calm)):
        level = END_BRIGHTNESS / 255 * random.uniform(0.95, 1.05)
        panels.append(finish_panel(calm_panel(calm[index])[..., None] * level * tint))
    return assemble(panels)


def with_alpha(color):
    color = np.clip(color, 0, 255)
    alpha = np.full(color.shape[:2] + (1,), 255.0)
    return np.concatenate((color, alpha), axis=2).round().astype(np.uint8)


def bake_border(shaded):
    """바닥 가장자리용 밝은 강판. 가로는 변 방향, 위가 바깥쪽이다."""
    width, height = BORDER_SIZE
    plate = downsample(shaded, width, width)[:height]
    color = plate * (BORDER_BRIGHTNESS / 255 / shaded.mean()) * np.array((0.96, 1.0, 1.05), np.float32)
    color[:, :2] *= 0.35
    color[:, 2] *= 1.3
    color[:2] *= 0.55
    color[-4:-2] *= 1.35
    color[-2:] *= 0.3
    for bolt_x in (10, width - 9):
        color[height // 2 - 3:height // 2, bolt_x - 3:bolt_x + 3] *= 1.35
        color[height // 2:height // 2 + 3, bolt_x - 3:bolt_x + 3] *= 0.45
    return with_alpha(color * 255)


def tiled_material(shaded, width, height, brightness, tint, contrast=1.0):
    """128px로 줄인 재질을 원하는 크기로 이어 붙이고 평균 밝기와 색조를 맞춘다."""
    small = downsample(shaded, 128, 128)
    mean = small.mean(axis=(0, 1))
    small = mean + (small - mean) * contrast
    small = small / small.mean() * brightness / 255 * np.array(tint, np.float32)
    return small[np.arange(height) % 128][:, np.arange(width) % 128].copy()


def vertical_fade(face, top, bottom):
    face *= np.linspace(top, bottom, face.shape[0], dtype=np.float32)[:, None, None]


def raised_block(face, left, top, right, bottom, gain=1.0, light=1.28, dark=0.55, thickness=2):
    """돌출 블록. 위·왼쪽 모서리는 밝고 아래·오른쪽 모서리는 어둡다."""
    face[top:bottom, left:right] *= gain
    face[top:top + thickness, left:right] *= light
    face[top:bottom, left:left + thickness] *= light
    face[bottom - thickness:bottom, left:right] *= dark
    face[top:bottom, right - thickness:right] *= dark


def rivet(face, x, y, radius=3):
    face[y - radius:y, x - radius:x + radius] *= 0.45
    face[y:y + radius - 1, x - radius:x + radius] *= 1.35


def wall_beam_and_base(face):
    """벽면과 기둥이 공유하는 상단 보와 하단 받침. 높이가 같아 칸을 넘어 곧게 이어진다."""
    width, height = face.shape[1], face.shape[0]
    raised_block(face, 0, 0, width, 22, 1.38, 1.3, 0.45, 3)
    face[22:30] *= np.linspace(0.45, 0.95, 8, dtype=np.float32)[:, None, None]
    raised_block(face, 0, height - 24, width, height, 0.6, 1.8, 0.6, 3)


def bake_wall_bay(steel, ribbed, width, height):
    """기둥 사이의 벽면 한 칸: 어두운 장갑 틀 안에 골판을 넣고 아래에 통풍 홈을 둔다."""
    face = tiled_material(steel, width, height, 70, (0.94, 1.0, 1.09), 0.35)
    vertical_fade(face, 1.18, 0.82)
    left, top, right, bottom = 34, 34, width - 34, 144
    ribs = tiled_material(ribbed, width, height, 80, (0.94, 1.0, 1.09))
    vertical_fade(ribs, 1.14, 0.74)
    face[top:bottom, left:right] = ribs[top:bottom, left:right]
    face[top:top + 4, left:right] *= 0.5
    face[top:bottom, left:left + 3] *= 0.55
    face[bottom - 3:bottom, left:right] *= 1.4
    face[top:bottom, right - 3:right] *= 1.3
    for y in range(150, 166, 5):
        face[y:y + 2, width // 2 - 40:width // 2 + 40] *= 0.4
        face[y + 2, width // 2 - 40:width // 2 + 40] *= 1.3
    wall_beam_and_base(face)
    return face


def bake_wall_pillar(steel, width, height):
    """화면 28px 폭으로 그릴 기둥. 아틀라스에는 넓게 늘려 저장한다."""
    pillar = tiled_material(steel, 28, height, 70, (0.94, 1.0, 1.09), 0.35)
    vertical_fade(pillar, 1.18, 0.82)
    wall_beam_and_base(pillar)
    raised_block(pillar, 0, 0, 28, height, 1.3, 1.35, 0.5, 3)
    raised_block(pillar, 0, 0, 28, 22, 1.2, 1.3, 0.45, 3)
    raised_block(pillar, 0, height - 24, 28, height, 0.75, 1.5, 0.6, 3)
    for x, y in ((8, 11), (20, 11), (8, 40), (20, 40), (8, 136), (20, 136)):
        rivet(pillar, x, y)
    return pillar[:, (np.arange(width) * 28) // width]


def bake_gate_face(shaded, width, height):
    """벽과 같은 높이의 차단문 앞면. 가로 보강대와 하단 경고 띠로 세로 골판 벽과 구분한다."""
    face = tiled_material(shaded, width, height, 66, (0.95, 1.0, 1.07), 0.45)
    vertical_fade(face, 1.2, 0.8)
    for top in range(36, 126, 30):
        raised_block(face, 8, top, width - 8, top + 22, 1.12, 1.42, 0.45, 3)
        face[top + 22:top + 26, 8:width - 8] *= 0.55
    rows, columns = np.mgrid[134:162, 0:width]
    stripe = ((columns + rows) // 12) % 2 == 0
    face[134:162] = np.where(stripe[..., None], np.array(HAZARD_COLOR, np.float32) / 255,
                             np.array((24, 25, 27), np.float32) / 255)
    face[134:137] *= 1.25
    face[159:162] *= 0.55
    wall_beam_and_base(face)
    # 양 끝의 문틀과 칸 사이 이음선
    raised_block(face, 0, 0, 8, height, 1.25, 1.35, 0.5, 2)
    raised_block(face, width - 8, 0, width, height, 0.9, 1.25, 0.5, 2)
    return face


def bake_gate_track(shaded):
    """바닥의 문 레일. 문이 열린 자리에 문이 남아 보이지 않도록 어두운 홈 두 줄만 둔다."""
    width, height = GATE_SIZE
    plate = downsample(shaded, width, width)[:height]
    color = plate * (GATE_BRIGHTNESS / 255 / shaded.mean()) * np.array((0.95, 1.0, 1.07), np.float32) * 255
    for row in (height // 2 - 14, height // 2 + 8):
        color[row:row + 6] = (18, 20, 25)
        color[row + 6:row + 8] = (122, 132, 146)
    return with_alpha(color)


def area_resize(image, width, height):
    """누적합으로 계산한 면적 평균 크기 변환. 정수배가 아닌 축소도 지원한다."""
    for axis, size in ((0, height), (1, width)):
        total = np.concatenate((np.zeros_like(image.take([0], axis)), np.cumsum(image, axis, np.float64)), axis)
        edges = np.linspace(0, image.shape[axis], size + 1)
        low = np.floor(edges).astype(int)
        high = np.minimum(low + 1, image.shape[axis])
        shape = [1, 1, 1]
        shape[axis] = -1
        weight = (edges - low).reshape(shape)
        values = total.take(low, axis) * (1 - weight) + total.take(high, axis) * weight
        image = np.diff(values, axis=axis) / (image.shape[axis] / size)
    return image.astype(np.float32)


def bake_door_top(shaded, door, width, height):
    """문 윗면의 (몸통 칸, 이음새 칸). 가로는 갈라지는 방향이고 이음새 칸은 왼쪽 끝이 가운데다."""
    if door is None:
        plate = tiled_material(shaded, width, height, 58, (0.94, 1.0, 1.08), 0.45)
    else:
        (top, bottom), (left, right) = DOOR_PLATE
        plate = area_resize(door[top:bottom, left:right], width, height)
    body = plate.copy()
    # 앞뒤 모서리의 모따기와 갈라지는 방향을 따라 이어지는 홈 하나
    body[:3] *= 1.75
    body[3:6] *= 1.25
    body[-5:] *= 0.5
    middle = height // 2
    body[middle - 2:middle + 1] *= 0.45
    body[middle + 1:middle + 3] *= 1.35
    lead = body.copy()
    raised_block(lead, 12, 6, 78, height - 6, 1.28, 1.3, 0.55, 3)
    lead[:, :6] = np.array((9, 11, 14), np.float32) / 255
    lead[:, 6:9] *= 1.45
    glow = np.array(DOOR_GLOW, np.float32) / 255
    lead[10:height - 10, 31:50] = lead[10:height - 10, 31:50] * 0.55 + glow * 0.45
    lead[12:height - 12, 35:46] = np.array(DOOR_LIGHT, np.float32) / 255
    return np.clip(body, 0, 1), np.clip(lead, 0, 1)


def shade_door_end(face):
    """문 끝면의 폭 방향 가운데를 가장 어둡게 한다."""
    u = (np.arange(face.shape[1], dtype=np.float32) + 0.5) / face.shape[1]
    t = np.clip(1 - np.abs(u - 0.5) / END_SHADE_REACH, 0, 1)
    alpha = (END_SHADE_ALPHA * t * t * (3 - 2 * t))[None, :, None]
    return face * (1 - alpha) + np.array(END_SHADE_COLOR, np.float32) / 255 * alpha


def bake_wall_atlas(shaded, steel, ribbed, door=None):
    """벽면·기둥·윗면과 닫힌 게이트를 한 장에 쌓는다. 영역은 `wall_mesh.ATLAS_ROWS`를 따른다."""
    from ferrial_drive.level.wall_mesh import ATLAS_ROWS, ATLAS_SIZE

    width, height = ATLAS_SIZE
    atlas = np.zeros((height, width, 3), np.float32)

    def region(name):
        top, bottom = ATLAS_ROWS[name]
        return atlas[top:bottom]

    region("face")[:] = bake_wall_bay(steel, ribbed, width, region("face").shape[0])
    region("pillar")[:] = bake_wall_pillar(steel, width, region("pillar").shape[0])
    region("cap")[:] = np.array((36, 42, 50), np.float32) / 255
    region("edge")[:] = np.array((156, 168, 184), np.float32) / 255
    region("gate_top")[:], region("door_top_lead")[:] = bake_door_top(shaded, door, width,
                                                                      region("gate_top").shape[0])
    gate_face = bake_gate_face(shaded, 128, region("gate_face").shape[0])
    region("gate_face")[:] = np.repeat(gate_face, 2, axis=1)
    region("door_lead")[:] = region("gate_face")
    if door is not None:
        art = door[DOOR_ROWS[0]:DOOR_ROWS[1]]
        for name, (left, right) in DOOR_COLUMNS.items():
            region(name)[:] = np.clip(area_resize(art[:, left:right], width, region(name).shape[0]), 0, 1)
    region("gate_end")[:] = shade_door_end(region("gate_face"))
    return with_alpha(atlas * 255)


def convex_mask(xs, ys, polygon):
    """격자의 표본 중 볼록 다각형 안의 칸. `xs`·`ys`는 표본의 월드 좌표다."""
    left = np.ones((len(ys), len(xs)), bool)
    right = left.copy()
    for (ax, ay), (bx, by) in zip(polygon, polygon[1:] + polygon[:1]):
        cross = (bx - ax) * (ys[:, None] - ay) - (by - ay) * (xs[None, :] - ax)
        left &= cross >= -1e-7
        right &= cross <= 1e-7
    return left | right


def gaussian_blur(image, sigma):
    """축별로 나눈 가우시안 흐림. 가장자리 값은 연장한다."""
    radius = max(1, round(sigma * 3))
    kernel = np.exp(-0.5 * (np.arange(-radius, radius + 1) / sigma) ** 2).astype(np.float32)
    kernel /= kernel.sum()
    for axis in (0, 1):
        padding = [(radius, radius) if other == axis else (0, 0) for other in (0, 1)]
        padded = np.pad(image, padding, mode="edge")
        result = np.zeros_like(image)
        for offset, weight in enumerate(kernel):
            window = [slice(None), slice(None)]
            window[axis] = slice(offset, offset + image.shape[axis])
            result += padded[tuple(window)] * weight
        image = result
    return image


def bake_lightmap(layout):
    """벽의 드리운 그림자와 벽 가까운 바닥의 음영. 색은 검정이고 알파가 어두운 정도다.

    움직이는 문의 그림자는 굽지 않고 실행 중에 문짝을 따라 그린다.
    모든 외곽 경계를 같은 높이의 벽으로 보고 `cast_m`만큼 그림자를 늘인다.
    """
    from ferrial_drive.level.lighting import lightmap_size

    settings = layout.lighting
    (columns, rows), (width_m, height_m) = lightmap_size(layout)
    step_x, step_y = width_m / (columns * LIGHT_SAMPLES), height_m / (rows * LIGHT_SAMPLES)
    cast_x, cast_y = settings["cast_m"][0] / step_x, settings["cast_m"][1] / step_y
    sample_pixels = settings["texel_pixels"] / LIGHT_SAMPLES
    reach = max(abs(cast_x), abs(cast_y), settings["ao_blur_pixels"] * 3 / sample_pixels)
    pad = int(reach) + 2
    xs = (np.arange(-pad, columns * LIGHT_SAMPLES + pad) + 0.5) * step_x
    ys = (np.arange(-pad, rows * LIGHT_SAMPLES + pad) + 0.5) * step_y
    floor = np.zeros((len(ys), len(xs)), bool)
    for zone in layout.zones:
        floor |= convex_mask(xs, ys, zone.polygon)
    solid = ~floor
    shadow = np.zeros_like(solid)
    steps = int(max(abs(cast_x), abs(cast_y))) + 1
    for index in range(1, steps + 1):
        shift = round(cast_y * index / steps), round(cast_x * index / steps)
        # 여백이 그림자 길이보다 커서 순환 이동의 반대쪽 값은 결과 범위에 들어오지 않는다.
        shadow |= np.roll(solid, shift, (0, 1))
    shadow = gaussian_blur(shadow.astype(np.float32), settings["shadow_blur_pixels"] / sample_pixels)
    occlusion = gaussian_blur(solid.astype(np.float32), settings["ao_blur_pixels"] / sample_pixels)
    occlusion = np.clip(occlusion * 2, 0, 1)
    light = (1 - settings["shadow_strength"] * shadow) * (1 - settings["ao_strength"] * occlusion)
    light = downsample(light[pad:-pad, pad:-pad, None], columns, rows)[..., 0]
    result = np.zeros((rows, columns, 4), np.uint8)
    result[..., 3] = np.clip((1 - light) * 255, 0, 255).round().astype(np.uint8)
    return result


def bake_hazard(pico):
    opacity = load_rgb(pico, SOURCE / "RoadLines022A/RoadLines022A_1K-JPG_Opacity.jpg")[..., :1]
    mask = downsample(opacity, *HAZARD_SIZE)
    dark = np.array((24, 25, 27), np.float32)
    return with_alpha(dark + (np.array(HAZARD_COLOR, np.float32) - dark) * mask)


def main():
    import pico2d.pico2d as pico

    OUTPUT.mkdir(parents=True, exist_ok=True)
    shaded = shade_material(pico, "DiamondPlate008C")
    for name, (brightness, tint) in DECKS.items():
        save_rgba(pico, OUTPUT / f"{name}.png", bake_deck(shaded, brightness, tint))
    save_rgba(pico, OUTPUT / "deck_end.png",
              bake_end_deck(load_rgb(pico, SOURCE / "Tiles140/Tiles140_1K-JPG_Color.jpg")))
    save_rgba(pico, OUTPUT / "hazard.png", bake_hazard(pico))
    save_rgba(pico, OUTPUT / "border.png", bake_border(shaded))
    save_rgba(pico, OUTPUT / "gate.png", bake_gate_track(shaded))
    door = None
    if DOOR_SOURCE.is_file():
        door = load_rgb(pico, DOOR_SOURCE)
        if door.shape[:2] != (1024, 1536):
            raise ValueError(f"자동문 원본 크기가 다르다: {door.shape[1]}x{door.shape[0]}")
    else:
        print(f"자동문 원본이 없어 절차 생성 문을 쓴다: {DOOR_SOURCE}")
    from ferrial_drive.level.layout import load_layout

    layout = load_layout(MAP_PATH)
    save_rgba(pico, layout.lighting["texture"], bake_lightmap(layout))
    save_rgba(pico, OUTPUT / "wall.png",
              bake_wall_atlas(shaded, shade_material(pico, "DiamondPlate008C"),
                              shade_material(pico, "CorrugatedSteel005"), door))
    print(OUTPUT)


if __name__ == "__main__":
    main()
