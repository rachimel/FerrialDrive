"""기울어진 전술 지도를 겹마다 다른 폭으로 움직이며 지역별로 밝힌다."""

from math import cos, sin, tau

import numpy as np

from .title_map_pixels import (CROP_HEIGHT, CROP_LEFT, CROP_TOP, CROP_WIDTH, MAP_HEIGHT, MAP_WIDTH, SPOTS,
                               build_map)
from .title_textures import create_texture, draw_mesh, grid_indices


TILT_RADIANS = -.47
# 화면에서 지도의 중심이 놓이는 가로·세로 비율.
ANCHOR_RATIO = (.62, .5)
# 시점 이동의 폭(지도 px)과 각속도(rad/s).
PAN_PIXELS, PAN_RATES = (230, 150), (.021, .017)
ZOOM_BASE, ZOOM_SWING, ZOOM_RATE = 1.04, .05, .035
# 겹의 깊이. 클수록 많이 움직인다.
WIRE_DEPTH, BLOCK_DEPTH = .92, 1.08
# 밝기 격자의 칸 수.
LIGHT_COLUMNS, LIGHT_ROWS = 56, 43
# 지역이 한 번 밝아졌다 어두워지는 시간의 범위(초)와, 내쉰 때의 밝기.
BREATH_PERIOD_SECONDS = (5.0, 7.2)
BREATH_LOW = .25
# 지역 반경의 배율과 느리게 흔들리는 폭.
SPOT_RADIUS_BASE, SPOT_RADIUS_SWING = 1.25, .25
# 지도를 가로지르는 탐색 띠의 속도(지도 px/s)·폭·세기. 앞머리의 비율만큼에서 가장 밝다.
SWEEP_SPEED, SWEEP_WIDTH, SWEEP_STRENGTH, SWEEP_PEAK = 150, 460, .62, .94
SWEEP_LEAD = 420
# 네온 두 겹과 번짐의 불투명도, 항상 남는 옅은 번짐.
NEON_OPACITY, SOFT_OPACITY = .52, .09
NEON_LAYERS = ("glow", "glow", "bloom")
# 스캔 파문이 지날 때 지역 밝기에 더하는 양.
RIPPLE_GAIN = .80
# 화면 가장자리 감광의 중심 비율, 안쪽·바깥 반경 비율과 (반경 위치, 불투명도).
EDGE_CENTER_RATIO, EDGE_INNER_RATIO, EDGE_OUTER_RATIO = (.64, .48), .2, .62
EDGE_STOPS = ((0.0, 0.0), (.66, .2), (1.0, .72))
EDGE_SEGMENTS = 64


def _rgb(color):
    return np.array([int(color.removeprefix("#")[index:index + 2], 16) for index in (0, 2, 4)])


def breath(angle):
    """0~1의 숨쉬기 곡선. 어두운 쪽에 조금 더 머물고 끊김 없이 차오른다(라디안)."""
    return (np.exp(np.sin(angle)) - np.exp(-1)) / (np.e - np.exp(-1))


