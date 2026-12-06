"""조작 데모 팝업(큰 팝업·연습 카드)의 등장·퇴장 진행. 시간을 초 단위로 받으며 게임 상태를 읽지 않는다.

등장은 요소마다 지연을 두고 차례로 켠다. 위에서 내려오는 요소(`down`)·왼쪽에서 들어오는 요소(`left`)·
오른쪽에서 들어오는 요소(`right`)가 있다. 퇴장은 모든 요소가 함께 짧게 빠진다. 그리기는 요소마다
`Reveal.part(지연, 방향)`의 (투명도, x 이동, y 이동)을 적용한다.
"""

from dataclasses import dataclass
from math import isfinite

ENTER_ALPHA_SECONDS = 0.22
ENTER_MOVE_SECONDS = 0.34
EXIT_ALPHA_SECONDS = 0.16
EXIT_MOVE_SECONDS = 0.20
# 방향별 시작 위치와 끝 위치의 이동량(캔버스 px). 등장은 이 값에서 0으로, 퇴장은 0에서 이 값으로 움직인다.
ENTER_OFFSETS = {"down": (0, -24), "left": (-64, 0), "right": (48, 0), None: (0, 0)}
EXIT_OFFSETS = {"down": (0, -12), "left": (-32, 0), "right": (32, 0), None: (0, 0)}
# 큰 팝업 요소의 지연(초)
MODAL_DELAYS = {"shade": 0.0, "panel": 0.0, "number": 0.04, "title": 0.11, "video": 0.15, "description": 0.23,
                "rows": 0.29, "button": 0.47}
ROW_STAGGER_SECONDS = 0.06
# 연습 카드 요소의 지연(초)
CARD_DELAYS = {"panel": 0.0, "video": 0.08, "rows": 0.14}


def _clamp(value):
    return max(0.0, min(1.0, value))


def _ease_out(value):
    return 1 - (1 - _clamp(value)) ** 3


@dataclass(frozen=True)
class Reveal:
    """한 프레임의 등장·퇴장 상태. `leaving`이 None이면 등장 중(또는 완료)이다."""

    time_seconds: float
    leaving_seconds: float = None

    def part(self, delay_seconds=0.0, side=None):
        """(투명도 0~1, x 이동, y 이동). 요소의 그리기 좌표에 이동을 더하고 투명도를 곱한다."""
        if self.leaving_seconds is not None:
            alpha = 1 - _clamp(self.leaving_seconds / EXIT_ALPHA_SECONDS)
            move = _clamp(self.leaving_seconds / EXIT_MOVE_SECONDS) ** 2
            dx, dy = EXIT_OFFSETS[side]
            return alpha, dx * move, dy * move
        elapsed = self.time_seconds - delay_seconds
        alpha = _clamp(elapsed / ENTER_ALPHA_SECONDS)
        remain = 1 - _ease_out(elapsed / ENTER_MOVE_SECONDS)
        dx, dy = ENTER_OFFSETS[side]
        return alpha, dx * remain, dy * remain


FULL = Reveal(1e9)


@dataclass(frozen=True)
class LessonShot:
    """한 층이 보여 줄 수업. 퇴장하는 동안에는 마지막 값을 그대로 그린다."""

    lesson: object
    clip: object
    seconds: float
    practiced: frozenset = frozenset()


class _Layer:
    def __init__(self):
        self.reset()

    def reset(self):
        self.shot = None
        self.time_seconds = 0.0
        self.leaving_seconds = None

    def update(self, seconds, shot):
        if shot is not None:
            if self.shot is None or self.shot.lesson.lesson_id != shot.lesson.lesson_id:
                self.time_seconds = 0.0
            self.shot, self.leaving_seconds = shot, None
            self.time_seconds += seconds
        elif self.shot is not None:
            self.leaving_seconds = (self.leaving_seconds or 0.0) + seconds
            if self.leaving_seconds >= max(EXIT_ALPHA_SECONDS, EXIT_MOVE_SECONDS):
                self.reset()

    @property
    def visible(self):
        return self.shot is not None

    @property
    def reveal(self):
        return Reveal(self.time_seconds, self.leaving_seconds)


class LessonMotion:
    """큰 팝업과 연습 카드 두 층의 등장·퇴장. 큰 팝업이 나가는 동안 카드는 기다린다."""

    def __init__(self):
        self.modal = _Layer()
        self.card = _Layer()

    def reset(self):
        self.modal.reset()
        self.card.reset()

    def update(self, seconds, modal, card):
        """`modal`·`card`는 지금 보여야 할 LessonShot 또는 None이다."""
        if not isfinite(seconds) or seconds < 0:
            raise ValueError("경과 시간은 0 이상의 유한한 초다.")
        modal_was_visible = self.modal.visible
        self.modal.update(seconds, modal)
        # 큰 팝업이 남아 있는 동안은 카드를 띄우지 않는다. 큰 팝업이 다 나간 뒤에 들어오며,
        # 큰 팝업이 보이던 프레임의 시간은 카드의 등장 시계에 넣지 않는다.
        self.card.update(0.0 if modal_was_visible else seconds, None if self.modal.visible else card)
