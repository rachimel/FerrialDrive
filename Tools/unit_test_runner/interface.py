"""Pico2D 도구 창 설정."""


from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class WindowSpec:
    width: int = 1280
    height: int = 720
    title: str = "Unit Test Runner"
    frames_per_second: float = 60

    def __post_init__(self):
        if not isinstance(self.width, int) or not isinstance(self.height, int):
            raise ValueError("창 크기는 정수 픽셀이어야 한다.")
        if self.width <= 0 or self.height <= 0:
            raise ValueError("창 크기는 양수여야 한다.")
        if not isfinite(self.frames_per_second) or self.frames_per_second <= 0:
            raise ValueError("초당 프레임 수는 양수인 유한한 값이어야 한다.")
