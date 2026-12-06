"""무기 카드 시안의 내용 표시. 입력·전환 시간·게임 속성 판정을 소유하지 않는다."""

from functools import lru_cache
from math import hypot

from ferrial_drive.ui.components import Rect


@lru_cache(maxsize=32)
def _auxiliary_frame(left, top, size, accent):
    """정사각 패널과 바로 아래 강조선을 위치별로 한 번만 만든다. 필터 배치도 함께 둔다."""
    from ferrial_drive.ui.hud_renderer import filter_geometry

    def band(y, height):
        return ((left, y), (left + size, y), (left + size, y + height), (left, y + height))

    surface, strip = (band(top, size),), (band(top + size, accent),)
    return tuple((polygons, filter_geometry(polygons)) for polygons in (surface, strip))


# 압축형 무장 표시(compact). 근접 위·원거리 아래 순서를 유지하고 활성 행만 크게 그린다.
# 행 높이·폭은 (비활성 값, 활성에서 더하는 값) px이다.
COMPACT_ROW_HEIGHT, COMPACT_ROW_WIDTH, COMPACT_ROW_GAP = (42, 30), (180, 100), 14
COMPACT_RIGHT_INSET, COMPACT_BOTTOM_INSET, COMPACT_INACTIVE_ALPHA = 28, 14, 0.62
COMPACT_IMAGE_HEIGHT, COMPACT_IMAGE_WIDTH = (34, 12), 130
COMPACT_IMAGE_INSET = 8
COMPACT_NAME_INSET, COMPACT_UNDERLINE_PIXELS = 28, 128
# 탄창 칸: 개수, 사이 간격, 높이, 기울기(px)와 빈 칸 불투명도
MAGAZINE_CELLS, MAGAZINE_GAP, MAGAZINE_PIXELS, MAGAZINE_LEAN, MAGAZINE_EMPTY_ALPHA = 12, 3, 5, 2, 0.22


def compact_rows(rect, gap, ranged_weight):
    """무장 설정 사각형에서 {종류: (왼쪽, 위, 오른쪽, 높이, 활성 비중)}을 정한다. `gap`은 카드 간격이다."""
    x, y, width, height = rect
    right = x + width - COMPACT_RIGHT_INSET
    bottom = y + height * 2 + gap - COMPACT_BOTTOM_INSET
    weights = {"melee": 1 - ranged_weight, "ranged": ranged_weight}
    heights = {kind: COMPACT_ROW_HEIGHT[0] + COMPACT_ROW_HEIGHT[1] * weight for kind, weight in weights.items()}
    top = bottom - sum(heights.values()) - COMPACT_ROW_GAP
    rows = {}
    for kind, weight in weights.items():
        left = right - (COMPACT_ROW_WIDTH[0] + COMPACT_ROW_WIDTH[1] * weight)
        rows[kind] = left, top, right, heights[kind], weight
        top += heights[kind] + COMPACT_ROW_GAP
    return rows


def compact_stack_height():
    """두 행이 차지하는 높이. 활성 비중의 합이 1이므로 전환 중에도 같다."""
    return 2 * COMPACT_ROW_HEIGHT[0] + COMPACT_ROW_HEIGHT[1] + COMPACT_ROW_GAP


