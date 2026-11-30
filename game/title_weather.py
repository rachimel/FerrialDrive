"""전술 지도 위를 흐르는 낮은 안개와 지나가는 구름.

길이와 속도는 1920×1080 기준 px, px/s다. 가로·세로로 이어 붙는 잡음 이미지를 반복해 흘린다.
"""

from dataclasses import dataclass

import numpy as np
from PIL import Image

from .title_textures import create_texture, draw_mesh, grid_indices


NOISE_WIDTH, NOISE_HEIGHT = 512, 256


@dataclass(frozen=True)
class Sheet:
    name: str
    seed: int
    cells: int
    octaves: int
    # 잡음값이 low 아래면 투명, high 위면 불투명이다.
    low: float
    high: float
    scale: float
    velocity: tuple
    offset: tuple
    opacity: float
    hover_gain: float
    shadow: bool = False


# 아래에서 위 순서로 그린다. 구름 그림자는 같은 모양을 왼쪽 위로 비켜 둔다.
SHEETS = (
    Sheet("fog_far", 3, 3, 5, .38, .78, 4.6, (17, 3), (0, 0), .075, .04),
    Sheet("fog_near", 11, 4, 5, .46, .82, 2.5, (-31, 6), (900, 0), .055, .03),
    Sheet("cloud_shadow", 23, 2, 6, .52, .76, 4.2, (38, 11), (-150, -130), .58, 0, shadow=True),
    Sheet("cloud_far", 41, 3, 6, .54, .80, 2.6, (20, 7), (500, 0), .05, .02),
    Sheet("cloud", 23, 2, 6, .52, .76, 4.2, (38, 11), (0, 0), .15, .05),
)
# 아래쪽에 고이는 옅은 안개의 시작 높이 비율과 불투명도.
POOL_TOP_RATIO, POOL_OPACITY, POOL_HOVER_GAIN = .60, .035, .03


def tile_noise(seed, cells, octaves):
    """0~1의 이어 붙는 값 잡음. (높이, 너비) 배열."""
    rng = np.random.default_rng(seed)
    result = np.zeros((NOISE_HEIGHT, NOISE_WIDTH))
    amplitude, total = 1.0, 0.0
    for octave in range(octaves):
        columns, rows = (cells * 2) << octave, cells << octave
        lattice = rng.random((rows, columns))

        def axis(size, count):
            position = np.arange(size) / size * count
            first = position.astype(int)
            part = position - first
            return first % count, (first + 1) % count, part * part * (3 - 2 * part)

        x0, x1, tx = axis(NOISE_WIDTH, columns)
        y0, y1, ty = axis(NOISE_HEIGHT, rows)
        top = lattice[y0][:, x0] * (1 - tx) + lattice[y0][:, x1] * tx
        bottom = lattice[y1][:, x0] * (1 - tx) + lattice[y1][:, x1] * tx
        result += (top * (1 - ty[:, None]) + bottom * ty[:, None]) * amplitude
        total += amplitude
        amplitude *= .55
    return result / total


def noise_image(sheet):
    value = np.clip((tile_noise(sheet.seed, sheet.cells, sheet.octaves) - sheet.low) / (sheet.high - sheet.low), 0, 1)
    alpha = Image.fromarray(np.round(value * value * (3 - 2 * value) * 255).astype(np.uint8))
    image = Image.new("RGBA", alpha.size, "white")
    image.putalpha(alpha)
    return image


def _rgb(color):
    value = color.removeprefix("#")
    return np.array([int(value[index:index + 2], 16) for index in (0, 2, 4)])


class TitleWeather:
    def __init__(self):
        self.textures = None
        self.indices = grid_indices(1, 1)
        self.uv = np.array(((0, 0), (1, 0), (0, 1), (1, 1)), float)

    def _prepare(self, p):
        textures = {}
        try:
            for sheet in SHEETS:
                textures[sheet.name] = create_texture(p, noise_image(sheet))
        except BaseException:
            for texture in textures.values():
                p.SDL_DestroyTexture(texture)
            raise
        self.textures = textures

    def draw(self, r, width, height, seconds, *, soft, block, hover=0.0):
        if self.textures is None:
            self._prepare(r.pico)
        # 부드러운 입자색과 발광색의 중간색.
        color = np.round(_rgb(soft) * .35 + _rgb(block) * .65).astype(np.uint8)
        sx, sy = width / 1920, height / 1080
        for sheet in SHEETS:
            tile_width, tile_height = NOISE_WIDTH * sheet.scale, NOISE_HEIGHT * sheet.scale
            left = -((seconds * sheet.velocity[0] + sheet.offset[0]) % tile_width)
            top = -((seconds * sheet.velocity[1] + sheet.offset[1]) % tile_height)
            colors = np.empty((4, 4), np.uint8)
            colors[:, :3] = 0 if sheet.shadow else color
            colors[:, 3] = round(255 * min(1.0, sheet.opacity + sheet.hover_gain * hover))
            y = top
            while y < 1080:
                x = left
                while x < 1920:
                    corners = np.array(((x, y), (x + tile_width, y), (x, y + tile_height),
                                        (x + tile_width, y + tile_height))) * (sx, sy)
                    draw_mesh(r, self.textures[sheet.name], corners, self.uv, colors, self._quad())
                    x += tile_width
                y += tile_height
        tint = (*(int(value) for value in color), round(255 * (POOL_OPACITY + POOL_HOVER_GAIN * hover)))
        clear = (*tint[:3], 0)
        points = ((0, height * POOL_TOP_RATIO), (width, height * POOL_TOP_RATIO), (width, height), (0, height))
        r._geometry_polygon(points, tint, colors=(clear, clear, tint, tint))

    @staticmethod
    def _quad():
        # 꼭짓점 순서가 왼쪽 위·오른쪽 위·왼쪽 아래·오른쪽 아래인 사각형.
        return np.array((0, 1, 3, 0, 3, 2), np.intc)

    def close(self, p):
        if self.textures is not None:
            for texture in self.textures.values():
                p.SDL_DestroyTexture(texture)
            self.textures = None
