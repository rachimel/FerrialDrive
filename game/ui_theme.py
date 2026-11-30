"""본편 UI 테마의 색 데이터를 읽고 HUD·메뉴·타이틀·ADV가 쓰는 색으로 연결한다."""

from functools import lru_cache
import json
from pathlib import Path

from ferrial_drive.settings import UI_THEMES

THEMES_PATH = Path(__file__).resolve().parent / "ui_themes.json"

# 화면 설정 색 키 → 테마 역할
CONFIG_ROLES = {
    "background": "background", "panel": "panel", "panel_surface": "surface", "line": "line", "grid": "line",
    "text": "text", "weapon_outline": "text", "hud_button_text": "text", "muted": "muted",
    "ui_accent": "menu_accent", "panel_border": "menu_accent", "crosshair": "sight_crosshair",
    "accent": "hp_fill", "health_loss": "hp_loss", "energy": "energy_effect", "energy_fill": "energy_core",
    "enemy": "enemy", "damage_number": "damage", "warning": "warning",
    "weapon_name_plate": "background", "menu_button_text": "background",
    "title_bg": "title_bg", "title_grid": "title_grid", "title_block": "title_block",
    "title_spark": "title_spark", "title_spark_soft": "title_spark_soft",
}
# 메뉴 강조와 분리해 위젯 안의 강조색만 바꾼다.
TRIM_WIDGETS = ("weapons", "swap_slot", "dash", "health", "resources", "minimap", "target")
WIDGET_ROLES = {
    **{widget: {"ui_accent": "hud_trim"} for widget in TRIM_WIDGETS},
    "radar": {"ui_accent": "sight_radar"},
    "lock": {"ui_accent": "sight_lock", "text": "sight_lock_label"},
}


@lru_cache(maxsize=1)
def load_themes():
    themes = json.loads(THEMES_PATH.read_text(encoding="utf-8"))["themes"]
    if tuple(themes) != UI_THEMES:
        raise ValueError("UI 테마 목록이 설정의 선택지와 다르다.")
    return themes


def theme_choices(language):
    return tuple((f"ui_theme_{key}", theme["name"][language]) for key, theme in load_themes().items())


def theme_colors(theme_id):
    return load_themes()[theme_id]["colors"]


def adv_colors(theme_id):
    """`AdvApplication`이 받는 대화 화면 색."""
    colors = theme_colors(theme_id)
    return {"background": colors["adv_bg"], "shade": colors["adv_shade"], "speaker": colors["adv_speaker"],
            "text": colors["adv_text"], "cue": colors["adv_cue"], "menu": colors["adv_menu"]}


def apply_hud_theme(hud, theme_id):
    """설정 색을 바꾸고, 화면이 준비돼 있으면 위젯별 색 연결까지 갱신한다."""
    palette = theme_colors(theme_id)
    config = hud.config
    config.colors.update({key: palette[role] for key, role in CONFIG_ROLES.items()})
    # 검 궤적 등 월드 효과의 레벨 색은 따로 두고 HUD 게이지 색만 바꾼다.
    config.data["v2"]["style"]["energy_level_colors"] = [palette[f"energy_{level}"] for level in (1, 2, 3)]
    view = hud.view
    if view is None:
        return
    view.base_theme_colors = dict(config.colors)
    view.ui_accent = config.colors["ui_accent"]
    view.hud_theme = {"version": 1, "name": theme_id, "palette": dict(palette),
                      "widgets": {widget: dict(roles) for widget, roles in WIDGET_ROLES.items()}}
