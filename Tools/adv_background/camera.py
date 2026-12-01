"""ADV 배경의 3D 좌표(s 길 방향, l 가로, h 높이, 단위 m)를 화면 화소로 투영한다."""
import math
from dataclasses import dataclass

from PIL import ImageFilter


@dataclass(frozen=True)
class Camera:
    """핀홀 카메라. 화면 값은 출력 화소, 장면 값은 m 단위다.

    기준 화면(base_size)에서 정한 화소 값은 출력 배율 rs를 곱해 쓴다.
    """

    base_width: int
    base_height: int
    width: int
    height: int
    supersample: int
    rs: float
    focal: float
    cx: float
    hy: float
    eye: float
    yaw: float
    near: float

    @classmethod
    def from_config(cls, config, output_width=None):
        """scene.json의 camera 항목에서 만든다. output_width를 주면 출력 가로를 덮어쓴다."""
        base_w, base_h = config["base_size"]
        out_w = int(output_width or config.get("output_width", base_w))
        rs = out_w / base_w
        base_f = float(config["focal_px"])
        base_cx, base_hy = (float(v) for v in config["center_px"])
        zoom = config.get("zoom")
        if zoom:
            k = float(zoom["k"])
            pivot, target = zoom["pivot"], zoom["target"]
            focal = base_f * k * rs
            cx = (target[0] + k * (base_cx - pivot[0])) * rs
            hy = (target[1] + k * (base_hy - pivot[1])) * rs
        else:
            focal, cx, hy = base_f * rs, base_cx * rs, base_hy * rs
        yaw = config["yaw"]
        yaw = math.atan(yaw["atan"][0] / yaw["atan"][1]) if isinstance(yaw, dict) else float(yaw)
        return cls(base_w, base_h, out_w, int(base_h * rs), int(config.get("supersample", 3)), rs,
                   focal, cx, hy, float(config["eye_m"]), yaw, float(config.get("near_m", 0.6)))

    def cam(self, s, l):
        """장면 (s, l)을 카메라 (가로 x, 깊이 z)로 돌린다."""
        return s * math.sin(self.yaw) + l * math.cos(self.yaw), s * math.cos(self.yaw) - l * math.sin(self.yaw)

    def depth(self, s, l):
        return self.cam(s, l)[1]

    def project(self, p):
        """장면 점 (s, l, h)의 화면 좌표(출력 화소)."""
        x, z = self.cam(p[0], p[1])
        return (self.cx + self.focal * x / z, self.hy - self.focal * (p[2] - self.eye) / z)

    def clip_near(self, pts, closed=True):
        """근평면(near) 앞쪽 부분만 남긴다. 닫힌 다각형과 선분을 모두 받는다."""
        out, n = [], len(pts)
        for i in range(n if closed else n - 1):
            a, b = pts[i], pts[(i + 1) % n]
            za, zb = self.cam(a[0], a[1])[1] - self.near, self.cam(b[0], b[1])[1] - self.near
            if za >= 0:
                out.append(a)
            if (za >= 0) != (zb >= 0):
                t = za / (za - zb)
                out.append(tuple(a[k] + (b[k] - a[k]) * t for k in range(3)))
        if not closed and self.cam(*pts[-1][:2])[1] >= self.near:
            out.append(pts[-1])
        return out

    def vanishing_point(self):
        """길 방향(s축) 평행선의 소실점."""
        return (self.cx + self.focal * math.tan(self.yaw), self.hy)

    def blur(self, radius):
        """기준 화면 화소로 적은 가우스 반경을 출력 배율에 맞춘다."""
        return ImageFilter.GaussianBlur(radius * self.rs)

    def odd(self, size):
        """필터 크기를 배율에 맞춘 홀수. 배율 1이면 그대로다."""
        value = size * self.rs
        k = int(round(value))
        if k % 2 == 0:
            k += 1 if value >= k else -1
        return max(3, k)
