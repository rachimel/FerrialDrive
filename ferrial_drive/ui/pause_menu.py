"""전투 화면 위에 타이틀과 같은 로고와 세로 메뉴를 표시한다."""

from ferrial_drive.ui.components import Rect
from .title_menu import draw_title_menu


def draw_pause_menu(view, opacity, input_state, hover_amounts):
    config = view.config
    view.renderer.rect(Rect(0, 0, config.window["width"], config.window["height"]),
                       config.colors["background"], opacity * config.data["pause"]["dim_opacity"])
    draw_title_menu(view, opacity, 0, input_state, 0, hover_amounts, scene="pause")
