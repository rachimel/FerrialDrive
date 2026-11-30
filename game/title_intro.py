"""타이틀 진입의 시간축. 모든 시각은 중앙선이 열리기 시작한 때부터의 초다."""


# 중앙선에서 위아래로 열리는 시간과, 뒤따르는 마지막 층의 지연.
OPEN_SECONDS = .82
LAYER_DELAY_SECONDS = .19
TRANSITION_SECONDS = OPEN_SECONDS + LAYER_DELAY_SECONDS
# 열리기 직전에 프로젝트 문구가 중앙선으로 눌리는 시간.
PRESS_SECONDS = .22
GRID_ZOOM = 1.09
GRID_ZOOM_SECONDS = 1.30
LOGO_SCAN_START_SECONDS = .58
LOGO_SCAN_SECONDS = .60
# 스캔선이 지난 줄이 제자리로 맞춰지는 시간.
LOGO_SETTLE_SECONDS = .30
MENU_START_SECONDS = .50
MENU_STAGGER_SECONDS = .05
MENU_SECONDS = .42
MENU_SLIDE_PIXELS = 54
# 이 시각부터 메뉴 입력을 받는다.
INPUT_READY_SECONDS = 1.00
VERSION_START_SECONDS = .95
VERSION_SECONDS = .30
DONE_SECONDS = 1.55


def _progress(seconds, start, duration):
    return min(1.0, max(0.0, (seconds - start) / duration))


def _ease_out(value):
    return 1 - (1 - value) ** 3


def _ease_in_out(value):
    return 4 * value ** 3 if value < .5 else 1 - (-2 * value + 2) ** 3 / 2


def open_amount(seconds):
    """열린 높이의 비율(EaseInOutQuint)."""
    value = _progress(seconds, 0, OPEN_SECONDS)
    return 16 * value ** 5 if value < .5 else 1 - (-2 * value + 2) ** 5 / 2


class TitleIntro:
    def __init__(self):
        self.seconds = DONE_SECONDS

    @property
    def active(self):
        return self.seconds < DONE_SECONDS

    def grid_zoom(self):
        amount = _ease_out(_progress(self.seconds, 0, GRID_ZOOM_SECONDS))
        # 끝에서는 정확히 1이 되어 격자가 원래 좌표를 그대로 쓴다.
        return 1 + (GRID_ZOOM - 1) * (1 - amount)

    def logo_sweep(self):
        """로고 스캔선의 위에서 아래까지 진행률."""
        return _ease_in_out(_progress(self.seconds, LOGO_SCAN_START_SECONDS, LOGO_SCAN_SECONDS))

    def menu_item(self, order):
        """위에서부터의 순번에 대한 (왼쪽 밀림 px, 불투명도 배율)."""
        value = _progress(self.seconds, MENU_START_SECONDS + order * MENU_STAGGER_SECONDS, MENU_SECONDS)
        amount = 1.0 if value >= 1 else 1 - 2 ** (-10 * value) if value > 0 else 0.0
        return -MENU_SLIDE_PIXELS * (1 - amount), amount

    def version_opacity(self):
        return _progress(self.seconds, VERSION_START_SECONDS, VERSION_SECONDS)
