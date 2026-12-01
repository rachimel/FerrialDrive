"""3D 좌표에서 다각형과 필압 선을 그리는 레이어 캔버스."""
import math
from dataclasses import dataclass

from PIL import Image, ImageDraw


@dataclass(frozen=True)
class LineStyle:
    """선화 규칙. depth_bands는 (깊이 상한 m, 기준 화면 굵기 px) 순서이며 마지막 이후는 far_width."""

    ink: tuple = (42, 36, 44)
    depth_bands: tuple = ((8.0, 4.6), (24.0, 2.5))
    far_width: float = 1.1
    samples: int = 28
    heavy_bottom: float = 1.3

    @classmethod
    def from_config(cls, config):
        if not config:
            return cls()
        default = cls()
        return cls(tuple(config.get("ink", default.ink)),
                   tuple(tuple(band) for band in config.get("depth_bands", default.depth_bands)),
                   float(config.get("far_width", default.far_width)),
                   int(config.get("samples", default.samples)),
                   float(config.get("heavy_bottom", default.heavy_bottom)))

    def depth_width(self, z):
        """카메라 깊이 z(m)의 기본 선 굵기(기준 화면 px)."""
        for limit, width in self.depth_bands:
            if z < limit:
                return width
        return self.far_width


class Canvas:
    """supersample 배율로 그린 뒤 출력 크기로 줄이는 RGBA 캔버스.

    img(PIL 이미지)와 d(ImageDraw)는 공개 속성이다. 화면 직접 그리기는 출력 화소에 supersample을 곱해 쓴다.
    """

    def __init__(self, camera, style=None):
        self.camera = camera
        self.style = style or LineStyle()
        self.img = Image.new("RGBA", (camera.width * camera.supersample, camera.height * camera.supersample))
        self.d = ImageDraw.Draw(self.img)

    def screen(self, pts, color):
        """출력 화소 좌표 다각형을 채운다."""
        s = self.camera.supersample
        if len(pts) > 2:
            self.d.polygon([(x * s, y * s) for x, y in pts], fill=color)

    def poly(self, pts, color):
        """장면 좌표 다각형을 근평면에서 자르고 채운다."""
        self.screen([self.camera.project(p) for p in self.camera.clip_near(pts)], color)

    def stroke(self, a, b, width=None, color=None):
        """필압 선: 양 끝은 가늘게, 기본 굵기는 카메라 거리 구간."""
        camera, style = self.camera, self.style
        color = style.ink if color is None else color
        seg = camera.clip_near([a, b], closed=False)
        if len(seg) < 2:
            return
        a, b = seg[0], seg[-1]
        n = style.samples
        pts, ws = [], []
        for i in range(n + 1):
            t = i / n
            p = tuple(a[k] + (b[k] - a[k]) * t for k in range(3))
            base = (width if width else style.depth_width(camera.cam(p[0], p[1])[1])) * camera.rs
            pts.append(camera.project(p))
            ws.append(base * (.45 + .55 * math.sin(math.pi * (.04 + .92 * t)) ** .4))
        left, right = [], []
        for i, (x, y) in enumerate(pts):
            x0, y0 = pts[max(i - 1, 0)]
            x1, y1 = pts[min(i + 1, n)]
            m = math.hypot(x1 - x0, y1 - y0) or 1
            nx, ny = -(y1 - y0) / m, (x1 - x0) / m
            left.append((x + nx * ws[i] / 2, y + ny * ws[i] / 2))
            right.append((x - nx * ws[i] / 2, y - ny * ws[i] / 2))
        self.screen(left + right[::-1], tuple(color) + (255,))

    def outline(self, pts, width=None, heavy_bottom=None, color=None):
        """닫힌 윤곽. 가장 낮은 수평 모서리(그늘 쪽)는 heavy_bottom배 굵게 긋는다."""
        heavy = self.style.heavy_bottom if heavy_bottom is None else heavy_bottom
        low = min(p[2] for p in pts)
        for a, b in zip(pts, pts[1:] + pts[:1]):
            w = width if width else self.style.depth_width(self.camera.cam(*a[:2])[1])
            self.stroke(a, b, w * (heavy if a[2] == b[2] == low else 1), color)

    def done(self):
        """출력 크기 이미지."""
        return self.img.resize((self.camera.width, self.camera.height), Image.LANCZOS)


def rgba(color, alpha=255):
    return tuple(color) + (alpha,)


def quad(l, s0, s1, h0, h1):
    """l 평면 위의 사각형(s0~s1, 높이 h0~h1)."""
    return [(s0, l, h0), (s1, l, h0), (s1, l, h1), (s0, l, h1)]
