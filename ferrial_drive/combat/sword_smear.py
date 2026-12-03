"""한 프레임에 칼날이 쓸고 간 면을 덩어리(스미어)로 만드는 순수 계산. 창·렌더러를 만들지 않는다."""

from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class SmearSettings:
    min_sweep_pixels: float = 28
    opacity: float = .5
    core_opacity: float = .85
    previous_opacity: float = .4
    color: str = "#E8FBFF"

    @classmethod
    def load(cls, row):
        settings = cls(**row)
        if (not all(isfinite(v) and v >= 0 for v in (settings.min_sweep_pixels, settings.opacity,
                                                     settings.core_opacity, settings.previous_opacity))
                or max(settings.opacity, settings.core_opacity, settings.previous_opacity) > 1):
            raise ValueError("스미어 거리는 0 이상, 불투명도는 0~1이어야 한다.")
        return settings


def frame_sweep(sections, *, length_scale=1.0):
    """이번 프레임의 칼날 표본을 시간 순서의 (손잡이 쪽, 칼끝) 쌍 목록으로 묶는다.

    판정 표본은 에너지 레벨의 범위 배율로 늘어나 있다. length_scale로 실제 칼날 길이에 맞춘다.
    """
    if not sections:
        return ()
    cut = lambda root, tip: (root, root + (tip - root) * length_scale)
    points = [cut(sections[0].root_a, sections[0].tip_a)]
    points.extend(cut(section.root_b, section.tip_b) for section in sections)
    return tuple(points)


def smear_triangles(sweep, settings, *, scale=1.0, to_screen=lambda point: (point.x, point.y)):
    """쓸고 간 면을 renderer.triangles 형식으로 만든다. 칼끝 이동이 짧으면 빈 목록이다.

    칼날 중간에서 나눠 칼끝 쪽은 core_opacity, 손잡이 쪽은 opacity로 그린다. scale은 잔상용 전체 배율이다.
    """
    if len(sweep) < 2 or scale <= 0:
        return []
    travel = sum((b[1] - a[1]).length for a, b in zip(sweep, sweep[1:]))
    if travel < settings.min_sweep_pixels:
        return []
    triangles = []
    for (root_a, tip_a), (root_b, tip_b) in zip(sweep, sweep[1:]):
        mid_a, mid_b = (root_a + tip_a) * .5, (root_b + tip_b) * .5
        for (inner_a, outer_a, inner_b, outer_b), alpha in (((root_a, mid_a, root_b, mid_b), settings.opacity),
                                                            ((mid_a, tip_a, mid_b, tip_b), settings.core_opacity)):
            a, b, c, d = (tuple(to_screen(p)) for p in (inner_a, outer_a, outer_b, inner_b))
            triangles.append((a, b, c, settings.color, alpha * scale))
            triangles.append((a, c, d, settings.color, alpha * scale))
    return triangles
