"""v2 도안의 사선·연결형 자원부·원근 카운터를 그린다."""

from math import atan2, cos, hypot, pi, sin
from dataclasses import replace
from contextlib import contextmanager, nullcontext
from collections import OrderedDict
from functools import lru_cache

from ferrial_drive.ui.components import Rect
from ferrial_drive.ui.counter import CounterVisual
from ferrial_drive.ui.crosshair import CrosshairState, crosshair_vertices
from ferrial_drive.ui.energy import energy_color
from ferrial_drive.ui.theme import WIDGET_LABELS, resolve_widget_colors, themed_widget, widget_colors
from ferrial_drive.ui.view import UiView
from .geometry import (CounterProjection, PerspectivePlane, body_diamond, counter_plaque, hatched_stroke_mesh, quad_band, quad_fill,
                       resource_geometry, segmented_stroke_mesh, slanted_meter, stroke_quads, tapered_stroke_mesh,
                       ultimate_icon_shapes)
from .panels import PanelGeometry, build_panel_geometry, merge_panel_y_ranges, scale_panel_geometry
from .panel_probe import PanelProbeRenderer, cached_counter_font_metrics
from .panel_layout import collect_combat_panels
from .effects import (DialoguePanelVisual, HealthHitVisual, OverdriveVisual, ScanlineVisual,
                      UltimateReadyVisual, breathing_opacity, subtle_flicker)
from .lock_on import LockOnVisual, accent_position, outline_segment
from .break_feedback import BREAK_COLOR
from .weapon_card import draw_weapon_card
from .pause_menu import draw_pause_menu
from .title_menu import draw_title_menu
from .settings import frame_pacing_selection
from . import hud_metrics as hm


@lru_cache(maxsize=128)
def counter_layout(old_value, value, moving, label, digit_width, comma_width):
    spec = "," if label == "damage" else "d"
    new = format(value, spec)
    old = format(old_value, spec) if moving else new
    slots = max(len(old), len(new))
    old, new = old.rjust(slots), new.rjust(slots)
    widths = tuple(comma_width if char == "," else digit_width for char in new)
    return old, new, widths, sum(widths)


@lru_cache(maxsize=32)
def weapon_tab_shapes(x, y, width, count):
    ty = y - hm.WEAPON_TAB_RISE
    tabs = []
    for index in range(count):
        tx = x + width - hm.WEAPON_TAB_RIGHT_INSET + index * hm.WEAPON_TAB_PITCH
        shape = ((tx + hm.WEAPON_TAB_SKEW_TOP, ty), (tx + hm.WEAPON_TAB_WIDTH, ty),
                 (tx + hm.WEAPON_TAB_WIDTH - hm.WEAPON_TAB_SKEW_BOTTOM, ty + hm.WEAPON_TAB_HEIGHT),
                 (tx, ty + hm.WEAPON_TAB_HEIGHT))
        tabs.append((tx, ty, shape))
    return tuple(tabs)


# 교전 HUD에서 따로 숨길 수 있는 부분. 맵 훈련이 단계별로 드러낸다.
HUD_PARTS = ("resources", "ultimate", "minimap", "radar", "targets", "weapons", "loadout_tabs", "melee_card",
             "ranged_card", "swap_slot", "counters", "damage", "cursor")


