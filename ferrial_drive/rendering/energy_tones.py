"""에너지색에서 명중 효과의 외곽·본체·중심·옅은 색을 만든다."""

from colorsys import hsv_to_rgb, rgb_to_hsv
from functools import lru_cache


@lru_cache(maxsize=64)
def energy_tones(color):
    """HUD 에너지색은 옅어서 흙바닥에 묻힌다. 색상은 유지하고 채도를 올린다."""
    rgb = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    hue, saturation, _ = rgb_to_hsv(*rgb)

    def make(amount, value):
        # 무채색 입력에는 색을 새로 만들지 않는다.
        amount = min(1, amount) if saturation >= .02 else 0
        return tuple(round(255 * channel) for channel in hsv_to_rgb(hue, amount, value))

    return dict(glow=make(max(.78, saturation), .95), body=make(max(.55, saturation), 1.),
                core=(255, 255, 255), pale=make(.22, 1.))
