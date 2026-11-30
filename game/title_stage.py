"""타이틀 배경 위에 번갈아 나타나는 컨셉 실루엣.

좌표와 길이는 1920×1080 기준 px, 시간은 초다. 컨셉 이미지는 `python -m automate.title_silhouette`가
만든 로컬 파일이며 없으면 아무것도 그리지 않는다.
"""

from math import cos, sin, tau
from pathlib import Path

from ferrial_drive.animation import smooth_step
from ferrial_drive.ui.components import Rect


FIGURE_DIRECTORY = Path(__file__).resolve().parents[1] / "data/runtime/images/ui/title_concepts"
# 실루엣의 가로 중심, 아래 끝 높이, 최대 폭, 표시 높이.
FIGURE_CENTER_X, FIGURE_BOTTOM_Y, FIGURE_MAX_WIDTH, FIGURE_HEIGHT = 1340, 1000, 1100, 900
FIGURE_OPACITY = .84
# 그림이 보이는 동안 뒤쪽 배경을 누르는 타원의 중심·반경과 중심 불투명도.
BACKDROP_CENTER, BACKDROP_RADIUS, BACKDROP_OPACITY = (1340, 560), (600, 590), .78
BACKDROP_SEGMENTS = 48
# 한 장은 나타나기 → 머무르기 → 사라지기 순서이며 다음 장은 앞 장이 사라진 뒤에 나타난다.
FADE_IN_SECONDS, HOLD_SECONDS, FADE_OUT_SECONDS = 1.4, 6.0, 1.2
# 나타나는 동안 아래에서 올라오는 거리.
FIGURE_RISE_PIXELS = 14


def _clamp(value):
    return min(1.0, max(0.0, value))


def slide_state(seconds, count):
    """(표시할 순번, 0~1 불투명도). 한 장뿐이면 처음에만 나타나고 계속 머문다."""
    if count <= 0:
        return None, 0.0
    if count == 1:
        return 0, smooth_step(_clamp(seconds / FADE_IN_SECONDS))
    period = FADE_IN_SECONDS + HOLD_SECONDS + FADE_OUT_SECONDS
    index = int(seconds // period) % count
    local = seconds % period
    appear = smooth_step(_clamp(local / FADE_IN_SECONDS))
    leave = smooth_step(_clamp((local - FADE_IN_SECONDS - HOLD_SECONDS) / FADE_OUT_SECONDS))
    return index, appear * (1 - leave)


class TitleStage:
    def __init__(self, figure_directory=FIGURE_DIRECTORY):
        self.figures = tuple(sorted(Path(figure_directory).glob("*.png")))

    @staticmethod
    def _backdrop(r, sx, sy, amount):
        center = r.rgba("#04060A", BACKDROP_OPACITY * amount)
        clear = (*center[:3], 0)
        (cx, cy), (rx, ry) = BACKDROP_CENTER, BACKDROP_RADIUS
        ring = [((cx + cos(tau * i / BACKDROP_SEGMENTS) * rx) * sx, (cy + sin(tau * i / BACKDROP_SEGMENTS) * ry) * sy)
                for i in range(BACKDROP_SEGMENTS + 1)]
        for first, second in zip(ring, ring[1:]):
            r._geometry_polygon(((cx * sx, cy * sy), first, second), center, colors=(center, clear, clear))

    def draw_figure(self, r, width, height, seconds, *, tint):
        index, amount = slide_state(seconds, len(self.figures))
        if index is None or amount <= 0:
            return
        path = self.figures[index]
        r.preload_image(path)
        _, source_width, source_height = r._image_entry(path)
        scale = min(FIGURE_HEIGHT / source_height, FIGURE_MAX_WIDTH / source_width)
        sx, sy = width / 1920, height / 1080
        self._backdrop(r, sx, sy, amount)
        draw_width, draw_height = source_width * scale * sx, source_height * scale * sy
        rise = FIGURE_RISE_PIXELS * (1 - amount) * sy
        target = Rect(FIGURE_CENTER_X * sx - draw_width / 2, FIGURE_BOTTOM_Y * sy - draw_height + rise,
                      draw_width, draw_height)
        r.image(path, target, FIGURE_OPACITY * amount, tint=tint,
                source_rect=Rect(0, 0, source_width, source_height), preserve_aspect=False)