class UiV2View(UiView):
    # 숨길 HUD 부분(HUD_PARTS). 비우면 모두 그린다.
    hidden_parts = frozenset()
    # 맵 평면도를 그리는 미니맵에서 레이더 접촉 좌표 1을 미니맵 패널 픽셀로 바꾸는 (가로, 세로) 배율.
    # 없으면 레이더 사거리 비율로 그린다(평면도 없는 훈련장).
    minimap_contact_scale = None

    def shows(self, part):
        return part not in self.hidden_parts

    def text_flicker(self):
        return subtle_flicker(self._scanline_visual.elapsed_seconds, **self.style["text_flicker"])

    def __init__(self, config, renderer):
        super().__init__(config, renderer)
        self._scanline_visual = ScanlineVisual()
        self._combat_scanlines = False
        self._panel_probe = None
        self._panel_y_ranges = None
        self._panel_layout_only = False
        self._panel_draw_phase = None
        self.batch_combat_scanlines = True
        self.panel_layout_optimized = True
        self.merge_combat_panel_layout = True
        self.show_key_hints = True
        self.base_theme_colors = dict(config.colors)
        self._overdrive_palettes = OrderedDict()
        self.overdrive_palette = False
        self.overdrive_palette_ratio = 1
        self.hud_theme = None
        logo = config.data.get("pause", {}).get("footer", {}).get("logo_path")
        logo_path = (config.path.parent / logo).resolve() if logo else None
        self.pause_logo_path = logo_path if logo_path is not None and logo_path.is_file() else None

    @property
    def hud_theme(self):
        return self._hud_theme

    @hud_theme.setter
    def hud_theme(self, document):
        self._hud_theme = document
        self._overdrive_palettes.clear()
        # 발동 전에 기본 빨간색을 준비한다. 테마 재로딩도 같은 경로를 사용한다.
        for widget in WIDGET_LABELS:
            colors = resolve_widget_colors(self.base_theme_colors, document, widget)
            self._cached_overdrive_colors(colors)

    def _cached_overdrive_colors(self, colors):
        # 값으로 구분해 편집기의 같은 문서 내부 수정도 다음 조회에 반영한다.
        key = tuple(colors.items())
        if key in self._overdrive_palettes:
            self._overdrive_palettes.move_to_end(key)
            return self._overdrive_palettes[key]
        result = {}
        for role, color in colors.items():
            if role in ("energy", "energy_fill"):
                result[role] = color
                continue
            brightness = max(int(color[index:index + 2], 16) for index in (1, 3, 5))
            ratios = (1, .65, .67) if role in ("text", "muted", "menu_button_text", "hud_button_text") else (1, .25, .27)
            result[role] = "#" + "".join(f"{round(brightness * ratio):02X}" for ratio in ratios)
        self._overdrive_palettes[key] = result
        if len(self._overdrive_palettes) > 64:
            self._overdrive_palettes.popitem(last=False)
        return result

    def transform_ui_colors(self, colors):
        """원본 테마를 보존하며 준비한 Overdrive 팔레트를 재사용한다."""
        if not self.overdrive_palette:
            return colors
        target = self._cached_overdrive_colors(colors)
        ratio = self.overdrive_palette_ratio
        if ratio >= 1:
            return dict(target)
        return {role: energy_color(color, tuple(int(target[role][i:i + 2], 16) for i in (1, 3, 5)), ratio)
                for role, color in colors.items()}

    def prepare_panel_effects(self, draw_panels):
        """이번 프레임의 같은 UI 경로를 그리기 없이 살펴 전역 띠 경로를 만든다."""
        original = self.renderer
        probe = PanelProbeRenderer(original)
        self.renderer, self._panel_probe = probe, probe
        try:
            draw_panels()
        finally:
            self.renderer, self._panel_probe = original, None
        self._panel_y_ranges = merge_panel_y_ranges(probe.ranges)

    def prepare_panel_layout(self, draw_layers):
        """내용을 다시 계산하지 않고 현재 프레임의 패널 배치만 수집한다."""
        previous = self._panel_layout_only
        self._panel_layout_only = self.panel_layout_optimized
        try:
            self.prepare_panel_effects(draw_layers)
        finally:
            self._panel_layout_only = previous

    @contextmanager
    def scanline_frame(self, visual, *, combat=False):
        """호출한 장면의 위상을 공유하고 중첩 호출·예외 뒤에는 복원한다."""
        previous = self._scanline_visual, self._combat_scanlines
        self._scanline_visual = visual or ScanlineVisual()
        self._combat_scanlines = combat
        try:
            yield
        finally:
            self._scanline_visual, self._combat_scanlines = previous

    @themed_widget("menus")
    def menu(self, opacity, offset_x, input_state, *, scanline_visual=None, expansion=0, hover_amounts=None):
        with self.draw_batch(), self.scanline_frame(scanline_visual):
            draw_title_menu(self, opacity, offset_x, input_state, expansion, hover_amounts)

    @themed_widget("menus")
    def pause(self, opacity, input_state, *, scanline_visual=None, hover_amounts=None):
        with self.draw_batch(), self.scanline_frame(scanline_visual):
            draw_pause_menu(self, opacity, input_state, hover_amounts)

    @themed_widget("menus")
    def graphics_settings(self, menu, opacity=1):
        panel = menu.panel_rect(self.config)
        amount = opacity * menu.motion.opacity
        self.renderer.rect(Rect(0, 0, self.config.window["width"], self.config.window["height"]),
                           self.config.colors["background"], amount * hm.SETTINGS_DIM_ALPHA)
        center = panel.x + panel.width / 2, panel.y + panel.height / 2
        with self.draw_batch(), self.renderer.scaled(menu.motion.scale, center):
            self._graphics_settings_contents(menu, amount)

    def _graphics_settings_contents(self, menu, opacity):
        layout, r, c = self.config.data["graphics_settings"], self.renderer, self.config.colors
        panel = menu.panel_rect(self.config)
        labels, padding = layout["labels"], layout["padding_pixels"]
        title = self.config.data["title_menu"]
        left, right = panel.x + padding, panel.x + panel.width - padding
        accent = self.ui_accent
        self.popup_panel(panel, opacity)
        r.text(labels["title"], left, panel.y + hm.SETTINGS_TITLE_Y, title["font_role"], c["text"], opacity)
        r.rect(Rect(left, panel.y + hm.SETTINGS_HEADER_LINE_Y, right - left, 1), c["line"], opacity)
        r.rect(Rect(left, panel.y + hm.SETTINGS_HEADER_ACCENT_Y, *hm.SETTINGS_HEADER_ACCENT_SIZE), accent, opacity)
        label_role = "heading"
        r.text(labels["texture_quality"], left, panel.y + layout["quality_row_y_pixels"] - hm.SETTINGS_LABEL_GAP,
               label_role, c["text"], opacity)
        r.text(labels.get("screen_resolution", "화면 해상도"), left,
               panel.y + layout.get("resolution_label_y_pixels", 236), label_role, c["text"], opacity)
        width, height = menu.draft.screen_resolution or (self.config.window["width"], self.config.window["height"])
        if "upscale_aa_row_y_pixels" in layout:
            r.text(labels["upscale_aa"], left, panel.y + layout["upscale_aa_row_y_pixels"] - hm.SETTINGS_LABEL_GAP,
                   label_role, c["text"], opacity)
        choices = {f"texture_{menu.draft.texture_quality}", f"resolution_{width}x{height}",
                   f"upscale_aa_{menu.draft.upscale_aa}", *frame_pacing_selection(menu.draft)}
        buttons = menu.buttons(self.config)
        for prefix, key in (("fps_", "fps_limit"), ("vsync_", "vsync")):
            first = next((button.rect for button in buttons if button.action.startswith(prefix)), None)
            if first is not None:
                r.text(labels[key], first.x, first.y - hm.SETTINGS_LABEL_GAP, label_role, c["text"], opacity)
        for button in buttons:
            box = button.rect
            hovered = menu.inputs.hovered_id == button.button_id
            pressed = hovered and menu.inputs.pressed_id == button.button_id
            selected = button.action in choices
            save = button.action == "settings_save"
            hint = button.action == "key_hints_toggle"
            footer = save or button.action == "settings_cancel"
            role = title["submenu_font_role"] if footer else "settings_option"
            if button.action == "effects_volume":
                value = menu.draft.effects_volume_percent
                text = button.label
                _, text_height = r.text_size(text, role)
                y = box.y + (box.height - text_height) / 2
                track_y = box.y + box.height / 2
                fill_width = box.width * value / 100
                r.text(text, left + hm.SETTINGS_TEXT_INSET, y, role, c["text"], opacity)
                track = hm.SETTINGS_SLIDER_TRACK_HEIGHT
                r.rect(Rect(box.x, track_y - track / 2, box.width, track), c["line"], opacity)
                if fill_width > 0:
                    r.rect(Rect(box.x, track_y - track / 2, fill_width, track), accent, opacity)
                knob_width, knob_height = hm.SETTINGS_SLIDER_KNOB_SIZE
                r.rect(Rect(box.x + fill_width - knob_width / 2, track_y - knob_height / 2, knob_width, knob_height),
                       c["text"] if hovered or menu.inputs.pressed_id == button.button_id else accent, opacity)
                r.text(f"{value}%", right - hm.SETTINGS_VALUE_INSET, y, role, accent, opacity, align="right")
                r.rect(Rect(left, box.y + box.height - 2, right - left, 1), c["line"], opacity)
                continue
            text = labels.get("key_hints", "사용키 표시") if hint else button.label
            _, text_height = r.text_size(text, role)
            y = box.y + (box.height - text_height) / 2 + int(pressed)
            if save:
                r.rect(box, c["text"] if hovered else accent, opacity)
            elif hovered or selected:
                r.rect(box, accent, opacity * (hm.SETTINGS_PRESSED_ALPHA if pressed else hm.SETTINGS_HOVER_ALPHA))
            if footer:
                if save:
                    r.rect(Rect(left, box.y - hm.SETTINGS_FOOTER_LINE_GAP, right - left, 1), c["line"], opacity)
                r.text(text, box.x + box.width / 2, y, role,
                       c["background"] if save else c["text"], opacity, align="center")
                continue
            r.rect(Rect(box.x, box.y + box.height - 2, box.width,
                        hm.SETTINGS_SELECTED_UNDERLINE_HEIGHT if selected else hm.SETTINGS_UNDERLINE_HEIGHT),
                   accent if selected or hovered else c["line"], opacity)
            if selected or hovered:
                r.rect(Rect(box.x, box.y + hm.SETTINGS_MARKER_INSET_Y, hm.SETTINGS_MARKER_WIDTH,
                            box.height - hm.SETTINGS_MARKER_INSET_Y * 2), accent, opacity)
            r.text(text, box.x + hm.SETTINGS_TEXT_INSET, y, role, c["text"] if selected or hovered or hint else c["muted"], opacity)
            if hint:
                value = labels["on"] if menu.draft.show_key_hints else labels["off"]
                r.text(value, right - hm.SETTINGS_VALUE_INSET, y, role, accent, opacity, align="right")
        if menu.requires_restart:
            back = next(button.rect for button in buttons if button.action == "settings_cancel")
            save = next(button.rect for button in buttons if button.action == "settings_save")
            text = labels["restart"]
            _, height = r.text_size(text, "small")
            left, right = back.x + back.width, save.x
            r.text(text, (left + right) / 2, back.y + (back.height - height) / 2, "small",
                   c["muted"], opacity, align="center", max_width=right - left - hm.SETTINGS_RESTART_SIDE_MARGIN)
        if menu.applying or menu.error:
            status = labels.get("applying", "설정 적용 중") if menu.applying else menu.error
            r.text(status, panel.x+padding, panel.y+layout.get("restart_y_pixels", 386), "small",
                   c["text"], opacity, max_width=panel.width-padding*2)

    def popup_panel(self, rect, opacity=1):
        """설정 등 팝업의 공통 바탕. 모서리 절단·외곽선·스캔은 사용하지 않는다."""
        settings = self.config.data["popup_style"]
        self.renderer.rect(rect, self.config.colors[settings["fill_color_role"]],
                           opacity * settings["fill_opacity"])

    @property
    def layout(self):
        return self.config.data["v2"]["layout"]

    @property
    def style(self):
        return self.config.data["v2"]["style"]

    def level_energy_color(self, level, tint=0):
        """게이지·흡수 표현에 동일한 레벨별 Trail 팔레트를 적용한다."""
        return energy_color(self.style["energy_level_colors"][level - 1],
                            self.style["overdrive_red"], tint)

    @themed_widget("radar")
    def radar(self, *args, **kwargs):
        return super().radar(*args, **kwargs)

    @themed_widget("damage")
    def damage_number(self, *args, **kwargs):
        return super().damage_number(*args, **kwargs)

    @themed_widget("damage")
    def draw_damage_popups(self, visuals, opacity, offset_x):
        """연속 표시하는 피해 숫자가 같은 위젯 팔레트와 캔버스를 공유한다."""
        renderer = self.renderer
        scale = self.style["hud_scale"]
        draw = super().damage_number
        queue = getattr(renderer, "batch_queue", None)
        if scale == 1 and queue is not None and queue.unit_scale():
            for visual in visuals:
                draw(visual, opacity, offset_x)
            return
        for visual in visuals:
            with renderer.scaled(scale, (visual.x, visual.y)):
                draw(visual, opacity, offset_x)

    def weapon_image(self, weapon, kind, rect, opacity, *, vertical_scale=1.0):
        if weapon.image_path is not None and self.hud_theme is not None:
            self.renderer.image(weapon.image_path, rect, opacity, vertical_scale=vertical_scale,
                                tint=self.config.colors["text"])
            return
        return super().weapon_image(weapon, kind, rect, opacity, vertical_scale=vertical_scale)

    def background(self):
        self.renderer.clear(self.config.colors["background"])

    def world_motion_blur(self, camera_velocity, *, enabled=True):
        """카메라 이동 필터를 월드 그리기 구간에만 적용한다."""
        settings = self.config.data["v2"].get("camera_motion_blur", {})
        if not enabled or not settings.get("enabled", False):
            return nullcontext()
        maximum = settings["max_length_pixels"]
        speed = hypot(*camera_velocity)
        shutter_seconds = settings["amount"] / settings["target_fps"]
        length = min(maximum, speed * shutter_seconds)
        if length <= 0.01:
            return nullcontext()
        displacement = tuple(-value / speed * length for value in camera_velocity)
        return self.renderer.directional_blur(
            Rect(0, 0, self.config.window["width"], self.config.window["height"]),
            displacement, 1.0, settings["samples"], forward_bias=settings.get("forward_bias", 0))

    def stroke(self, points, color, opacity=1, width=1):
        if width <= 1:
            for a, b in zip(points, points[1:]):
                self.renderer.line(*a, *b, color, opacity)
            return
        for quad in stroke_quads(points, width):
            self.polygon(quad, color, opacity, filled=True)

    def accent_stroke(self, points, color, opacity):
        width = self.style['lock_accent_pixels']
        profile = self.style.get('accent_profile')
        if profile is not None:
            for shape in segmented_stroke_mesh(points, width, profile['sections']):
                self.polygon(shape, color, opacity, filled=True)
            return
        self.stroke(points, color, opacity, width)
        pattern = self.style['accent_hatching']
        if pattern['enabled']:
            shapes = hatched_stroke_mesh(points, width, pattern['pitch_start_pixels'],
                                          pattern['pitch_end_pixels'], pattern['width_pixels'])
            for shape in shapes:
                self.polygon(shape, self.config.colors['background'], opacity * pattern['opacity'], filled=True)

    def slanted_text(self, text, x, y, role, color, opacity=1, *, scale=1, slope=0, lean=hm.SLANT_LEAN, align="left"):
        r = self.renderer
        width, height = r.text_size(text, role)
        if align == "right":
            x -= (width + max(0, lean * height / 2)) * scale
        plane = PerspectivePlane(x, y, max(1, width * scale), max(1, height * scale),
                                 depth=0, lean=lean, slope=slope)
        r.warped_text(text, 0, 0, role, color, plane.point, opacity, scale_x=scale, scale_y=scale)

    def panel(self, rect, opacity, offset_x=0, *, fill_opacity=None, corner_cut_ratio=None,
              fill_color=None, draw_border=True, slant_right=False, scanlines=True):
        """v2 전용 비대칭 외곽. 기존 금속 사각 패널을 호출하지 않는다."""
        x, y, width, height = rect
        x += offset_x
        c = self.config.colors
        cut = min(self.style["panel_cut_pixels"], width / 5, height / 3)
        points = (((x, y), (x + width - cut, y), (x + width, y + height), (x + cut, y + height))
                  if slant_right else
                  ((x + cut, y), (x + width, y), (x + width - cut, y + height), (x, y + height)))
        fill = self.style["surface_opacity"] if fill_opacity is None else min(fill_opacity, self.style["surface_opacity"])
        settings = self.style["panel_border"]
        self.renderer.filtered_polygons((points,), c["panel"] if fill_color is None else fill_color,
                                        opacity * fill, settings["filter_samples"])
        if scanlines:
            self.panel_scanlines(PanelGeometry(points, ()), opacity, self.style["panel_scanlines"]["panels"])
        if draw_border:
            for path, corners, alpha in (
                    ((points[3], points[0], (x + width * hm.PANEL_TOP_EDGE_RATIO, y)), (1,), hm.PANEL_TOP_EDGE_ALPHA),
                    (((x + width * hm.PANEL_BOTTOM_EDGE_RATIO, y + height), points[2], points[1]), (1,),
                     hm.PANEL_BOTTOM_EDGE_ALPHA)):
                quads = tapered_stroke_mesh(path, corners, settings["thin_width_pixels"],
                                            settings["corner_width_pixels"], settings["reach_pixels"],
                                            settings["corner_hold_pixels"])
                self.renderer.filtered_polygons(quads, self.ui_accent, opacity * alpha,
                                                settings["filter_samples"])

    def panel_surface(self, geometry, opacity, *, fill_opacity=None, fill_color=None):
        """패널 면만 그린다. 테두리 표시와 독립이다."""
        if self._panel_draw_phase == "content":
            return
        fill = self.style["surface_opacity"] if fill_opacity is None else fill_opacity
        self.renderer.filtered_polygons((geometry.surface,),
                                        self.config.colors["panel"] if fill_color is None else fill_color,
                                        opacity * fill, self.style["panel_border"]["filter_samples"])

    def panel_layer(self, points, color, opacity, *, fill_opacity=None, grain=False, effect_surface=None):
        """임의 패널의 배경만 반투명·스캔 처리한다. 내용은 호출자가 이후 그린다."""
        if self._panel_draw_phase == "content":
            return
        if self._panel_draw_phase == "range":
            if opacity * self.style["panel_scanlines"]["panels"]["line_opacity"] > 0:
                self.renderer.include_scanline_panel(points if effect_surface is None else effect_surface)
            return
        fill = self.style["surface_opacity"] if fill_opacity is None else min(fill_opacity, self.style["surface_opacity"])
        settings = self.style["panel_film_grain"]
        noise = ((settings["opacity"], settings["tile_pixels"], settings["cell_pixels"], settings["seed"])
                 if grain else None)
        self.renderer.filtered_polygons((points,), color, opacity * fill, 2, grain=noise)
        mask = points if effect_surface is None else effect_surface
        self.panel_scanlines(PanelGeometry(mask, ()), opacity, self.style["panel_scanlines"]["panels"])

    def swap_slot_rect(self):
        settings = self.style["shared_swap_slot"]
        width, height = self.config.window["width"], self.config.window["height"]
        x = self.layout["weapons"][0] - self.style["weapon_depth_offset_pixels"] - self.style["weapon_card_cut_pixels"]
        scale = self.style["equipment_scale"]
        right_limit = width + (x - width) * scale - settings["gap_pixels"]
        size = settings["diameter_pixels"]
        geometry = resource_geometry(self.layout, self.style["level_bevel_pixels"])
        resource_right = max(point[0] for point in geometry.level_shape)
        resource_right = width / 2 + (resource_right - width / 2) * self.style["hud_scale"]
        offset = settings.get("offset_x_pixels", 0)
        right = min(right_limit, (resource_right + right_limit + settings["gap_pixels"] + size) / 2 + offset)
        return Rect(right - size, height - settings["bottom_margin_pixels"] - size, size, size)

    @themed_widget("swap_slot")
    def shared_swap_slot(self, hud, opacity, *, recovery_ratio=1, counter_recovery_ratio=1):
        if not hud.loadouts:
            return
        loadout = hud.loadouts[hud.active_loadout_index]
        next_weapon = loadout.ranged if hud.active_weapon_kind == "melee" else loadout.melee
        back_weapon = next_weapon.auxiliary_kind == "back_weapon"
        box = self.swap_slot_rect()
        main_recovery_ratio = (recovery_ratio if back_weapon else counter_recovery_ratio
                               if next_weapon.auxiliary_kind == "counter" else 1)
        self.swap_slot_face(next_weapon, box, opacity, main_recovery_ratio)
        if not back_weapon and recovery_ratio < 1 and loadout.ranged.auxiliary_kind == "back_weapon":
            size = box.width / 2
            cooldown_box = Rect(box.x - size - 8, box.y + (box.height - size) / 2, size, size)
            self.swap_slot_face(loadout.ranged, cooldown_box, opacity, recovery_ratio)
        if self.show_key_hints:
            gap = self.style["shared_swap_slot"]["key_gap_pixels"]
            label_y = box.y + box.height - self.renderer.text_size("E", "hud_small")[1]
            self.renderer.text("E", box.x + box.width + gap, label_y, "hud_small",
                               self.config.colors["text"], opacity)

    def swap_slot_face(self, weapon, box, opacity, recovery_ratio):
        from .weapon_card import draw_auxiliary_slot

        cooling = recovery_ratio < 1
        dim = self.style["shared_swap_slot"].get("cooldown_dim_opacity", .22) if cooling else 1
        draw_auxiliary_slot(self, weapon, box.x, box.y, box.width, opacity * dim)
        if cooling and recovery_ratio > 0:
            height = recovery_ratio * box.height
            with self.renderer.clip(Rect(box.x - 2, box.y + box.height - height, box.width + 4, height + 2)):
                draw_auxiliary_slot(self, weapon, box.x, box.y, box.width, opacity)

    def panel_border(self, parts, opacity, *, part_opacities=None):
        """테두리만 그린다. 각 조각의 표시값은 외부 효과 제어부가 공급할 수 있다."""
        for part in parts:
            visibility = 1 if part_opacities is None else part_opacities.get(part.part_id, 1)
            alpha = opacity * part.opacity * visibility
            if alpha > 0:
                self.renderer.filtered_polygons(part.polygons, self.ui_accent, alpha,
                                                self.style["panel_border"]["filter_samples"])

    def panel_scanlines(self, geometry, opacity, settings, visual=None):
        """느린 패턴 위에 빠른 밝은 띠를 겹친다. 내용·테두리는 이후 그린다."""
        if self._panel_draw_phase == "content":
            return
        alpha = opacity * settings["line_opacity"]
        if alpha <= 0:
            return
        if self._panel_probe is not None:
            self._panel_probe.include(geometry.surface)
            return
        scanline = self.style["panel_scanlines"]
        visual = visual or self._scanline_visual
        motion = scanline["motion"]
        band_height = motion["highlight_height_pixels"]
        if self._combat_scanlines:
            band_height = motion.get("combat_highlight_height_pixels", band_height)
        band_top = visual.highlight_travel_pixels % (self.config.window["height"] + band_height) - band_height
        travel_ranges = self._panel_y_ranges, visual.highlight_travel_pixels
        self.renderer.scanline_layer(
            geometry.surface, self.ui_accent, alpha, scanline["spacing_pixels"], scanline["thickness_pixels"],
            visual.line_offset_pixels, bright_band=(band_top, band_height), highlight_color=self.config.colors["text"],
            highlight_opacity=opacity * motion["highlight_opacity"], travel_ranges=travel_ranges)

    def framed_panel(self, rect, opacity, *, fill_opacity=None, draw_border=True,
                     scanline_settings=None, scanline_visual=None):
        geometry = build_panel_geometry(rect, self.style["panel_cut_pixels"],
                                        self.style["panel_frame"], self.style["panel_border"])
        self.panel_surface(geometry, opacity, fill_opacity=fill_opacity)
        if scanline_settings is not None:
            self.panel_scanlines(geometry, opacity, scanline_settings, scanline_visual)
        if draw_border:
            self.panel_border(geometry.border_parts, opacity)

    def dialogue_panel(self, opacity, scanline_visual, visual):
        if visual.height_ratio <= 0 or visual.width_ratio <= 0:
            return None
        x, y, width, height = self.layout["dialogue"]
        center = x + width / 2, y + height / 2
        settings = self.style["panel_scanlines"]["dialogue"]
        geometry = build_panel_geometry((x, y, width, height), self.style["panel_cut_pixels"],
                                        self.style["panel_frame"], self.style["panel_border"])
        geometry = scale_panel_geometry(geometry, center, visual.width_ratio, visual.height_ratio)
        if self._panel_draw_phase != "content":
            self.panel_surface(geometry, opacity, fill_opacity=settings["surface_opacity"])
            self.panel_scanlines(geometry, opacity, settings, scanline_visual)
        return geometry

    @themed_widget("dialogue")
    def dialogue(self, info, opacity, scanline_visual=None, *, panel_visual=None):
        if info is None:
            return
        visual = panel_visual or DialoguePanelVisual()
        x, y, width, height = self.layout["dialogue"]
        center = x + width / 2, y + height / 2
        geometry = self.dialogue_panel(opacity, scanline_visual, visual)
        if self._panel_layout_only:
            return
        if geometry is not None:
            self.panel_border(geometry.border_parts, opacity)
        if visual.flash_opacity > 0 or (visual.height_ratio == 0 and visual.width_ratio > 0):
            self.dialogue_shutdown_line(center, width * visual.width_ratio, opacity,
                                        visual.flash_opacity or hm.SHUTDOWN_DOT_ALPHA)
        if visual.text_opacity <= 0:
            return
        opacity *= visual.text_opacity
        padding_x, padding_y = self.style["dialogue_padding_pixels"]
        self.renderer.text(info.speaker, x + padding_x, y + padding_y, "dialogue_heading",
                           self.ui_accent, opacity)
        role = self.style["dialogue_body_role"]
        first_line = y + padding_y + self.style["dialogue_body_offset_pixels"]
        for index, line in enumerate(info.lines):
            self.renderer.rich_text(line, x + padding_x, first_line + index * self.style["dialogue_line_spacing_pixels"],
                                    role, self.config.colors["text"], opacity,
                                    max_width=width - padding_x * 2,
                                    bold_color=self.style["dialogue_key_color"],
                                    dynamic_prefix=index == info.dynamic_prefix_line,
                                    regular_opacity=self.style["dialogue_description_opacity"])

    def dialogue_shutdown_line(self, center, width, opacity, flash):
        """TV 종료의 얇은 가로 빛과 마지막 점. 면·테두리·본문과 분리한다."""
        x, y = center
        width = max(self.style["dialogue_motion"]["dot_width_pixels"], width)
        thickness = self.style["dialogue_motion"]["line_thickness_pixels"]
        for (spread, alpha), color in ((hm.SHUTDOWN_OUTER_GLOW, self.ui_accent),
                                       (hm.SHUTDOWN_INNER_GLOW, self.ui_accent),
                                       (hm.SHUTDOWN_CORE, self.config.colors["text"])):
            half = thickness * spread / 2
            points = ((x - width / 2, y - half), (x + width / 2, y - half),
                      (x + width / 2, y + half), (x - width / 2, y + half))
            self.renderer.filtered_polygons((points,), color, opacity * flash * alpha,
                                            self.style["panel_border"]["filter_samples"])

    def ultimate_label(self, text, right, y, color, opacity, *, scale=1, slant_right=False):
        """필살기 문구와 작은 사선 패널을 같은 위치·투명도로 그린다."""
        width, height = self.renderer.text_size(text, "hud_small")
        padding_x, padding_y = self.style["ultimate_label_padding_pixels"]
        width, height = (width + hm.SLANT_LEAN * height) * scale, height * scale
        self.panel((right - width - padding_x, y - padding_y,
                    width + padding_x * 2, height + padding_y * 2), opacity, fill_opacity=hm.ULTIMATE_LABEL_FILL_ALPHA,
                   fill_color=self.config.colors["panel_surface"], draw_border=False,
                   slant_right=slant_right, scanlines=False)
        self.slanted_text(text, right, y, "hud_small", color, opacity, scale=scale, align="right")

    def buttons(self, scene, input_state, opacity, offset_x, buttons=None, *, offset_y=0):
        r, c = self.renderer, self.config.colors
        for index, button in enumerate(self.config.buttons[scene] if buttons is None else buttons):
            rect = button.rect.translated(offset_x, offset_y)
            x, y, width, height = rect.x, rect.y, rect.width, rect.height
            hovered = button.enabled and input_state.hovered_id == button.button_id
            pressed = hovered and input_state.pressed_id == button.button_id
            alpha = opacity * (1 if button.enabled else hm.BUTTON_DISABLED_ALPHA)
            edge = hm.BUTTON_EDGE_INSET
            points = ((x + hm.BUTTON_TOP_SKEW, y + edge), (x + width, y + edge),
                      (x + width - hm.BUTTON_BOTTOM_SKEW, y + height - edge), (x, y + height - edge))
            self.panel_layer(points, c["ui_accent"] if hovered else c["panel_surface"], alpha,
                             fill_opacity=(hm.BUTTON_PRESSED_FILL_ALPHA if pressed
                                           else hm.BUTTON_HOVER_FILL_ALPHA if hovered else hm.BUTTON_IDLE_FILL_ALPHA))
            if self._panel_layout_only:
                continue
            self.stroke(((x + 22, y + height - 3), (x + width - 18, y + height - 3),
                         (x + width - 5, y + 10)), self.ui_accent, alpha * (1 if hovered else hm.BUTTON_IDLE_STROKE_ALPHA))
            self.stroke(((x + 5, y + height - 13), (x + 15, y + 11), (x + 25, y + 11)),
                         c["energy"] if hovered else self.ui_accent, alpha, hm.BUTTON_ACCENT_STROKE_WIDTH)
            if scene == "menu":
                r.text(f"{index + 1:02}", x + hm.BUTTON_INDEX_OFFSET[0], y + hm.BUTTON_INDEX_OFFSET[1], "button_index", c["muted"], alpha)
            r.text(button.label, x + (hm.BUTTON_MENU_TEXT_X if scene == "menu" else hm.BUTTON_TEXT_X), y + hm.BUTTON_TEXT_Y,
                   "body", c["text"], alpha)

    def polygon(self, points, color, opacity=1, *, filled=False):
        if filled:
            draw_quad = getattr(type(self.renderer), "filled_quad", None) if len(points) == 4 else None
            if draw_quad is not None:
                draw_quad(self.renderer, points, color, opacity)
                return
            for index in range(1, len(points) - 1):
                self.renderer.filled_triangle(points[0], points[index], points[index + 1],
                                               color, opacity)
        else:
            for first, second in zip(points, points[1:] + points[:1]):
                self.renderer.line(*first, *second, color, opacity)

    def meter(self, key, ratio, color, opacity, trailing_ratio=None, *, shape=None, border=None, rect=None,
              damage_flashes=()):
        """형상은 고정하고 채움만 자른다. 실제 자원 규칙은 계산하지 않는다."""
        r, c = self.renderer, self.config.colors
        x, y, width, height = self.layout[key] if rect is None else rect
        cut = min(hm.METER_MAX_CUT, height * hm.METER_CUT_RATIO)
        points = slanted_meter((x, y, width, height)) if shape is None else shape
        self.polygon(points, c["panel_surface"], opacity * self.style["surface_opacity"], filled=True)
        ratio = max(0.0, min(1.0, ratio))
        trail = ratio if trailing_ratio is None else max(ratio, min(1.0, trailing_ratio))
        for fill, fill_color in ((trail, c["health_loss"]), (ratio, c[color])):
            if fill > 0:
                self.polygon(quad_fill(points, fill), fill_color, opacity, filled=True)
        draw_quad = getattr(type(r), "filled_quad", None) if damage_flashes else None
        for flash in damage_flashes:
            low, high = max(ratio, flash.start_ratio), min(trail, flash.end_ratio)
            if high > low and flash.opacity > 0:
                band = quad_band(points, low, high)
                flash_color = self.style["health_damage_flash"]["color"]
                flash_opacity = opacity * flash.opacity
                if draw_quad is None:
                    self.polygon(band, flash_color, flash_opacity, filled=True)
                else:
                    draw_quad(r, band, flash_color, flash_opacity)
        if border is not None:
            self.stroke(border + border[:1], self.ui_accent, opacity * hm.METER_BORDER_ALPHA,
                        self.style['resource_border_width_pixels'])
            return
        self.stroke(((x - cut - 7, y - 4), (x + width - cut + 3, y - 4),
                     (x + width + 7, y + height + 2)), self.ui_accent, opacity * hm.METER_UPPER_LINE_ALPHA)
        self.stroke(((x + 5, y + height + 4), (x + width * hm.METER_LOWER_LINE_RATIO, y + height + 4)),
                     self.ui_accent, opacity * hm.METER_LOWER_LINE_ALPHA)

    def minimap_panel(self, opacity, scanline_visual=None):
        settings = self.style["panel_scanlines"]["minimap"]
        self.framed_panel(tuple(self.layout["minimap"]), opacity,
                          fill_opacity=settings["surface_opacity"], draw_border=False,
                          scanline_settings=settings, scanline_visual=scanline_visual)

    @themed_widget("minimap")
    def minimap(self, hud, opacity, scanline_visual=None, *, player_position=None, player_facing=None,
                range_scale=1):
        if self._panel_draw_phase != "content":
            self.minimap_panel(opacity, scanline_visual)
        if self._panel_layout_only:
            return
        r, c = self.renderer, self.config.colors
        rect = Rect(*self.layout["minimap"])
        with r.clip(rect):
            cx, cy = rect.x + rect.width / 2, rect.y + rect.height / 2
            px, py = ((cx, cy) if player_position is None else
                      (rect.x + player_position[0] * rect.width, rect.y + player_position[1] * rect.height))
            # 줌 아웃은 플레이어를 기준으로 위치만 줄인다. 표식·화살표 크기는 유지한다.
            zoom = 1 / range_scale
            for wall in self.config.data["v2"]["map_walls"]:
                a, b, d, e = wall
                r.line(px + (rect.x + a * rect.width - px) * zoom, py + (rect.y + b * rect.height - py) * zoom,
                       px + (rect.x + d * rect.width - px) * zoom, py + (rect.y + e * rect.height - py) * zoom,
                       self.ui_accent, opacity * hm.MINIMAP_WALL_ALPHA)
            fx, fy = player_facing or (0, -1)
            fx, fy = fx * rect.width, fy * rect.height
            length = hypot(fx, fy)
            fx, fy = (fx / length, fy / length) if length else (0, -1)
            tip, back = hm.MINIMAP_ARROW_TIP, hm.MINIMAP_ARROW_BACK
            r.filled_triangle((px + tip * fx, py + tip * fy),
                              (px - back * fx + back * fy, py - back * fy - back * fx),
                              (px - back * fx - back * fy, py - back * fy + back * fx), c["accent"], opacity)
            size, reach = hm.MINIMAP_CONTACT_SIZE, hm.MINIMAP_CONTACT_RANGE_RATIO
            if self.minimap_contact_scale is not None:
                # 평면도와 같은 맵 미터 배율로 놓는다. 패널 밖은 잘라 낸다.
                sx, sy = self.minimap_contact_scale
                markers = ((px + contact.x * zoom * sx - size / 2, py - contact.y * zoom * sy - size / 2, size, size,
                            c["enemy" if contact.kind == "enemy" else "accent"])
                           for contact in hud.radar_contacts)
            else:
                markers = ((px + contact.x * zoom * rect.width * reach - size / 2,
                            py - contact.y * zoom * rect.height * reach - size / 2, size, size,
                            c["enemy" if contact.kind == "enemy" else "accent"])
                           for contact in hud.radar_contacts
                           if abs(contact.x) <= range_scale and abs(contact.y) <= range_scale)
            draw_rects = getattr(type(r), "colored_rects", None)
            if draw_rects is not None:
                draw_rects(r, markers, opacity)
            else:
                for x, y, width, height, color in markers:
                    r.rect(Rect(x, y, width, height), color, opacity)
        r.text("MAP", rect.x, rect.y + rect.height + hm.MINIMAP_LABEL_GAP, "v2_map_label", c["muted"], opacity)

    @themed_widget("target")
    def target(self, state, opacity, offset_x, *, draw_marker=True):
        r, c = self.renderer, self.config.colors
        hud, body = state.hud, state.target_body
        if body is None:
            return
        x, y, rx, ry = body_diamond((body.x, body.y, body.width, body.height), self.style["lock_body_scale"])
        if draw_marker:
            self.lock_marker(LockOnVisual("", body), opacity, offset_x)
        if hud.target:
            name_y = y + max(ry + hm.TARGET_NAME_MIN_OFFSET, body.height * hm.TARGET_NAME_BODY_HEIGHT_RATIO)
            r.text(hud.target.name, x + offset_x, name_y, "target_name", c["text"], opacity,
                   align="center", max_width=hm.TARGET_NAME_MAX_WIDTH)

    @themed_widget("lock")
    def lock_marker(self, visual, opacity, offset_x=0, *, broken=False):
        r, c, body = self.renderer, self.config.colors, visual.body
        x, y, rx, ry = body_diamond((body.x, body.y, body.width, body.height), self.style["lock_body_scale"])
        x += offset_x
        angle = visual.angle_degrees * pi / 180
        x += visual.offset_pixels[0] / self.style['hud_scale']
        y += visual.offset_pixels[1] / self.style['hud_scale']
        def transform(dx, dy):
            return (x + (dx * cos(angle) - dy * sin(angle)) * visual.scale,
                    y + (dx * sin(angle) + dy * cos(angle)) * visual.scale)
        half_side = max(rx, ry) / 2 ** 0.5
        points = tuple(transform(dx, dy) for dx, dy in
                       ((-half_side, -half_side), (half_side, -half_side),
                        (half_side, half_side), (-half_side, half_side)))
        alpha = opacity * visual.opacity
        if alpha <= 0 or visual.scale <= 0:
            return
        break_color = self.style.get("break_color", BREAK_COLOR)
        label_color = break_color if broken else c["text"]
        outline_color = break_color if broken else self.ui_accent
        self.stroke(points + points[:1], outline_color, alpha, self.style["lock_thickness_pixels"])
        length = self.style.get('accent_profile', {}).get('length_sides', hm.LOCK_ACCENT_LENGTH_SIDES)
        for position in (visual.border_position, visual.border_position + 2):
            self.accent_stroke(outline_segment(points, position - length / 2, length), label_color, alpha)
        # 고정 록온은 표지를 계속 띄워 자동 록온과 구분한다.
        held = broken or visual.pinned
        if visual.label_progress <= 0 or not held and visual.label_progress >= 1:
            return
        angle = atan2(points[0][1] - points[3][1], points[0][0] - points[3][0])
        label = "BREAK" if broken else "FIXED" if visual.pinned else "LOCK ON"
        label_width, label_height = r.text_size(label, "target_heading")
        ux, uy = cos(angle), sin(angle)
        nx, ny = -uy, ux
        gap, end_gap = self.style["lock_text_gap_pixels"], self.style["lock_text_end_gap_pixels"]
        label_end = (points[0][0] - nx * gap - ux * end_gap,
                     points[0][1] - ny * gap - uy * end_gap)
        origin = (label_end[0] - ux * label_width - nx * label_height,
                  label_end[1] - uy * label_width - ny * label_height)
        def label_point(px, py):
            return origin[0] + px * ux + py * nx, origin[1] + px * uy + py * ny
        r.warped_text(label, 0, 0, "target_heading",
                      label_color, label_point, alpha,
                      clip_rect=Rect(0, 0, label_width * visual.label_progress, label_height))
        if visual.label_progress < 1:
            cursor = label_width * visual.label_progress
            self.stroke((label_point(cursor, 0), label_point(cursor, label_height)), label_color, alpha, hm.LOCK_CURSOR_WIDTH)

    def target_break_meter(self, visual, hp_rect, opacity):
        x, y, width, height = hp_rect
        points = slanted_meter((x, y + height + hm.BREAK_METER_GAP, width, hm.BREAK_METER_HEIGHT))
        alpha = opacity * visual.opacity
        self.polygon(points, self.config.colors["panel_surface"], alpha, filled=True)
        self.polygon(quad_fill(points, visual.ratio), self.style.get("break_color", BREAK_COLOR),
                     alpha, filled=True)

    def health_hit_offset(self, visual):
        return tuple(value / self.style["hud_scale"] for value in visual.offset_pixels)

    def resource_hit_blur(self, bounds, visual):
        settings = self.style['resource_hit_blur']
        maximum = settings["max_length_pixels"]
        speed = hypot(*visual.velocity_pixels_per_second)
        length = min(maximum, speed * settings['shutter_seconds'])
        if length <= 0.01:
            return nullcontext()
        displacement = tuple(value / speed * length / self.style['hud_scale']
                             for value in visual.velocity_pixels_per_second)
        strength = settings['opacity'] * min(1, length / maximum)
        return self.renderer.directional_blur(bounds, displacement, strength, settings['samples'])

    def resource_hit_bounds(self, state):
        geometry = resource_geometry(self.layout, self.style['level_bevel_pixels'])
        cx, cy = geometry.icon_center
        radius = geometry.icon_radius
        key = self.config.data['v2']['labels']['ultimate_key']
        key_width, key_height = self.renderer.text_size(key, 'hud_small')
        level_width, level_height = self.renderer.text_size(hm.BLUR_LEVEL_SAMPLE_TEXT, 'hud_small')
        padding_x, padding_y = self.style['ultimate_label_padding_pixels']
        gap = self.style['ultimate_label_gap_pixels']
        label_right = cx - radius / 2 - gap
        label_left = label_right - max(key_width + hm.SLANT_LEAN * key_height,
                                      (level_width + hm.SLANT_LEAN * level_height) * hm.ULTIMATE_LEVEL_SCALE) - padding_x
        value_width, value_height = self.renderer.text_size(f'{state.hud.player_health.current:,.0f}', 'v2_hp')
        hp_width, hp_height = self.renderer.text_size('HP', 'hud_small')
        hp_left, hp_top = geometry.hp_outline[0]
        left = min(cx - radius, label_left, hp_left)
        right = max(max(x for x, _ in geometry.energy_outline), hp_left + value_width + hm.HP_UNIT_GAP + hp_width)
        top = min(cy - radius, cy - radius / 2 - key_height - gap - padding_y,
                  hp_top - max(value_height, hp_height) - self.style['resource_label_gap_pixels'])
        bottom = max(cy + radius, cy + radius / 2 + gap + level_height * hm.ULTIMATE_LEVEL_SCALE + padding_y,
                     max(y for _, y in geometry.energy_outline))
        pad = self.style['resource_hit_blur']['bounds_padding_pixels']
        return Rect(left - pad, top - pad, right - left + pad * 2, bottom - top + pad * 2)

    @themed_widget("health")
    def player_health(self, hud, geometry, opacity, trailing_ratio, damage_flashes, hit_visual, guard_status=""):
        r, c = self.renderer, self.config.colors
        dx, dy = self.health_hit_offset(hit_visual)
        shape = tuple((x + dx, y + dy) for x, y in geometry.hp_shape)
        border = tuple((x + dx, y + dy) for x, y in geometry.hp_outline)
        value = f"{hud.player_health.current:,.0f}"
        value_width, value_height = r.text_size(value, "v2_hp")
        x, top = border[0]
        gap = self.style["resource_label_gap_pixels"]
        _, hp_height = r.text_size("HP", "hud_small")
        self.meter("hp_bar", hud.player_health.ratio, "accent", opacity, trailing_ratio,
                   shape=shape, border=border, damage_flashes=damage_flashes)
        r.text(value, x, top - value_height - gap, "v2_hp", c["text"], opacity)
        r.text("HP", x + value_width + hm.HP_UNIT_GAP, top - hp_height - gap, "hud_small", c["muted"], opacity)
        if guard_status:
            self.guard_icon(guard_status, geometry, (dx, dy), opacity)

    def guard_icon(self, status, geometry, offset, opacity):
        """레벨 칸 위의 가드 방패. 꺼짐·고갈은 흐리게, 돌파는 파손 문양으로 표시한다."""
        settings = self.style["guard_icon"]
        size = settings["size_pixels"]
        broken = status == "broken"
        left = max(x for x, _ in geometry.level_shape) - settings["right_inset_pixels"] - size + offset[0]
        top = min(y for _, y in geometry.level_shape) - settings["gap_pixels"] - size + offset[1]
        alpha = opacity * (settings["inactive_opacity"] if status in ("off", "depleted") else 1)
        self.renderer.image(self.config.path.parent / settings["images"]["broken" if broken else "intact"],
                            Rect(left, top, size, size), alpha,
                            tint=self.config.colors["warning" if broken else "text"])

    def resource_blur_is_local(self, speed):
        settings = self.style['resource_hit_blur']
        return (self._panel_draw_phase is not None and self.renderer.blur_available
                and settings['opacity'] > 0
                and min(settings['max_length_pixels'], speed * settings['shutter_seconds']) > 0.01)

    def resource_panels(self, state, opacity, trailing_ratio, damage_flashes, hit_visual):
        dx, dy = self.health_hit_offset(hit_visual)
        scope = self.renderer.translated(dx, dy) if dx or dy else nullcontext()
        with scope:
            geometry = resource_geometry(self.layout, self.style["level_bevel_pixels"])
            if self._panel_draw_phase != "background":
                self.panel_scanlines(PanelGeometry(geometry.energy_channel, ()), opacity,
                                     self.style["panel_scanlines"]["panels"])
                return
            velocity = hit_visual.velocity_pixels_per_second
            local = (abs(velocity[0]) > 1 or abs(velocity[1]) > 1) and self.resource_blur_is_local(hypot(*velocity))
            if not local:
                self.player_health(state.hud, geometry, opacity, trailing_ratio, damage_flashes, HealthHitVisual(),
                                   state.guard_status)
                self.panel_layer(geometry.energy_body, self.config.colors["panel"], opacity,
                                 grain=True, effect_surface=geometry.energy_channel)
            elif self._panel_y_ranges is None:
                with self.panel_draw_phase("range"):
                    self.panel_layer(geometry.energy_body, self.config.colors["panel"], opacity,
                                     effect_surface=geometry.energy_channel)

    @themed_widget("resources")
    def resources(self, state, opacity, offset_x, player_trailing_ratio, *, damage_flashes=(),
                  hit_visual=HealthHitVisual(), energy_flash=0, level_visual=None,
                  overdrive_visual=None, ultimate_visual=None, energy_tint_ratio=None, energy_visual=None):
        if self._panel_layout_only:
            self.resource_panels(state, opacity, player_trailing_ratio, damage_flashes, hit_visual)
            return
        dx, dy = self.health_hit_offset(hit_visual)
        scope = self.renderer.translated(dx, dy) if dx or dy else nullcontext()
        with scope:
            velocity = hit_visual.velocity_pixels_per_second
            moving = abs(velocity[0]) > 1 or abs(velocity[1]) > 1
            local = moving and self.resource_blur_is_local(hypot(*velocity))
            blur = self.resource_hit_blur(self.resource_hit_bounds(state), hit_visual) if moving else nullcontext()
            with self.panel_draw_phase(None) if local else nullcontext(), blur:
                self._resource_contents(state, opacity, offset_x, player_trailing_ratio, damage_flashes=damage_flashes,
                                        hit_visual=HealthHitVisual(), energy_flash=energy_flash, level_visual=level_visual,
                                        overdrive_visual=overdrive_visual, ultimate_visual=ultimate_visual,
                                        energy_tint_ratio=energy_tint_ratio, energy_visual=energy_visual)
        self.dash_indicator(state, opacity)

    def _resource_contents(self, state, opacity, offset_x, player_trailing_ratio, *, damage_flashes=(),
                           hit_visual=HealthHitVisual(), energy_flash=0, level_visual=None,
                           overdrive_visual=None, ultimate_visual=None, energy_tint_ratio=None, energy_visual=None):
        r, c = self.renderer, self.config.colors
        geometry = resource_geometry(self.layout, self.style["level_bevel_pixels"])
        if self._panel_draw_phase != "content":
            self.player_health(state.hud, geometry, opacity, player_trailing_ratio, damage_flashes, hit_visual,
                               state.guard_status)
        x, y, width, height = self.layout["energy_bar"]
        outline, channel = geometry.energy_outline, geometry.energy_channel
        charge = 1 if state.overdrive else state.overdrive_charge_ratio
        fill_ratio = state.energy_ratio
        boundary_ratio = charge if state.energy_level == 3 and state.energy_ratio == 1 else fill_ratio
        if energy_visual is not None:
            fill_ratio = energy_visual.ratio
            charge = energy_visual.overdrive_ratio
            boundary_ratio = energy_visual.arrival_ratio
        tint = charge if energy_tint_ratio is None else energy_tint_ratio
        color = self.level_energy_color(state.energy_level, tint)
        fill_color = color
        boundary_color = self.style['energy_boundary']['color']
        if self._panel_draw_phase != "content":
            self.panel_layer(geometry.energy_body, c["panel"], opacity, grain=True, effect_surface=channel)
        self.polygon(geometry.level_shape, c["panel"], opacity * self.style["surface_opacity"], filled=True)
        self.stroke(outline + outline[:1], c["text"], opacity * hm.ENERGY_OUTLINE_ALPHA,
                    self.style['resource_border_width_pixels'])
        self.polygon(channel, color, opacity * hm.ENERGY_CHANNEL_ALPHA, filled=True)
        energy_alpha = opacity * breathing_opacity(self._scanline_visual.elapsed_seconds, **self.style["energy_breathing"])
        if fill_ratio > 0:
            filled = quad_fill(channel, fill_ratio)
            self.polygon(filled, fill_color, energy_alpha, filled=True)
            self.stroke((filled[1], filled[2]), boundary_color, energy_alpha, hm.ENERGY_EDGE_WIDTH)
        if charge > 0:
            charged = quad_fill(channel, charge)
            self.polygon(charged, color, energy_alpha * hm.ENERGY_CHARGE_ALPHA, filled=True)
            self.stroke((charged[1], charged[2]), boundary_color, energy_alpha, hm.ENERGY_EDGE_WIDTH)
        if energy_flash > 0:
            self.polygon(channel, color, opacity * energy_flash * hm.ENERGY_FLASH_ALPHA, filled=True)
        self.stroke((outline[-1], geometry.level_shape[-2]),
                     color if charge > 0 else self.ui_accent, opacity, self.style['resource_border_width_pixels'])
        self.energy_boundary(channel, boundary_ratio, energy_alpha, level=state.energy_level, overdrive=state.overdrive)
        overdrive_visual = overdrive_visual or OverdriveVisual(float(state.overdrive))
        self.overdrive_label(channel, overdrive_visual, energy_alpha)
        if state.overdrive_ready:
            center = tuple(sum(point[axis] for point in channel) / len(channel) for axis in (0, 1))
            label = "STANDBY"
            text_height = r.text_size(label, "v2_overdrive")[1]
            r.text(label, center[0], center[1] - text_height / 2, "v2_overdrive", c["text"], energy_alpha, align="center")
        level_right = x + width + self.layout["energy_level_width_pixels"]
        settings = self.style['level_text']
        number_scale = settings['number_scale']
        digit_width = max(r.text_size(str(d), 'v2_level')[0] for d in range(10)) * number_scale
        number_height = r.text_size('0', 'v2_level')[1] * number_scale
        number_right = level_right - settings['right_inset_pixels']
        number_top = (geometry.level_top + self.layout['energy_bar'][1] + height + hm.ENERGY_LEVEL_BOTTOM_GAP
                      - number_height) / 2
        label_scale = settings['label_scale']
        self.slanted_text('LV', number_right - digit_width * 2 - settings['gap_pixels'],
                          number_top + number_height - r.text_size('LV', 'hud_small')[1] * label_scale,
                          'hud_small', c['ui_accent'], opacity, scale=label_scale, align='right')
        level_visual = level_visual or CounterVisual(state.energy_level, state.energy_level, 1, 1)
        old, new = f'{level_visual.previous_value:02}', f'{level_visual.value:02}'
        project = lambda px, py: (number_right - digit_width * 2 + px + (number_height / 2 - py) * hm.ENERGY_LEVEL_PROJECT_LEAN,
                                  number_top + py)
        viewport = Rect(0, 0, digit_width * 2, number_height)
        for i, (before, after) in enumerate(zip(old, new)):
            self.rolling_digit(level_visual, before, after, i * digit_width, number_height,
                               'v2_level', c['muted'], project, opacity, number_scale, viewport)
        if not self.shows("ultimate"):
            return
        cx, cy = geometry.icon_center
        radius = geometry.icon_radius
        self.ultimate_icon(state, geometry, color, opacity, ultimate_visual)
        key = self.config.data["v2"]["labels"]["ultimate_key"]
        level = f"LV. {state.ultimate_level:02d}"
        key_height = r.text_size(key, "hud_small")[1]
        gap = self.style["ultimate_label_gap_pixels"]
        label_right = cx - radius / 2 - gap
        if self.show_key_hints:
            self.ultimate_label(key, label_right, cy - radius / 2 - key_height - gap,
                                c["text"], opacity)
        self.ultimate_label(level, label_right, cy + radius / 2 + gap,
                            c["muted"], opacity, scale=hm.ULTIMATE_LEVEL_SCALE, slant_right=True)

    def ultimate_icon(self, state, geometry, color, opacity, visual=None):
        """텍스처 마스크를 칠하고 쿨다운 동안 아래부터 원래 밝기를 드러낸다."""
        r, c = self.renderer, self.config.colors
        cx, cy = geometry.icon_center
        radius = geometry.icon_radius
        border_width = self.style['ultimate_border_width_pixels']
        panel, blades, outline = ultimate_icon_shapes(geometry.icon_center, radius,
                                                       self.style['ultimate_icon_scale'], border_width)
        r.filtered_polygons(panel, c['panel'], opacity * self.style['surface_opacity'])
        visual = visual or UltimateReadyVisual()
        if state.ultimate_ready and visual.flash > 0:
            r.filtered_polygons(panel, c['text'], opacity * visual.flash * hm.ULTIMATE_FLASH_ALPHA)

        def face(alpha):
            r.filtered_polygons(blades, c['energy_fill'], alpha * hm.ULTIMATE_BLADE_ALPHA)
            r.filtered_polygons(outline, c['text'], alpha * hm.ULTIMATE_OUTLINE_ALPHA)

        cooling = state.ultimate_cooldown_seconds > 0
        face(opacity * (self.style['ultimate_cooldown_dim_opacity'] if cooling else 1))
        recovery = state.ultimate_recovery_ratio
        if cooling and recovery > 0:
            reveal_height = radius * 2 * recovery
            with r.clip(Rect(cx - radius - border_width, cy + radius - reveal_height,
                             (radius + border_width) * 2, reveal_height + border_width)):
                face(opacity)
        if state.ultimate_ready:
            diamond, = panel
            settings = self.style['lock_motion']
            position = accent_position(visual.age, settings['move_seconds'], settings['hold_seconds'],
                                       settings.get('minimum_speed_ratio', 0))
            length = self.style.get('accent_profile', {}).get('length_sides', hm.LOCK_ACCENT_LENGTH_SIDES)
            for start in (position, position + 2):
                self.accent_stroke(outline_segment(diamond, start - length / 2, length), color, opacity * visual.opacity)
            if visual.flash > 0:
                self.stroke(diamond + diamond[:1], c['text'], opacity * visual.flash,
                            border_width + hm.ULTIMATE_READY_BORDER_EXTRA)

    def overdrive_label(self, channel, visual, opacity):
        if visual.opacity <= 0:
            return
        r, c = self.renderer, self.config.colors
        label, role = 'OVERDRIVE', 'v2_overdrive'
        sizes = [r.text_size(letter, role) for letter in label]
        text_width = sum(size[0] for size in sizes)
        center_x, center_y = (sum(point[i] for point in channel) / 4 for i in (0, 1))
        bar_width = ((channel[1][0] - channel[0][0]) + (channel[2][0] - channel[3][0])) / 2
        spacing = max(0, (bar_width * self.style['overdrive_width_ratio'] - text_width) / (len(label) - 1))
        width = text_width + spacing * (len(label) - 1)
        cursor = -width / 2
        glow_color = energy_color(c['energy'], self.style['overdrive_red'], 1)
        self.overdrive_entry_streak((center_x, center_y), bar_width, visual, glow_color, opacity)
        for index, (letter, (letter_width, letter_height)) in enumerate(zip(label, sizes)):
            x = center_x + (cursor + letter_width / 2) * visual.spread - letter_width / 2
            flash = visual.flash * (hm.OVERDRIVE_SPARKLE_BASE + hm.OVERDRIVE_SPARKLE_GAIN * sin(
                index * hm.OVERDRIVE_SPARKLE_LETTER_PHASE + visual.spread * hm.OVERDRIVE_SPARKLE_SPREAD_PHASE) ** 2)
            bloom = dict(self.style['overdrive_bloom'])
            bloom['glow_opacity'] *= 1 + hm.OVERDRIVE_BLOOM_FLASH_GAIN * flash
            r.neon_text(letter, x, center_y - letter_height / 2, role, c['text'],
                        opacity * visual.opacity * (1 - hm.OVERDRIVE_FLASH_DIM * visual.flash + hm.OVERDRIVE_FLASH_DIM * flash),
                        glow_color=glow_color, **bloom)
            cursor += letter_width + spacing

    def overdrive_entry_streak(self, center, bar_width, visual, color, opacity):
        """등장 순간 중앙에서 수평으로 빠르게 뻗는 빛. 유지 중에는 반복하지 않는다."""
        settings = self.style['overdrive_entry_streak']
        age = visual.entry_seconds
        expand, hold, fade = (settings[key] for key in ('expand_seconds', 'hold_seconds', 'fade_seconds'))
        if age <= 0 or age >= expand + hold + fade or visual.opacity <= 0:
            return
        progress = min(1, age / expand)
        brightness = (progress ** hm.STREAK_RISE_POWER if age < expand
                      else max(0, 1 - max(0, age - expand - hold) / fade) ** hm.STREAK_FADE_POWER)
        start = hm.STREAK_START_LENGTH_RATIO
        length = bar_width * settings['length_ratio'] * (start + (1 - start) * (1 - (1 - progress) ** 3))
        alpha = opacity * visual.opacity * settings['opacity'] * brightness
        x, y = center
        for width, ink, weight in ((settings['glow_width_pixels'], self.config.colors['text'], hm.STREAK_GLOW_ALPHA),
                                   (settings['width_pixels'] * hm.STREAK_COLOR_WIDTH_SCALE, color,
                                    hm.STREAK_COLOR_ALPHA),
                                   (settings['width_pixels'], self.config.colors['text'], 1)):
            shape = ((x - length / 2, y), (x, y - width / 2),
                     (x + length / 2, y), (x, y + width / 2))
            self.polygon(shape, ink, alpha * weight, filled=True)

    def energy_boundary(self, channel, ratio, opacity, *, level=1, overdrive=False):
        if not (0 < ratio < 1 or overdrive and ratio == 1):
            return
        edge = quad_fill(channel, ratio)[1:3]
        time = self._scanline_visual.elapsed_seconds
        settings = self.style['energy_boundary']
        color = settings['color']
        strength = settings['overdrive_intensity'] if overdrive else settings['level_intensities'][level - 1]
        pulse = hm.BOUNDARY_PULSE_BASE + hm.BOUNDARY_PULSE_GAIN * sin(time * hm.BOUNDARY_PULSE_RATE * strength) ** 2
        for width, alpha in ((settings['glow_width_pixels'] * strength * hm.BOUNDARY_GLOW_WIDTH_SCALE,
                              hm.BOUNDARY_WIDE_ALPHA),
                             (settings['glow_width_pixels'] * strength, hm.BOUNDARY_GLOW_ALPHA),
                             (hm.BOUNDARY_CORE_WIDTH, hm.BOUNDARY_CORE_ALPHA)):
            self.renderer.soft_line(*edge, color, opacity * alpha * pulse, width)

    @themed_widget("dash")
    def dash_indicator(self, state, opacity):
        """현재 가로 위치에서 아이콘·키 안내를 화면 하단 기준으로 배치한다."""
        r, c, settings = self.renderer, self.config.colors, self.style["dash_icon"]
        x = self.layout["dash_x"]
        label_width, label_height = r.text_size("SPACE", "hud_small")
        key_scale = settings["key_scale"]
        width, height = settings["chevron_width_pixels"], settings["height_pixels"]
        step, thickness = settings["spacing_pixels"], settings["thickness_pixels"]
        left = x + (label_width * key_scale - width - step) / 2
        geometry = resource_geometry(self.layout, self.style["level_bevel_pixels"])
        top = geometry.icon_center[1] - height / 2
        y = top + height + settings["label_gap_pixels"]
        alpha = opacity * (1 if state.dash_ready else hm.DASH_UNREADY_ALPHA)
        for index, color in enumerate((self.ui_accent, c["text"])):
            px = left + step * index
            middle, bottom = top + height / 2, top + height
            quads = (((px, top), (px + thickness, top), (px + width, middle), (px + width - thickness, middle)),
                     ((px + width - thickness, middle), (px + width, middle), (px + thickness, bottom), (px, bottom)))
            r.filtered_polygons(quads, color, alpha, self.style["panel_border"]["filter_samples"])
        if self.show_key_hints:
            self.slanted_text("SPACE", x, y, "hud_small", c["text"], alpha, scale=key_scale)

    def weapon_layout(self, hud, offset_x, loadout_visual, weapon_swap_visual):
        if not hud.loadouts:
            return None
        x, y, width, _ = self.layout["weapons"]
        x += offset_x
        tabs = weapon_tab_shapes(x, y, width, len(hud.loadouts))
        ranged_weight = (float(hud.active_weapon_kind == "ranged") if weapon_swap_visual is None
                         else weapon_swap_visual.weight_before())
        sliding = loadout_visual is not None and loadout_visual.moving
        swapping = weapon_swap_visual is not None and weapon_swap_visual.moving
        index = hud.active_loadout_index if loadout_visual is None else loadout_visual.incoming_index
        shift, fade = 0, 1
        motion, strength, maximum, samples = (0, 0), 0, 0, hm.WEAPON_BLUR_MIN_SAMPLES
        if sliding or swapping:
            settings = self.style["loadout_blur"] if sliding else self.style["weapon_swap_blur"]
            shutter, maximum = settings["shutter_seconds"], settings["max_length_pixels"]
            strength = settings["opacity"] if settings["samples"] else 0
            samples = max(hm.WEAPON_BLUR_MIN_SAMPLES, settings["samples"])
            shift_delta = 0
            if sliding:
                leftmost = x - (self.style["weapon_depth_offset_pixels"] + self.style["weapon_card_cut_pixels"]
                                if self.style["weapon_card_shape"] in ("trapezoid", "concept") else 0)
                distance = self.config.window["width"] - leftmost + self.config.data["loadout_slide"]["exit_padding_pixels"]
                shift, fade, index = loadout_visual.pose(distance)
                shift_delta = loadout_visual.velocity(distance) * shutter
            weight_delta = weapon_swap_visual.velocity * shutter if swapping else 0
            motion = shift_delta, weight_delta
        return tabs, index, shift, fade, ranged_weight, motion, strength, maximum, samples

    @themed_widget("weapons")
    def weapons(self, hud, opacity, offset_x, *, loadout_visual=None, weapon_swap_visual=None, layout=None):
        if not hud.loadouts:
            return
        if layout is None:
            layout = self.weapon_layout(hud, offset_x, loadout_visual, weapon_swap_visual)
        tabs, index, shift, fade, ranged_weight, motion, strength, maximum, samples = layout
        r, c = self.renderer, self.config.colors
        for tab_index, (tx, ty, shape) in enumerate(tabs if self.shows("loadout_tabs") else ()):
            alpha = opacity * (1 if tab_index == hud.active_loadout_index else hm.WEAPON_TAB_INACTIVE_ALPHA)
            if self._panel_draw_phase != "content":
                self.panel_layer(shape, c["panel_surface"], alpha, fill_opacity=hm.WEAPON_TAB_FILL_ALPHA, grain=True)
            if self._panel_layout_only:
                continue
            self.stroke(shape + shape[:1], self.ui_accent, alpha)
            r.neon_text(f"{tab_index + 1:02}", tx + hm.WEAPON_TAB_TEXT_OFFSET[0], ty + hm.WEAPON_TAB_TEXT_OFFSET[1],
                        "equipment_number",
                        c["text"], alpha * self.style["weapon_text_opacity"], **self.style["weapon_text_neon"])
        if fade > 0:
            self.weapon_cards(hud, hud.loadouts[index], opacity * fade, offset_x + shift,
                              ranged_weight=ranged_weight, blur_motion=motion, blur_strength=strength,
                              blur_max_length=maximum, blur_samples=samples)

    def weapon_cards(self, hud, loadout, opacity, offset_x, *, ranged_weight, blur_motion=(0, 0),
                     blur_strength=0, blur_max_length=0, blur_samples=hm.WEAPON_BLUR_MIN_SAMPLES):
        r, c = self.renderer, self.config.colors
        local = self._panel_draw_phase is not None and blur_strength > 0 and r.blur_available
        collect_range = local and self._panel_draw_phase == "background"
        if collect_range and self._panel_y_ranges is not None:
            return
        x, y, width, height = self.layout["weapons"]
        x += offset_x
        for index, (kind, weapon) in enumerate((("melee", loadout.melee), ("ranged", loadout.ranged))):
            if not self.shows(f"{kind}_card"):
                continue
            top = y + index * (height + hm.WEAPON_CARD_GAP)
            weight = ranged_weight if kind == "ranged" else 1 - ranged_weight
            alpha = opacity * (hm.WEAPON_CARD_INACTIVE_ALPHA + (1 - hm.WEAPON_CARD_INACTIVE_ALPHA) * weight)
            trapezoid = self.style["weapon_card_shape"] in ("trapezoid", "concept")
            if trapezoid:
                cut = self.style["weapon_card_cut_pixels"]
                right = x + width - self.style["weapon_depth_offset_pixels"] * weight
                left, amount = right - width - index * cut, 1
            else:
                left, right = x + hm.WEAPON_INACTIVE_SHIFT * (1 - weight), x + width
                amount = self.style["inactive_weapon_scale"] + (1 - self.style["inactive_weapon_scale"]) * weight
            depth = self.style["weapon_depth_offset_pixels"] if trapezoid else hm.WEAPON_INACTIVE_SHIFT
            motion_x = blur_motion[0] + depth * blur_motion[1] * (-1 if kind == "ranged" else 1)
            motion_x = max(-blur_max_length, min(blur_max_length, motion_x))
            padding = hm.WEAPON_BLUR_BOUNDS_PADDING
            bounds = Rect(left - padding, top - padding, right - left + padding * 2, height + padding * 2)
            blur = (r.directional_blur(bounds, (motion_x, 0), blur_strength, blur_samples)
                    if blur_strength and not collect_range else nullcontext())
            phase = self.panel_draw_phase("range" if collect_range else None) if local else nullcontext()
            with phase, blur:
                with r.scaled(amount, (right, top + height / 2)):
                    if self.style["weapon_card_shape"] == "concept":
                        draw_weapon_card(self, weapon, kind, left, top, right, height, alpha)
                        continue
                    shape = (((left + cut, top), (right, top), (right, top + height), (left, top + height))
                             if trapezoid else ((left + hm.WEAPON_SLANT_INSET, top), (right, top),
                                                (right - hm.WEAPON_SLANT_INSET, top + height), (left, top + height)))
                    self.panel_layer(shape, c["panel_surface"], alpha, grain=True)
                    if self._panel_layout_only:
                        continue
                    self.stroke((shape[0], shape[3], shape[2], shape[1]),
                                 self.ui_accent, alpha * hm.WEAPON_EDGE_ALPHA)
                    self.stroke((shape[0], shape[3]), self.ui_accent,
                                 alpha * hm.WEAPON_OUTER_EDGE_ALPHA, self.style["weapon_outer_edge_pixels"])
                    line_y = top + hm.WEAPON_TOP_LINE_INSET
                    self.stroke(((left + hm.WEAPON_TOP_LINE_LEFT, line_y), (right - hm.WEAPON_TOP_LINE_INSET, line_y)),
                                self.ui_accent, alpha * hm.WEAPON_TOP_LINE_ALPHA)
                    side_space = hm.WEAPON_IMAGE_SIDE_SPACE
                    image_width = right - left - side_space if trapezoid else width - side_space
                    image_x, image_y = hm.WEAPON_IMAGE_OFFSET
                    self.weapon_image(weapon, kind, Rect(left + image_x, top + image_y, image_width,
                                                         height - hm.WEAPON_IMAGE_VERTICAL_SPACE), alpha)
                    r.neon_text("MELEE" if kind == "melee" else "RANGED", left + hm.WEAPON_NAME_X,
                                top + height - hm.WEAPON_NAME_BOTTOM,
                                "weapon_name", c["text"], alpha * self.style["weapon_text_opacity"],
                                **self.style["weapon_text_neon"])
                    if weapon.rounds is not None:
                        text = str(weapon.rounds)
                        r.neon_text(text, right - r.text_size(text, "v2_ammo")[0] - hm.WEAPON_AMMO_RIGHT,
                                    top + hm.WEAPON_AMMO_Y, "v2_ammo", c["text"], alpha * self.style["weapon_text_opacity"],
                                    **self.style["weapon_text_neon"])

    def absorption(self, trails, opacity, particle_system=None, charge=0, *, level=1):
        color = self.level_energy_color(level, charge)
        settings = self.style["absorption_trail"]
        if particle_system is not None:
            self.renderer.draw_compute_particles(particle_system, settings, color, self.config.colors["text"], opacity)
            return
        if self.renderer.draw_instanced_particles(trails, settings, color, self.config.colors["text"], opacity):
            return
        quads = []
        for trail in trails:
            ribbon = trail.ribbon(settings["tail_fraction"], settings["samples"])
            if ribbon:
                normals = []
                for index in range(len(ribbon)):
                    a = ribbon[max(0, index - 1)][0]
                    b = ribbon[min(len(ribbon) - 1, index + 1)][0]
                    length = max(1e-9, hypot(b[0] - a[0], b[1] - a[1]))
                    normals.append((-(b[1] - a[1]) / length, (b[0] - a[0]) / length))
                for (scale, alpha), ink in ((hm.ABSORB_RIBBON_GLOW, color),
                                            (hm.ABSORB_RIBBON_CORE, self.config.colors["text"])):
                    width = settings["head_width_pixels"] * scale
                    sections = []
                    for (point, pressure), normal in zip(ribbon, normals):
                        dx, dy = (value * width * pressure / 2 for value in normal)
                        sections.append(((point[0] + dx, point[1] + dy), (point[0] - dx, point[1] - dy)))
                    for index, (a, b) in enumerate(zip(sections, sections[1:])):
                        first = self.renderer.rgba(ink, opacity * alpha * ribbon[index][1])
                        second = self.renderer.rgba(ink, opacity * alpha * ribbon[index + 1][1])
                        quads.append(((a[0], b[0], b[1], a[1]), (first, second, second, first), 1))
            if trail.progress <= 1:
                x, y = trail.point(trail.progress)
                for (scale, alpha), ink in ((hm.ABSORB_ORB_HALO, color), (hm.ABSORB_ORB_BODY, color),
                                            (hm.ABSORB_ORB_CORE, self.config.colors["text"])):
                    radius = settings["orb_radius_pixels"] * scale
                    points = ((x - radius, y - radius), (x + radius, y - radius),
                              (x + radius, y + radius), (x - radius, y + radius))
                    rgba = self.renderer.rgba(ink, opacity * alpha)
                    quads.append((points, (rgba,) * 4, 0))
        self.renderer.particle_quads(quads)

    def counter_base(self, project, width, ink_bottom, opacity):
        thickness = self.style["counter_plaque_height_pixels"]
        slant = self.style["counter_plaque_slant_pixels"]
        left = project(-hm.COUNTER_BASE_LEFT_OVERHANG, ink_bottom - 1)
        right = project(width + hm.COUNTER_BASE_RIGHT_OVERHANG, ink_bottom - 1)
        color = self.config.colors["counter_plaque"]
        self.panel_layer(counter_plaque(left, right, thickness, slant), color, opacity)
        if self._panel_layout_only:
            return
        distance = hypot(right[0] - left[0], right[1] - left[1])
        ux, uy = (right[0] - left[0]) / distance, (right[1] - left[1]) / distance
        cursor = left
        gap = hm.COUNTER_BASE_SEGMENT_GAP
        for index, (length, size, alpha) in enumerate(hm.COUNTER_BASE_SEGMENTS):
            end = (cursor[0] - ux * gap, cursor[1] - uy * gap - index * hm.COUNTER_BASE_SEGMENT_RISE)
            start = (end[0] - ux * length, end[1] - uy * length)
            self.polygon(counter_plaque(start, end, thickness * size, slant * size),
                         color, opacity * alpha * self.style["surface_opacity"], filled=True)
            cursor = start

    @themed_widget("counters")
    def perspective_counter(self, visual, role, label, y, opacity, *, label_spacing_pixels=0):
        """회전 숫자를 평면에서 자르고 한 투영면에 올려 원근을 유지한다."""
        r, c = self.renderer, self.config.colors
        settings = self.style["counters"][label]
        metrics = cached_counter_font_metrics(r, role)
        if metrics is None:
            digit_width = max(r.text_size(str(digit), role)[0] for digit in range(10))
            comma_width = r.text_size(",", role)[0]
            font_height = r.text_size("0", role)[1]
            ink_height = r.digit_ink_bottom(role)
        else:
            digit_width, comma_width, font_height, ink_height = metrics
        old, new, widths, span = counter_layout(visual.previous_value, visual.value, visual.moving,
                                               label, digit_width, comma_width)
        scale = settings["text_scale"]
        width, height = span * scale, font_height * scale
        right = self.config.window["width"] - settings["right_margin_pixels"]
        reference_width = settings["perspective_width_pixels"]
        origin = right - reference_width - height * settings["lean"] / 2 - hm.COUNTER_ORIGIN_INSET
        plane = PerspectivePlane(origin, y, reference_width, height,
                                 settings["depth"], settings["lean"], settings["slope"])
        project = CounterProjection(plane, reference_width - width)
        shadow = CounterProjection(plane, reference_width - width, shadow=True)
        # 이동 중인 숫자는 매번 다른 형상이므로 캐시 조회·등록을 생략한다.
        def moving_project(px, py):
            return plane.point(reference_width - width + px, py)
        def moving_shadow(px, py):
            px, py = moving_project(px, py)
            return px + hm.COUNTER_SHADOW_OFFSET[0], py + hm.COUNTER_SHADOW_OFFSET[1]

        ink_bottom = ink_height * scale
        viewport = Rect(0, 0, width, ink_bottom)
        self.counter_base(project, width, ink_bottom, opacity)
        if self._panel_layout_only:
            return
        text_alpha = opacity * self.text_flicker()
        def draw_digits(moving):
            x = 0
            for before, after, slot_width in zip(old, new, widths):
                changes = visual.moving and before != after and after != ','
                if changes == moving:
                    projections = (moving_shadow, moving_project) if moving else (shadow, project)
                    for projection, color in zip(projections, (c['counter_shadow'], c['text'])):
                        self.rolling_digit(visual, before, after, x, height, role, color, projection,
                                           text_alpha, scale, viewport, slot_width * scale, smear=False)
                x += slot_width * scale
        if visual.moving and any(a != b and b != ',' for a, b in zip(old, new)):
            with self.counter_motion_blur(visual, project, width, height, ink_bottom, scale,
                                          resolution_scale=settings.get("blur_resolution_scale", 1)):
                draw_digits(True)
        draw_digits(False)
        label_text = self.config.labels[label]
        label_role = f"{label}_label"
        label_width = r.text_size(label_text, label_role)[0] + max(0, len(label_text) - 1) * label_spacing_pixels
        label_x = width - label_width - self.style['counter_label_right_inset_pixels']
        label_y = ink_bottom + self.style["counter_plaque_height_pixels"] + self.style['counter_label_gap_pixels']
        if label_spacing_pixels == 0:
            r.warped_text(label_text, label_x, label_y, label_role, c["muted"], project, text_alpha)
            return
        for char in label_text:
            r.warped_text(char, label_x, label_y, label_role, c["muted"], project, text_alpha)
            label_x += r.text_size(char, label_role)[0] + label_spacing_pixels

    @contextmanager
    def counter_motion_blur(self, visual, project, width, height, ink_bottom, scale, *, resolution_scale=1):
        """변하는 숫자만 실제 화면 이동축에 연속 GPU 필터를 적용한다."""
        settings = self.style['counter_motion_blur']
        # 로드아웃과 같이 순간 속도에 노출 시간을 곱한다. 탄성 보간의 속도는 중앙 차분으로 구한다.
        epsilon = min(0.0001, visual.duration_seconds * 0.001)
        low = max(0, visual.elapsed_seconds - epsilon)
        high = min(visual.duration_seconds, visual.elapsed_seconds + epsilon)
        before = replace(visual, elapsed_seconds=low).vertical_progress
        after = replace(visual, elapsed_seconds=high).vertical_progress
        velocity = (after - before) / max(0.000001, high - low)
        travel = -height * velocity * settings['shutter_seconds']
        a, b = project(width / 2, 0), project(width / 2, travel)
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = hypot(dx, dy)
        if length <= 0.001:
            yield
            return
        distance = min(settings['max_length_pixels'] * scale, length * settings['displacement_scale'])
        motion = dx / length * distance, dy / length * distance
        strength = settings['strength']
        corners = tuple(project(x, y) for x, y in ((0, 0), (width, 0), (width, ink_bottom), (0, ink_bottom)))
        xs, ys = zip(*corners)
        bounds = Rect(min(xs) - 2, min(ys) - 2, max(xs) - min(xs) + 7, max(ys) - min(ys) + 7)
        bias = settings['forward_bias']
        reach = (1 + bias) / 2
        pad_x = max(settings['overscan_pixels'], abs(motion[0]) * reach + 8)
        pad_y = max(settings['overscan_pixels'], abs(motion[1]) * reach + 8)
        clip = Rect(bounds.x - pad_x, bounds.y - pad_y, bounds.width + pad_x * 2, bounds.height + pad_y * 2)
        with self.renderer.clip(clip):
            with self.renderer.directional_blur(bounds, motion, strength, settings['samples'], forward_bias=bias,
                                                 resolution_scale=resolution_scale):
                yield

    def rolling_digit(self, visual, before, after, x, height, role, color, project, opacity, scale, viewport,
                      slot_width=None, *, smear=True):
        """v01의 탄성 이동·퇴장 감쇠·방향성 잔상을 투영면 안에서 재사용한다."""
        r, settings = self.renderer, self.config.data['damage_counter']
        moving = visual.moving and before != after and after != ','
        new_slot = moving and before == ' '
        progress = visual.progress if moving else 1
        vertical = visual.vertical_progress if moving else 1
        faces = ((before, -height * vertical, (1 - progress) ** settings['outgoing_fade_power']),
                 (after, height * (1 - vertical), 1)) if moving else ((after, 0, 1),)
        if new_slot:
            faces = ((after, 0, 1),)
            viewport = Rect(x, viewport.y, slot_width or viewport.width, viewport.height)
        samples = settings['blur_samples'] if moving and smear else 0
        passes = [(0, 0, 1)]
        if samples:
            previous = replace(visual, elapsed_seconds=max(0, visual.elapsed_seconds - settings['blur_shutter_seconds']))
            travel = height * (vertical - previous.vertical_progress)
            strength = settings['blur_opacity'] * 4 * progress * (1 - progress) * min(
                1, abs(travel) / max(1, height * 0.2))
            length = min(settings['blur_length_pixels'] * scale, abs(travel))
            direction = 1 if travel >= 0 else -1
            dx, dy = settings['blur_direction']
            norm = hypot(dx, dy)
            passes[0] = (0, 0, 1 - strength)
            weight_sum = samples * (samples + 1) / 2
            for sample in range(samples, 0, -1):
                distance = length * sample / samples
                # 숫자가 지나온 쪽에 잔상을 남긴다. 탄성 반전 때는 방향도 뒤집는다.
                passes.append((-dx / norm * distance * direction, -dy / norm * distance * direction,
                               strength * (samples + 1 - sample) / weight_sum))
        for char, top, alpha in faces:
            if char == ' ':
                continue
            width = r.text_size(char, role)[0] * scale
            left = x + ((slot_width - width) / 2 if slot_width is not None else 0)
            if new_slot:
                left += (slot_width or width) * (1 - progress)
            for smear_x, smear_y, weight in passes:
                if weight > 0:
                    r.warped_text(char, left + smear_x, top + smear_y, role, color, project,
                                  opacity * alpha * weight, scale_x=scale, scale_y=scale, clip_rect=viewport)

    def draw_batch(self):
        batch = getattr(type(self.renderer), 'hud_batch', None)
        return batch(self.renderer) if batch is not None else nullcontext()

    def can_batch_combat_panels(self):
        r = self.renderer
        return (self.batch_combat_scanlines and getattr(type(r), "scanline_batch", None) is not None
                and r.mask_tint_cache and r.batch_queue.enabled)

    def batch_panel_scanlines(self, *, derive_ranges=False):
        batch = getattr(type(self.renderer), "scanline_batch", None)
        if batch is not None and self.batch_combat_scanlines and self._panel_draw_phase not in ("content", "range"):
            return batch(self.renderer, derive_ranges=True) if derive_ranges else batch(self.renderer)
        return nullcontext()

    @contextmanager
    def panel_draw_phase(self, phase):
        previous = self._panel_draw_phase
        self._panel_draw_phase = phase
        try:
            yield
        finally:
            self._panel_draw_phase = previous

    def paint_combat_panel_backgrounds(self, state, opacity, offset_x, **options):
        previous = self._panel_layout_only
        self._panel_layout_only = True
        try:
            with (self.panel_draw_phase("background"),
                  self.batch_panel_scanlines(derive_ranges=self._panel_y_ranges is None) as ranges):
                collect_combat_panels(self, state, opacity, offset_x, **options)
            if ranges is not None:
                self._panel_y_ranges = tuple(ranges)
        finally:
            self._panel_layout_only = previous

    def combat(self, state, damage_visuals=(), opacity=1, offset_x=0, *, scanline_visual=None, **kwargs):
        with self.draw_batch(), self.scanline_frame(scanline_visual, combat=True):
            self._combat(state, damage_visuals, opacity, offset_x, scanline_visual=scanline_visual, **kwargs)

    @themed_widget("global")
    def _combat(self, state, damage_visuals=(), opacity=1, offset_x=0, *,
               counter_visual=None, combo_visual=None, counters_opacity=1, counter_motion_visual=None,
               cursor_position=None, player_trailing_ratio=None, target_trailing_ratio=None,
               absorption_trails=(), scanline_visual=None, dialogue_visual=None, lock_visuals=None,
               player_damage_flashes=(), target_damage_flashes=(), counter_message_opacity=None, player_screen=None,
               loadout_visual=None, weapon_swap_visual=None,
               player_hit_visual=HealthHitVisual(), target_hit_visual=HealthHitVisual(), particle_system=None,
               defeated_targets=(), break_visuals=(), selected_target_id=None, energy_flash=0, level_visual=None,
               overdrive_visual=None, ultimate_visual=None,
                 energy_tint_ratio=None, energy_visual=None, minimap_player_position=None, minimap_player_facing=None,
                 crosshair=None):
        if self._panel_layout_only:
            collect_combat_panels(self, state, opacity, offset_x,
                counter_visual=counter_visual, combo_visual=combo_visual,
                counters_opacity=counters_opacity, counter_motion_visual=counter_motion_visual,
                player_hit_visual=player_hit_visual, dialogue_visual=dialogue_visual,
                loadout_visual=loadout_visual, weapon_swap_visual=weapon_swap_visual)
            return
        r, c, hud = self.renderer, self.config.colors, state.hud
        scale = self.style["hud_scale"]
        width, height = self.config.window["width"], self.config.window["height"]
        batch_panels = self.can_batch_combat_panels()
        if not batch_panels and self.shows("minimap"):
            with r.scaled(self.style["map_scale"], self.layout["minimap"][:2]):
                self.minimap(hud, opacity, scanline_visual, player_position=minimap_player_position,
                             player_facing=minimap_player_facing, range_scale=state.minimap_range)
        if self.shows("radar"):
            self.radar(hud.radar_contacts, opacity, center=player_screen,
                       scale=state.radar_scale, solid_ratio=state.radar_solid_ratio)
        if not self.shows("targets"):
            lock_visuals, break_visuals, defeated_targets = (), (), ()
        body = state.target_body
        target_anchor = ((body.x + body.width / 2, body.y + body.height / 2)
                         if body is not None else self.config.actor_anchor("target"))
        active_break = next((visual for visual in break_visuals if visual.target_id == selected_target_id), None)
        broken_ids = {visual.target_id for visual in break_visuals if visual.marker is not None}
        break_bar_ids = {visual.target_id for visual in break_visuals}
        if self.shows("targets"):
            with r.scaled(scale, target_anchor):
                self.target(state, opacity, offset_x, draw_marker=lock_visuals is None and active_break is None)
                x, y, bar_width, bar_height = self.layout["target_hp"]
                dx, dy = self.layout["target_hp_offset_pixels"]
                x, y = target_anchor[0] + dx, target_anchor[1] + dy
                hit_x, hit_y = self.health_hit_offset(target_hit_visual)
                x, y = x + hit_x, y + hit_y
                target_rect = (x, y, bar_width, bar_height)
                if hud.target and hud.target.health.current > 0:
                    with widget_colors(self, "target"):
                        self.meter("target_hp", hud.target.health.ratio, "enemy", opacity, target_trailing_ratio,
                                   rect=target_rect, damage_flashes=target_damage_flashes)
                        if active_break is not None:
                            self.target_break_meter(active_break, target_rect, opacity)
                        label_y = y + bar_height + (hm.TARGET_LABEL_GAP_WITH_BREAK if active_break is not None
                                                    else hm.TARGET_LABEL_GAP)
                        r.text("TARGET", x + bar_width, label_y, "target_heading", c["muted"], opacity, align="right")
        for visual in defeated_targets:
            if visual.target_id in break_bar_ids:
                continue
            body = visual.body
            center = (body.x + body.width / 2, body.y + body.height / 2)
            dx, dy = self.layout['target_hp_offset_pixels']
            _, _, bar_width, bar_height = self.layout['target_hp']
            rect = (center[0] + dx, center[1] + dy, bar_width, bar_height)
            with r.scaled(scale, center), widget_colors(self, "target"):
                self.meter('target_hp', visual.current_ratio, 'enemy', opacity * visual.opacity,
                           visual.trailing_ratio, rect=rect)
                r.text('TARGET', rect[0] + bar_width, rect[1] + bar_height + hm.TARGET_LABEL_GAP, 'target_heading',
                       c['muted'], opacity * visual.opacity, align='right')
        if lock_visuals is not None:
            for visual in lock_visuals:
                if visual.target_id in broken_ids:
                    continue
                body = visual.body
                with r.scaled(scale, (body.x + body.width / 2, body.y + body.height / 2)):
                    self.lock_marker(visual, opacity, offset_x)
        for visual in break_visuals:
            body = visual.body
            center = (body.x + body.width / 2, body.y + body.height / 2)
            with r.scaled(scale, center):
                if visual.target_id != selected_target_id:
                    dx, dy = self.layout["target_hp_offset_pixels"]
                    rect = (center[0] + dx, center[1] + dy, bar_width, bar_height)
                    with widget_colors(self, "target"):
                        self.meter("target_hp", visual.health_ratio, "enemy", opacity * visual.opacity, rect=rect)
                        self.target_break_meter(visual, rect, opacity)
                if visual.marker is not None:
                    self.lock_marker(visual.marker, opacity, offset_x, broken=True)
        equipment_layout = self.weapon_layout(hud, offset_x, loadout_visual, weapon_swap_visual)
        if not self.shows("damage"):
            damage_visuals = ()
        if batch_panels:
            if damage_visuals:
                self.draw_damage_popups(damage_visuals, opacity, offset_x)
            self.paint_combat_panel_backgrounds(state, opacity, offset_x,
                counter_visual=counter_visual, combo_visual=combo_visual, counters_opacity=counters_opacity,
                counter_motion_visual=counter_motion_visual, player_hit_visual=player_hit_visual,
                dialogue_visual=dialogue_visual, loadout_visual=loadout_visual, weapon_swap_visual=weapon_swap_visual,
                player_trailing_ratio=player_trailing_ratio, player_damage_flashes=player_damage_flashes,
                equipment_layout=equipment_layout)
        with self.panel_draw_phase("content" if batch_panels else None):
            if batch_panels and self.shows("minimap"):
                with r.scaled(self.style["map_scale"], self.layout["minimap"][:2]):
                    self.minimap(hud, opacity, scanline_visual, player_position=minimap_player_position,
                                 player_facing=minimap_player_facing, range_scale=state.minimap_range)
            if self.shows("resources"):
                with r.scaled(scale, (width / 2, height)):
                    self.resources(state, opacity, offset_x, player_trailing_ratio,
                                   damage_flashes=player_damage_flashes, hit_visual=player_hit_visual,
                                   energy_flash=energy_flash, level_visual=level_visual,
                                   overdrive_visual=overdrive_visual, ultimate_visual=ultimate_visual,
                                   energy_tint_ratio=energy_tint_ratio, energy_visual=energy_visual)
            if self.shows("weapons"):
                with r.scaled(self.style["equipment_scale"], (width, height)):
                    self.weapons(hud, opacity, offset_x, layout=equipment_layout)
            if self.shows("swap_slot"):
                self.shared_swap_slot(hud, opacity, recovery_ratio=state.back_weapon_recovery_ratio,
                                      counter_recovery_ratio=state.counter_recovery_ratio)
            if self.shows("counters"):
                self.combat_counters(hud, opacity * counters_opacity, combo_visual, counter_visual,
                                     counter_motion_visual)
            counter_alpha = float(state.counter) if counter_message_opacity is None else counter_message_opacity
            if counter_alpha > 0:
                text_scale = self.style["counter_text_scale"]
                with r.scaled(scale, self.layout["counter_message"]):
                    r.text("COUNTER!", *self.layout["counter_message"], "v2_counter", c["warning"],
                           opacity * counter_alpha, scale_x=text_scale, scale_y=text_scale)
            if not batch_panels and damage_visuals:
                self.draw_damage_popups(damage_visuals, opacity, offset_x)
            self.absorption(absorption_trails, opacity, particle_system,
                            (1 if state.overdrive else state.overdrive_charge_ratio) if energy_tint_ratio is None else energy_tint_ratio,
                            level=state.energy_level)
            self.dialogue(state.dialogue, opacity, scanline_visual, panel_visual=dialogue_visual)
        if cursor_position is not None and self.shows("cursor"):
            x, y = cursor_position
            aim = crosshair or CrosshairState("smg" if hud.active_weapon_kind == "ranged" else "melee")
            # 벌어짐은 화면 거리로 계산하므로 HUD 배율을 미리 나눈다.
            aim = replace(aim, distance_pixels=aim.distance_pixels / scale)
            with r.scaled(scale, (x, y)):
                r.vertex_triangles(crosshair_vertices(x, y, aim, color=c["crosshair"], outline_color=c["background"],
                                                      low_color=c["damage_number"], opacity=opacity))

    def combat_counters(self, hud, alpha, combo_visual, counter_visual, counter_motion_visual):
        """배치 계산과 실제 표시가 같은 카운터 폭·이동·클립을 사용한다."""
        r = self.renderer
        scale, width = self.style["hud_scale"], self.config.window["width"]
        combo_visual = combo_visual or CounterVisual(hud.combo_count, hud.combo_count, 1, 1)
        counter_visual = counter_visual or CounterVisual(hud.total_damage_dealt, hud.total_damage_dealt, 1, 1)
        for visual, role, label, y in ((combo_visual, "combo_number", "combo", self.layout["hit_y"]),
                                     (counter_visual, "damage_total", "damage", self.layout["damage_y"])):
            settings = self.style["counters"][label]
            right = width - settings["right_margin_pixels"]
            with r.scaled(scale * settings["ui_scale"], (right, y)):
                motion = counter_motion_visual
                if motion is None:
                    self.perspective_counter(visual, role, label, y, alpha)
                elif motion.fraction > 0:
                    digits = max(len(format(visual.previous_value, ",")), len(format(visual.value, ",")))
                    span = max(r.text_size("0", role)[0], r.text_size(",", role)[0]) * digits * settings["text_scale"] + hm.COUNTER_CLIP_EXTRA_WIDTH
                    height = r.text_size("0", role)[1] * settings["text_scale"] + hm.COUNTER_CLIP_EXTRA_HEIGHT
                    left = right - span
                    clip_left = right - span * motion.fraction if motion.entering else left
                    clip = Rect(clip_left, y - hm.COUNTER_CLIP_RISE, span * motion.fraction, height)
                    with r.translated(motion.offset_x, 0), r.clip(clip):
                        self.perspective_counter(visual, role, label, y, alpha,
                                                 label_spacing_pixels=motion.label_spacing_pixels)
