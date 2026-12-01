"""전투 HUD의 스캔 띠에 필요한 패널 배치만 구한다. 내용·효과·적을 순회하지 않는다."""


from .effects import DialoguePanelVisual
from .theme import widget_colors


def collect_combat_panels(view, state, opacity, offset_x, *, counter_visual, combo_visual,
                          counters_opacity, counter_motion_visual, player_hit_visual, dialogue_visual,
                          loadout_visual, weapon_swap_visual, player_trailing_ratio=None, player_damage_flashes=(),
                          equipment_layout=None):
    renderer, style = view.renderer, view.style
    width, height = view.config.window["width"], view.config.window["height"]
    # 맵 훈련이 숨긴 부분(view.hidden_parts)은 배경 패널도 그리지 않는다.
    if view.shows("minimap"):
        with renderer.scaled(style["map_scale"], view.layout["minimap"][:2]), widget_colors(view, "minimap"):
            view.minimap_panel(opacity)
    if view.shows("resources"):
        with renderer.scaled(style["hud_scale"], (width / 2, height)), widget_colors(view, "resources"):
            view.resource_panels(state, opacity, player_trailing_ratio, player_damage_flashes, player_hit_visual)
    if view.shows("weapons"):
        with renderer.scaled(style["equipment_scale"], (width, height)):
            view.weapons(state.hud, opacity, offset_x, loadout_visual=loadout_visual,
                         weapon_swap_visual=weapon_swap_visual, layout=equipment_layout)
    if view.shows("counters"):
        view.combat_counters(state.hud, opacity * counters_opacity, combo_visual, counter_visual,
                             counter_motion_visual)
    if state.dialogue is not None:
        with widget_colors(view, "dialogue"):
            view.dialogue_panel(opacity, None, dialogue_visual or DialoguePanelVisual())