class TitleMap:
    def __init__(self):
        self.textures = None
        self.indices = grid_indices(LIGHT_COLUMNS, LIGHT_ROWS)
        u, v = np.meshgrid(np.linspace(0, 1, LIGHT_COLUMNS + 1), np.linspace(0, 1, LIGHT_ROWS + 1))
        self.uv = np.stack((u.ravel(), v.ravel()), 1)
        self.points = self.uv * (CROP_WIDTH, CROP_HEIGHT) + (CROP_LEFT, CROP_TOP)

    def _prepare(self, p):
        layers = build_map()
        textures = {}
        try:
            textures["wires"] = create_texture(p, layers.wires)
            textures["blocks"] = create_texture(p, layers.blocks)
            for name in ("glow", "soft", "bloom"):
                textures[name] = create_texture(p, getattr(layers, name), additive=True)
        except BaseException:
            for texture in textures.values():
                p.SDL_DestroyTexture(texture)
            raise
        self.textures = textures

    def light_levels(self, seconds):
        """지도 격자 꼭짓점의 0~1 밝기. 지역마다 다른 박자로 숨 쉬고 탐색 띠가 지나간다."""
        x, y = self.points[:, 0], self.points[:, 1]
        remain = np.ones(len(x))
        shortest, longest = BREATH_PERIOD_SECONDS
        for index, (spot_x, spot_y, radius) in enumerate(SPOTS):
            period = shortest + (index * .618 % 1) * (longest - shortest)
            amount = BREATH_LOW + (1 - BREATH_LOW) * float(breath(seconds * tau / period + index * 2.3))
            reach = radius * (SPOT_RADIUS_BASE + SPOT_RADIUS_SWING * sin(seconds * .11 + index))
            remain *= 1 - amount * np.clip(1 - np.hypot(x - spot_x, y - spot_y) / reach, 0, 1)
        head = (seconds * SWEEP_SPEED) % (MAP_WIDTH + 1600) - 800
        position = (x - (head - SWEEP_LEAD)) / SWEEP_WIDTH
        band = np.where((position >= 0) & (position <= SWEEP_PEAK), position / SWEEP_PEAK,
                        np.where((position > SWEEP_PEAK) & (position <= 1), (1 - position) / (1 - SWEEP_PEAK), 0))
        return 1 - remain * (1 - band * SWEEP_STRENGTH)

    @staticmethod
    def project(points, width, height, seconds, depth, zoom):
        """지도 좌표를 화면 좌표로 옮긴다."""
        scale = (ZOOM_BASE + ZOOM_SWING * sin(seconds * ZOOM_RATE)) * (1 + (depth - 1) * .16) * zoom
        pan = np.array((sin(seconds * PAN_RATES[0]) * PAN_PIXELS[0], cos(seconds * PAN_RATES[1]) * PAN_PIXELS[1]))
        moved = (points - (MAP_WIDTH / 2, MAP_HEIGHT / 2) + pan * depth) * scale
        c, s = cos(TILT_RADIANS), sin(TILT_RADIANS)
        turned = moved @ np.array(((c, s), (-s, c)))
        turned += (1920 * ANCHOR_RATIO[0], 1080 * ANCHOR_RATIO[1])
        return turned * (width / 1920, height / 1080)

    def _layer(self, r, name, positions, color, alpha):
        colors = np.empty((len(self.uv), 4), np.uint8)
        colors[:, :3] = color
        colors[:, 3] = np.round(np.clip(alpha, 0, 1) * 255)
        draw_mesh(r, self.textures[name], positions, self.uv, colors, self.indices)

    def draw(self, r, width, height, seconds, zoom=1.0, *, wire, glow, block, ripples=None):
        if self.textures is None:
            self._prepare(r.pico)
        levels = self.light_levels(seconds)
        flat_positions = self.project(self.points, width, height, seconds, WIRE_DEPTH, zoom)
        if ripples is not None and ripples.active:
            # 파문은 기준 화면 좌표에서 계산해 해상도와 무관하게 같은 위치를 지난다.
            reference = self.project(self.points, 1920, 1080, seconds, WIRE_DEPTH, zoom)
            levels = np.clip(levels + ripples.levels(reference) * RIPPLE_GAIN, 0, 1)
        neon = np.round(_rgb(glow) * .6 + _rgb(wire) * .4)
        full = np.ones(len(self.uv))
        self._layer(r, "wires", flat_positions, _rgb(wire), full)
        self._layer(r, "soft", flat_positions, neon, full * SOFT_OPACITY)
        self._layer(r, "blocks", self.project(self.points, width, height, seconds, BLOCK_DEPTH, zoom),
                    _rgb(block), full)
        # 네온은 상자 위에 두 번 더하고 번짐을 한 번 더한다.
        for name in NEON_LAYERS:
            self._layer(r, name, flat_positions, neon, levels * NEON_OPACITY)
        self._draw_edge(r, width, height)

    @staticmethod
    def _draw_edge(r, width, height):
        """화면 가장자리를 어둡게 눌러 시선을 모은다."""
        cx, cy = width * EDGE_CENTER_RATIO[0], height * EDGE_CENTER_RATIO[1]
        inner, outer = height * EDGE_INNER_RATIO, width * EDGE_OUTER_RATIO
        stops = [(inner + (outer - inner) * position, opacity) for position, opacity in EDGE_STOPS]
        stops.append((outer * 2.2, stops[-1][1]))
        directions = [(cos(tau * i / EDGE_SEGMENTS), sin(tau * i / EDGE_SEGMENTS)) for i in range(EDGE_SEGMENTS + 1)]
        for (near, first), (far, second) in zip(stops, stops[1:]):
            dim, dark = r.rgba("#000000", first), r.rgba("#000000", second)
            for (ax, ay), (bx, by) in zip(directions, directions[1:]):
                points = ((cx + ax * near, cy + ay * near), (cx + ax * far, cy + ay * far),
                          (cx + bx * far, cy + by * far), (cx + bx * near, cy + by * near))
                r._geometry_polygon(points, dim, colors=(dim, dark, dark, dim))

    def close(self, p):
        if self.textures is not None:
            for texture in self.textures.values():
                p.SDL_DestroyTexture(texture)
            self.textures = None
