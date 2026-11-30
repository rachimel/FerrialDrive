"""타이틀 진입의 시간축. 모든 시각은 암막이 열리기 시작한 때부터의 초다."""


GRID_REVEAL_SECONDS = .70
LOGO_START_SECONDS = .30
LOGO_SECONDS = .45
MENU_START_SECONDS = .55
MENU_STAGGER_SECONDS = .04
MENU_SECONDS = .30
SLIDE_PIXELS = 20
# 이 시각부터 메뉴 입력을 받는다.
INPUT_READY_SECONDS = .85
VERSION_START_SECONDS = .85
VERSION_SECONDS = .25
DONE_SECONDS = 1.15


def _progress(seconds, start, duration):
    return min(1.0, max(0.0, (seconds - start) / duration))


def _arrive(seconds, start, duration):
    """(왼쪽 밀림 px, 불투명도 배율)."""
    amount = 1 - (1 - _progress(seconds, start, duration)) ** 3
    return -SLIDE_PIXELS * (1 - amount), amount


class TitleIntro:
    def __init__(self):
        self.seconds = DONE_SECONDS

    @property
    def active(self):
        return self.seconds < DONE_SECONDS

    def grid_reveal(self):
        return _progress(self.seconds, 0, GRID_REVEAL_SECONDS)

    def logo(self):
        return _arrive(self.seconds, LOGO_START_SECONDS, LOGO_SECONDS)

    def menu_item(self, order):
        """order는 위에서부터의 순번이다."""
        return _arrive(self.seconds, MENU_START_SECONDS + order * MENU_STAGGER_SECONDS, MENU_SECONDS)

    def version_opacity(self):
        return _progress(self.seconds, VERSION_START_SECONDS, VERSION_SECONDS)