def magazine_cells(rounds, capacity):
    """남은 탄이 있으면 최소 한 칸을 채운다."""
    return min(MAGAZINE_CELLS, -(-rounds * MAGAZINE_CELLS // capacity))


def draw_compact_row(view, weapon, kind, row, opacity):
    """면 없는 무장 행. 활성 행은 이름·사선·탄창 받침선을, 비활성 행은 작은 실루엣과 가는 선을 보인다.

    잔탄은 숫자 없이 활성 행의 탄창 칸으로만 보인다.
    """
    left, top, right, height, weight = row
    r, c, accent = view.renderer, view.config.colors, view.ui_accent
    image_height = COMPACT_IMAGE_HEIGHT[0] + COMPACT_IMAGE_HEIGHT[1] * weight
    view.weapon_image(weapon, kind, Rect(right - COMPACT_IMAGE_INSET - COMPACT_IMAGE_WIDTH,
                                         top + (height - image_height) / 2, COMPACT_IMAGE_WIDTH, image_height),
                      opacity)
    if weight <= 0.5:
        view.polygon(((right - COMPACT_UNDERLINE_PIXELS, top + height), (right, top + height),
                      (right, top + height + 1), (right - COMPACT_UNDERLINE_PIXELS, top + height + 1)),
                     accent, opacity * 0.45, filled=True)
        return
    r.text(weapon.name, left + COMPACT_NAME_INSET, top, "v2_weapon_name", c["muted"], opacity,
           max_width=right - left - COMPACT_NAME_INSET - COMPACT_IMAGE_INSET)
    view.polygon(((left + 14, top + 2), (left + 19, top + 2), (left + 3, top + height + 2),
                  (left - 2, top + height + 2)), accent, opacity, filled=True)
    base_y, base_left = top + height + 2, left - 2
    span = right - base_left
    if weapon.rounds is None or weapon.capacity_rounds is None:
        view.polygon(((base_left, base_y), (right, base_y), (right - 1, base_y + 2), (base_left - 1, base_y + 2)),
                     accent, opacity, filled=True)
    else:
        filled = magazine_cells(weapon.rounds, weapon.capacity_rounds)
        cell = (span - MAGAZINE_GAP * (MAGAZINE_CELLS - 1)) / MAGAZINE_CELLS
        for index in range(MAGAZINE_CELLS):
            x = base_left + index * (cell + MAGAZINE_GAP)
            view.polygon(((x + MAGAZINE_LEAN, base_y), (x + cell + MAGAZINE_LEAN, base_y),
                          (x + cell, base_y + MAGAZINE_PIXELS), (x, base_y + MAGAZINE_PIXELS)),
                         accent, opacity * (1 if index < filled else MAGAZINE_EMPTY_ALPHA), filled=True)
    view.polygon(((base_left, base_y + 9), (base_left + span * 0.34, base_y + 9),
                  (base_left + span * 0.34, base_y + 10), (base_left, base_y + 10)),
                 accent, opacity * 0.5, filled=True)


def draw_attribute_icon(view, attribute, x, y, size, opacity):
    """불은 도형으로, 아직 도안이 없는 추가 속성은 머리글자로 표시한다."""
    color = view.config.colors["text"]
    if attribute.upper() == "FIRE":
        flame = ((0.48, 0), (0.68, 0.33), (0.82, 0.23), (0.95, 0.62),
                 (0.78, 0.93), (0.38, 1), (0.08, 0.75), (0.12, 0.43),
                 (0.34, 0.58), (0.31, 0.27))
        view.polygon(tuple((x + u * size, y + v * size) for u, v in flame),
                     color, opacity, filled=True)
    else:
        view.renderer.text(attribute[:1].upper(), x + size / 2, y, "hud_small", color,
                           opacity, align="center", scale_x=0.8, scale_y=0.8)


def draw_auxiliary_slot(view, weapon, left, top, diameter, opacity):
    """이미지 캐시를 재사용하며 투명 문양은 공통 정사각 패널 위에 합성한다."""
    settings = view.style["shared_swap_slot"]
    kind = "empty" if weapon.auxiliary_image_path else weapon.auxiliary_kind or "empty"
    path = view.config.path.parent / settings["images"][kind]
    if kind in settings.get("glyph_kinds", []):
        surface, strip = _auxiliary_frame(left, top, diameter, settings["accent_pixels"])
        view.renderer.filtered_polygons(surface[0], view.config.colors["panel_surface"],
                                        opacity * view.style["surface_opacity"], 2, geometry=surface[1])
        view.renderer.filtered_polygons(strip[0], view.ui_accent, opacity, 2, geometry=strip[1])
        inset = settings["glyph_inset_pixels"]
        size = diameter - inset * 2
        top += inset - settings["glyph_lift_pixels"]
        view.renderer.image(path, Rect(left + inset, top, size, size), opacity,
                            tint=view.config.colors["text"] if view.hud_theme is not None else "#FFFFFF")
        return
    view.renderer.image(path, Rect(left, top, diameter, diameter), opacity)
    if weapon.auxiliary_image_path:
        size = diameter * settings["icon_scale"] * 0.75
        view.renderer.image(weapon.auxiliary_image_path,
                            Rect(left + (diameter - size) / 2, top + (diameter - size) / 2, size, size), opacity)


def draw_weapon_card(view, weapon, kind, left, top, right, height, opacity):
    """카드 전체가 호출자의 이동·배율·투명도·블러 안에서 함께 그려진다."""
    r, c, settings = view.renderer, view.config.colors, view.style["weapon_card"]
    gap = settings["content_left_pixels"]
    content_left = left + gap
    band_height = settings["band_height_pixels"]
    band_top = top + height - band_height
    spine_width = settings["spine_width_pixels"]
    spine_top = top + 1
    spine_bottom = top + height
    slope = settings["spine_slant_pixels"] / (height - 1)
    horizontal_width = spine_width * hypot(1, slope)
    upper_width = settings["spine_upper_width_pixels"]
    upper_horizontal_width = upper_width * hypot(1, slope)

    def spine_x(y):
        return content_left + slope * (spine_bottom - y)

    spine_band_x = spine_x(band_top)
    label_width = settings["kind_width_pixels"]
    label_left = right - label_width
    right_cut = settings["right_cut_pixels"]
    band = ((spine_band_x, band_top), (label_left - 5, band_top),
            (label_left, band_top + 5), (right, band_top + 5),
            (right - right_cut, top + height), (content_left, top + height))
    # 단차가 있는 띠는 볼록한 두 면으로 나눠 삼각형이 오목한 모서리를 침범하지 않게 한다.
    main_band = band[:3] + ((label_left, top + height), band[-1])
    kind_band = (band[2], band[3], band[4], (label_left, top + height))
    with view.batch_panel_scanlines():
        for surface in (main_band, kind_band):
            view.panel_layer(surface, c["panel_surface"], opacity, grain=True)
    if view._panel_layout_only:
        return
    if weapon.base_attribute:
        text_left = spine_band_x + horizontal_width + 5
        clip = Rect(text_left, band_top, max(0, label_left - text_left - 9), band_height)
        spacing = settings.get("attribute_letter_spacing_pixels", 0)
        tw, th = r.text_size(weapon.base_attribute, "v2_weapon_attribute", letter_spacing_pixels=spacing)
        scale = min(1, clip.width / max(1, tw))
        r.text(weapon.base_attribute, clip.x, band_top + (band_height - th) / 2,
               "v2_weapon_attribute", c["text"], opacity * settings["attribute_opacity"],
               scale_x=scale, clip_rect=clip, letter_spacing_pixels=spacing,
               stroke_inset_pixels=settings.get("attribute_stroke_inset_pixels", 0))
    # 가는 선의 아래 시작점을 굵은 선의 오른쪽 위 끝에 붙인다.
    upper_bottom = spine_band_x + horizontal_width
    upper_top = upper_bottom + slope * (band_top - spine_top)
    line_mid_x = (upper_bottom + upper_top + upper_horizontal_width) / 2
    content_start = max(line_mid_x, upper_top + upper_horizontal_width) + settings["content_gap_pixels"]
    lower = ((content_left, spine_bottom), (spine_band_x, band_top),
             (spine_band_x + horizontal_width, band_top), (content_left + horizontal_width, spine_bottom))
    view.polygon(lower, view.ui_accent, opacity * 0.9, filled=True)
    upper = ((upper_bottom, band_top), (upper_top, spine_top),
             (upper_top + upper_horizontal_width, spine_top), (upper_bottom + upper_horizontal_width, band_top))
    view.polygon(upper, view.ui_accent, opacity * 0.9, filled=True)

    text_alpha = opacity * view.style["weapon_text_opacity"]
    name_x = content_start
    ammo_width = 0 if weapon.rounds is None else r.text_size(str(weapon.rounds), "v2_ammo")[0]
    ammo_reserve = max(settings["ammo_min_width_pixels"], ammo_width + 12)
    name_width = max(1, right - name_x - ammo_reserve)
    name_size = r.text_size(weapon.name, "v2_weapon_name")
    name_scale = min(1, name_width / max(1, name_size[0]))
    r.text(weapon.name, name_x, top + 2, "v2_weapon_name", c["text"], text_alpha,
           scale_x=name_scale, scale_y=name_scale)
    image_top = top + settings["image_top_pixels"]
    image_left = content_start
    image_width = max(1, right - image_left - ammo_reserve)
    view.weapon_image(weapon, kind, Rect(image_left, image_top, image_width,
                                       max(1, band_top - image_top - 5)), opacity)
    if weapon.rounds is not None:
        r.gradient_text(str(weapon.rounds), right - ammo_width - 6, top + 9, "v2_ammo", c["text"],
                        text_alpha, gradient_bottom_ratio=settings.get("ammo_gradient_bottom_ratio", 1))
    label = "MELEE" if kind == "melee" else "RANGED"
    label_w, label_h = r.text_size(label, "v2_weapon_kind")
    label_scale = min(1, (label_width - right_cut - 9) / max(1, label_w), (band_height - 7) / max(1, label_h))
    r.text(label, right - right_cut - 6, band_top + 6 + (band_height - 6 - label_h * label_scale) / 2,
           "v2_weapon_kind", c["text"], text_alpha, align="right", scale_x=label_scale, scale_y=label_scale)

    icon_size = settings["additional_icon_pixels"]
    step = icon_size + settings["additional_icon_gap_pixels"]
    # 영역이 좁으면 추가 속성 아이콘 전체를 같은 비율로 줄인다.
    icon_width = max(0, len(weapon.additional_attributes) * step - settings["additional_icon_gap_pixels"])
    icon_scale = min(1, ammo_reserve / max(1, icon_width))
    for index, attribute in enumerate(weapon.additional_attributes):
        draw_attribute_icon(view, attribute, right - icon_width * icon_scale + index * step * icon_scale,
                            band_top - icon_size * icon_scale - 4, icon_size * icon_scale, text_alpha)
    # 보조 기능은 HUD의 공통 스왑 슬롯에서 한 번 표시한다.
