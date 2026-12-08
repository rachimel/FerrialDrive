"""훈련장 좌표·명중과 HUD 시연 기능을 연결한다. 창·게임 입력은 실행부가 소유한다."""

from dataclasses import replace
import json
from math import hypot, isfinite
from pathlib import Path

from ferrial_drive.ui.components import Rect
from ferrial_drive.ui.energy import EnergyCharge
from ferrial_drive.ui.state import Health, RadarContact
from .break_feedback import BREAK_COLOR, BreakFeedback, BreakVisual
from .preview import HudPreview
from .hud_state import DialogueInfo
from .radar import RadarMotion
from .target_columns import TargetColumns
from .target_entries import TargetEntries


class MovementHud(HudPreview):
    manual_lock_id = None
    target_columns = None  # 교전 표적의 좌표 원본. 인스턴스마다 만들며, 없는 HUD는 항목이 좌표를 갖는다.

    def __init__(self, config_path, preset_path, *, camera_motion_blur=None, settings_store=None, theme_file=None, overdrive_settings=None, energy_settings=None, targeting=None, player=None, initial_scene="combat", continuation=None):
        if (targeting or {}).get("acquisition", "visible") != "visible":
            raise ValueError("훈련장 록온 획득은 화면 가시성을 사용한다.")
        self.distance_switch = {"enabled": False, "far_ratio": .7, "near_ratio": .55,
            "closer_ratio": .75, "switch_delay_seconds": .25,
            **(targeting or {}).get("screen_distance_switch", {})}
        settings = self.distance_switch
        if (type(settings["enabled"]) is not bool
                or any(not isfinite(settings[key]) for key in settings if key != "enabled")
                or not 0 < settings["near_ratio"] < settings["far_ratio"]
                or not 0 < settings["closer_ratio"] < 1
                or settings["switch_delay_seconds"] < 0):
            raise ValueError("화면 거리 교체 비율·대기 시간이 유효하지 않다.")
        self.player = player
        super().__init__(config_path, initial_scene=initial_scene, preset_path=preset_path, theme_file=theme_file,
                         overdrive_settings=overdrive_settings, energy_settings=energy_settings,
                         continuation=continuation)
        if settings_store is not None:
            self.graphics_settings.store = settings_store
            self.graphics_settings.saved = self.graphics_settings.draft = settings_store.load()
        if camera_motion_blur is not None:
            self.config.data["v2"]["camera_motion_blur"].update(camera_motion_blur)
        self.config.data["v2"]["map_walls"] = []
        self.config.buttons["menu"] = tuple(replace(button, label="훈련장 진입") if button.action == "show_hud"
                                            else button for button in self.config.buttons["menu"])
        self.world_camera = None
        self.map_position = (0.5, 0.5)
        # 고정 맵의 미니맵 환산. 없으면 정사각 훈련장 크기를 기준으로 한다.
        self.map_fit = None
        self.read_break_ratio = None
        self.broken_ids = ()
        self.reset_training()

    def set_hud(self, **changes):
        if self.player is not None and "player_health" in changes:
            self.player.health = changes["player_health"]
        super().set_hud(**changes)

    def _damage_health(self, target_id, health, amount, *, overkill=False):
        if target_id is not None or self.player is None:
            return super()._damage_health(target_id, health, amount, overkill=overkill)
        if type(amount) is not int or amount < 0:
            raise ValueError("피해량은 0 이상의 정수여야 한다.")
        before, after = self.player.damage(amount)
        return before / self.player.health.maximum, self.player.health, before - after

    def absorb(self, *, target_id=None, carriers=None):
        if carriers and not self.state.overdrive:
            super().absorb(target_id=target_id, carriers=carriers)
        else:
            # 폭발·추가 베기·Overdrive도 기존 보상은 지급하되 HUD로 향하는 잔상은 만들지 않는다.
            gain = self.config.data["v2"]["energy_absorption"]["gain_ratio"]
            self.pending_recovery.append((self.absorption.duration_seconds, gain))

    def reset_training(self):
        """훈련장 시연 상태만 초기화한다. 외부 이동 카메라는 보존한다."""
        super().reset()
        self.visibility_released_ids = set()
        self.distance_switch_active = False
        self.player_world_bounds = None
        if getattr(self, "world_camera", None) is not None:
            self.camera = self.world_camera
        self.reset_targets()
        self.set_hud(player_health=Health(self.state.hud.player_health.maximum, self.state.hud.player_health.maximum),
                     combo_count=0, total_damage_dealt=0, active_weapon_kind="melee", radar_contacts=())
        self.player_health.reset(1)
        self.hit_counter.set_value(0)
        self.damage_counter.set_value(0)
        self.counter_motion.reset(0)
        self.weapon_swap.reset("melee")
        self.set_energy_charge(EnergyCharge(0))
        self.state = replace(self.state, counter=False)
        self.dash_override = None
        self.radar_motion = RadarMotion(self.config.data["radar"]["motion"])
        self.map_facing = None

    def reset_targets(self):
        """적 항목·표적 열·록온·Break 표시만 비운다. 적 배치를 통째로 바꿀 때 쓴다."""
        self.enemies = TargetEntries()
        self.target_columns = TargetColumns()
        self._tracks_encounter_geometry = False
        self._visible_geometry = None
        self.auto_target.reset()
        self.apply_target(None)
        self.set_manual_lock(None)
        self.defeated_targets.tracks.clear()
        self.lock_motion.reset(None, None)
        self.break_tracks = {}
        self.break_visuals = ()

    def refill_health(self):
        """기체 HP를 최대로 채운다."""
        maximum = self.state.hud.player_health.maximum
        self.set_hud(player_health=Health(maximum, maximum))
        self.player_health.reset(1)

    def load_icon_manifest(self, path):
        """로컬 제작 아이콘을 연결하고 초기화 뒤에도 같은 원본을 사용한다."""
        path = Path(path).resolve()
        manifest = json.loads(path.read_text(encoding="utf-8"))
        if manifest.get("version") != 1:
            raise ValueError("HUD 아이콘 명세 버전은 1이어야 한다.")
        resolved = {}
        for category in ("slot_images", "weapon_images"):
            resolved[category] = {}
            for key, value in manifest.get(category, {}).items():
                image = (path.parent / value).resolve()
                if not image.is_file():
                    raise FileNotFoundError(f"HUD 아이콘 파일이 없다: {image}")
                resolved[category][key] = str(image)
        self.config.data["v2"]["style"]["shared_swap_slot"]["images"].update(resolved["slot_images"])
        self.config.data["v2"]["style"]["shared_swap_slot"]["glyph_kinds"] = manifest.get("slot_glyph_kinds", [])
        for loadout in self.preset["loadouts"]:
            for kind in ("melee", "ranged"):
                weapon = loadout[kind]
                if weapon["name"] in resolved["weapon_images"]:
                    weapon["image_path"] = resolved["weapon_images"][weapon["name"]]
        self.reset_training()

    @property
    def scene(self):
        return self.transition.target

    @scene.setter
    def scene(self, value):
        if value == "menu":
            self.refresh_continue()
        self.transition.request(value)
        self.inputs.reset()
        self.aiming = False

    @property
    def blocking(self):
        return (self.scene != "combat" or self.transition.active or self.pause.blocking
                or self.graphics_settings.opened)

    def enter(self):
        import pico2d.pico2d as pico
        from ferrial_drive.rendering.bicubic import renderer_name

        if renderer_name(pico) != "opengl":
            self.particle_system = None
        super().enter(load_actor_assets=False)

    def pointer(self, event, pico, paused):
        if event.type == pico.SDL_MOUSEMOTION:
            kind = "move"
            self.mouse = (event.x, event.y)
        elif event.type in (pico.SDL_MOUSEBUTTONDOWN, pico.SDL_MOUSEBUTTONUP):
            if event.button == pico.SDL_BUTTON_RIGHT:
                self.aiming = (event.type == pico.SDL_MOUSEBUTTONDOWN and not self.blocking and not paused
                               and self.state.hud.active_weapon_kind == "ranged")
                return None
            if event.button != pico.SDL_BUTTON_LEFT:
                return None
            kind = "down" if event.type == pico.SDL_MOUSEBUTTONDOWN else "up"
        else:
            return None
        if self.graphics_settings.opened:
            return self.graphics_settings.pointer(kind, event.x, event.y, self.config)
        if self.transition.active or self.pause.transitioning:
            return None
        scene = "pause" if paused else self.scene
        action = self.inputs.handle(kind, event.x, event.y, self.config.buttons.get(scene, ())).action
        if action == "toggle_start":
            self.perform(action)
            return "menu_changed"
        if action == "settings":
            self.inputs.reset()
            self.graphics_settings.open()
            return "settings_opened"
        return action

    def perform(self, action, *, damage_amount=None, carriers=None):
        if action == "reset":
            self.reset_training()
        elif action == "dash":
            self.dash_override = not self.state.dash_ready
            self.state = replace(self.state, dash_ready=self.dash_override)
        else:
            super().perform(action, damage_amount=damage_amount, carriers=carriers)

    def bind_world(self, camera, projection, controller, targets, mouse, *, player_bounds=None):
        self.bind_player(camera, projection, controller, mouse, player_bounds=player_bounds)
        for target in targets:
            self.bind_target(target, projection)

    @property
    def break_color(self):
        return self.config.data["v2"]["style"].get("break_color", BREAK_COLOR)

    def bind_break_status(self, read_ratio, broken_ids):
        self.read_break_ratio = read_ratio
        self.broken_ids = broken_ids

    def update_break_feedback(self, seconds):
        if self.read_break_ratio is None:
            return
        selected = self.selected_target_id
        targets = self.break_tracks.keys() | set(self.broken_ids)
        if selected is not None:
            targets.add(selected)
        style = self.config.data["v2"]["style"]
        visuals = []
        for target_id in sorted(targets):
            entry = self.enemies.get(target_id)
            if entry is None or entry["health"].current <= 0:
                self.break_tracks.pop(target_id, None)
                continue
            broken = target_id in self.broken_ids
            ratio = self.read_break_ratio(target_id) if broken or target_id == selected else 0.0
            track = self.break_tracks.get(target_id)
            if track is None:
                if ratio == 0:
                    continue
                track = self.break_tracks[target_id] = BreakFeedback()
            x, y = self.camera.world_to_screen(self.target_anchor(target_id))
            size = 52 * self.target_scale
            body = Rect(x - size / 2, y - size / 2, size, size)
            track.update(target_id, body, ratio, broken, seconds, style["lock_motion"])
            if ratio == 0 and track.animation.finished:
                del self.break_tracks[target_id]
                continue
            marker = track.marker.visuals[0] if track.marker is not None else None
            visuals.append(BreakVisual(target_id, body, track.animation.value, track.opacity,
                                       entry["health"].ratio, marker))
        self.break_visuals = tuple(visuals)

    def bind_player(self, camera, projection, controller, mouse, *, player_bounds=None):
        self.world_camera = self.camera = camera
        self.world_projection = projection
        self.player_position_m = controller.position_m
        self.player_world = projection.project(controller.position_m)
        self.player_world_bounds = player_bounds
        self.mouse = mouse

    def track_encounter_geometry(self, changed):
        """교전의 표적 좌표·멤버십 동기화가 끝난 뒤 위치 캐시의 유효성을 전달한다."""
        self._tracks_encounter_geometry = True
        if changed:
            self._visible_geometry = None

    def _target_read(self, target_id, names):
        """배열이 좌표를 가진 표적의 열 값. 마지막 좌표가 보관된 표적도 읽는다. 항목이 원본이면 None이다."""
        columns = self.target_columns
        return None if columns is None else columns.read(target_id, self.enemies[target_id], names)

    def target_position(self, target_id):
        found = self._target_read(target_id, ("x", "y"))
        return super().target_position(target_id) if found is None else tuple(found)

    def target_anchor(self, target_id):
        found = self._target_read(target_id, ("x", "anchor_y"))
        return super().target_anchor(target_id) if found is None else tuple(found)

    def target_bounds(self, target_id, default=None):
        found = self._target_read(target_id, ("left", "top", "width", "height"))
        return super().target_bounds(target_id, default) if found is None else tuple(found)

    def target_position_m(self, target_id):
        found = self._target_read(target_id, ("mx", "my"))
        return super().target_position_m(target_id) if found is None else tuple(found)

    def bind_target(self, target, projection):
        self._visible_geometry = None
        if self.target_columns is not None:
            self.target_columns.drop(target.target_id)
            self.target_columns.invalidate()
        position = (target.center.x, target.center.y)
        if target.target_id not in self.enemies:
            maximum = self.preset["enemies"][0]["health"]["maximum"]
            self.enemies[target.target_id] = {"name": f"훈련 표적 {target.target_id}",
                "position": position, "health": Health(maximum, maximum)}
        entry = self.enemies[target.target_id]
        entry["position"] = position
        radius = target.radius_pixels
        entry["world_bounds"] = (position[0] - radius, position[1] - radius, radius * 2, radius * 2)
        # 지면 위치가 없는 기존 공개 도형은 중심을 지면 위 좌표로 취급한다.
        entry["position_m"] = target.position_m if target.position_m is not None else projection.unproject(position)

    def bounds_intersect_view(self, bounds, camera_position=None):
        """표시 사각형과 화면의 교차. 피격 흔들림은 제외한다."""
        left, top, width, height = bounds
        cx, cy = self.camera.position if camera_position is None else camera_position
        half_width, half_height = self.camera.screen_center
        zoom = self.camera.zoom
        x, y = (left - cx) * zoom + half_width, (top - cy) * zoom + half_height
        return x < half_width * 2 and y < half_height * 2 and x + width * zoom > 0 and y + height * zoom > 0

    def player_intersects_view(self, camera_position=None):
        return self.bounds_intersect_view(self.player_world_bounds or (*self.player_world, 1, 1), camera_position)

    def visible_candidate_ids(self):
        return self._world_contacts(False)[0]

    def current_view_ids(self):
        """지금 카메라 화면에 본체가 걸친 활성 표적. 플레이어 중심 화면 조건은 적용하지 않는다."""
        columns = self._synced_target_columns()
        if columns is not None:
            cx, cy = self.camera.position
            return columns.visible_ids(cx, cy, cx, cy, *self.camera.screen_center, self.camera.zoom)
        return {key for key, entry in self.enemies.items()
                if self.target_is_active(entry) and self.bounds_intersect_view(self.target_bounds(key))}

    def retire_targets(self, keys):
        """사망 처리가 끝난 표적을 순회 대상에서 뺀다. 처치 연출의 ID 조회는 유지한다."""
        if keys and isinstance(self.enemies, TargetEntries):
            if self.target_columns is not None:
                self.target_columns.retire(keys)
                self.target_columns.invalidate()
            self.enemies.retire(keys)
            self._visible_geometry = None

    def target_activity_changed(self, target_id):
        if self.target_columns is not None:
            self.target_columns.set_active(target_id, self.target_is_active(self.enemies[target_id]))

    def _world_contacts(self, with_radar):
        cx, cy = self.camera.position
        px, py = self.player_world
        near_x, far_x = min(cx, px), max(cx, px)
        near_y, far_y = min(cy, py), max(cy, py)
        hw, hh = self.camera.screen_center
        width, height = hw * 2, hh * 2
        zoom = self.camera.zoom
        view = (cx, cy, px, py, hw, hh, zoom, id(self.enemies), len(self.enemies))
        radar_view = None
        if with_radar:
            limit = self.config.data["v2"]["targeting_sample"]["aim_range_pixels"]
            projection = getattr(self, "world_projection", None)
            if self.map_fit is not None and projection is not None:
                from ferrial_drive.level.minimap import contact_scale
                self.view.minimap_contact_scale = contact_scale(self.map_fit, projection, limit)
            ox, oy = self.camera.feedback_offset_pixels
            radar_view = limit, ox, oy
        columns = self.target_columns
        if columns is not None and columns.matches(self.enemies):
            visible = columns.visible_ids(near_x, near_y, far_x, far_y, hw, hh, zoom)
            contacts = columns.radar_contacts(px, py, cx, cy, hw, hh, zoom, *radar_view) if with_radar else ()
            return visible, contacts
        cached = self._visible_geometry
        if cached is not None and cached[0] == view and (not with_radar or cached[2] == radar_view):
            visible = {key for key in cached[1] if self.target_is_active(self.enemies[key])}
            contacts = ()
            if with_radar:
                contacts = tuple(contact for key, contact in cached[3] if self.target_is_active(self.enemies[key]))
            return visible, contacts
        track_geometry = self._tracks_encounter_geometry and with_radar
        geometric_ids, radar_geometry = [], []
        visible = set()
        contacts = []
        for target_id, entry in self.enemies.items():
            active = self.target_is_active(entry)
            if not active and not track_geometry:
                continue
            if with_radar:
                ex, ey = self.target_position(target_id)
                contact = RadarContact((ex - px) / limit, (py - ey) / limit,
                                       (ex - cx) * zoom + hw + ox, (ey - cy) * zoom + hh + oy)
                if active:
                    contacts.append(contact)
                if track_geometry:
                    radar_geometry.append((target_id, contact))
            x, y, w, h = self.target_bounds(target_id)
            # 각 변에서 두 화면 중 더 엄격한 조건을 원래 투영 연산 순서로 검사한다.
            if ((x - near_x) * zoom + hw < width and (y - near_y) * zoom + hh < height
                    and (x - far_x) * zoom + hw + w * zoom > 0
                    and (y - far_y) * zoom + hh + h * zoom > 0):
                if active:
                    visible.add(target_id)
                if track_geometry:
                    geometric_ids.append(target_id)
        if track_geometry:
            self._visible_geometry = view, geometric_ids, radar_view, radar_geometry
        return visible, tuple(contacts)

    def _screen_distances(self):
        half_width, half_height = self.camera.screen_center
        px, py = self.player_world
        zoom = self.camera.zoom
        position_of = self.target_position

        def distance_ratio(key):
            x, y = position_of(key)
            return hypot((x - px) * zoom / half_width, (y - py) * zoom / half_height)

        return distance_ratio

    def _synced_target_columns(self):
        columns = self.target_columns
        return columns if columns is not None and columns.matches(self.enemies) else None

    def nearest_visible_lookup(self):
        columns = self._synced_target_columns()
        return None if columns is None else columns.nearest

    def screen_distance_ratio(self, target_id):
        return self._screen_distances()(target_id)

    def set_manual_lock(self, target_id):
        """Q로 고정한 표적. None이면 자동 록온이다."""
        self.manual_lock_id = self.lock_motion.pinned_id = target_id

    def apply_target(self, target_id):
        # 사망·화면 이탈 등으로 선택이 바뀌면 고정도 함께 풀린다.
        if target_id != self.manual_lock_id:
            self.set_manual_lock(None)
        super().apply_target(target_id)

    def select_mouse_target(self):
        """Q 입력의 즉시 선택과 고정. 고정한 표적을 다시 고르면 자동 록온으로 돌아간다.

        후보가 없으면 기존 표적과 고정 상태를 유지한다.
        """
        self.update_world_view(0)
        if self.mouse is None or not self.targets_enabled or not self.player_intersects_view():
            return None
        # 직접 입력은 보이는 적 전부를 고른다. 플레이어 중심 화면 제한은 자동 획득에만 남긴다.
        candidates = self.current_view_ids() - self.visibility_released_ids
        if not candidates:
            return None
        mouse = self.camera.screen_to_world(self.mouse, include_feedback=False)
        target_id = min(candidates, key=lambda key: (hypot(*(a - b for a, b in zip(
            self.target_position(key), mouse))), key))
        self.auto_target.reset(target_id)
        self.apply_target(target_id)
        self.set_target_size(self.target_scale)
        self.distance_switch_active = False
        self.set_manual_lock(None if target_id == self.manual_lock_id else target_id)
        return target_id

    def distance_switch_preference(self, visible):
        """현재 표적·후보 집합·대기 시간만 고른다. 실제 선택은 공통 선택기가 수행한다."""
        selected = self.selected_target_id
        if selected is None or selected not in self.enemies or not self.target_is_active(self.enemies[selected]):
            self.distance_switch_active = False
            self.set_manual_lock(None)
            return None, visible, None
        if selected == self.manual_lock_id:
            return selected, visible, None
        settings = self.distance_switch
        if not settings["enabled"]:
            return None, visible, None
        distance_ratio = self._screen_distances()
        distance = distance_ratio(selected)
        if distance >= settings["far_ratio"]:
            self.distance_switch_active = True
        elif distance <= settings["near_ratio"]:
            self.distance_switch_active = False
        columns = self._synced_target_columns()
        if columns is not None:
            # _screen_distances와 같은 투영이다.
            projection = (*self.player_world, self.camera.zoom, *self.camera.screen_center)
        if self.distance_switch_active:
            threshold = distance * settings["closer_ratio"]
            if columns is not None:
                # 기준 이내 후보의 최솟값은 다른 후보 전체의 최솟값이 기준 이내일 때만 있다.
                best = columns.nearest([key for key in visible if key != selected], *projection)
                preferred = best[1] if best is not None and best[0] <= threshold else selected
            else:
                closer = ((ratio, key) for key in visible if key != selected
                            and (ratio := distance_ratio(key)) <= threshold)
                preferred = min(closer, default=(distance, selected))[1]
            return preferred, visible, settings["switch_delay_seconds"]
        # 가까운 표적을 고른 직후 커서가 먼 이전 표적을 다시 잡아 반복하지 않게 한다.
        if columns is not None:
            local = columns.ids_closer_than(visible, settings["far_ratio"], *projection)
        else:
            local = {key for key in visible if distance_ratio(key) < settings["far_ratio"]}
        return None, local, None

    def update_world_view(self, delta_seconds, *, update_markers=True):
        # 카메라는 훈련장에서 한 번만 갱신한다. HUD는 같은 투영을 읽는다.
        if self.world_camera is None:
            return
        visible, contacts = self._world_contacts(update_markers)
        if not self.player_intersects_view():
            if self.selected_target_id is not None:
                self.visibility_released_ids.add(self.selected_target_id)
            excluded = set(self.enemies)
        else:
            # 복귀 중인 록온 카메라와 기체 포즈 변화로 같은 먼 적이 반복 획득되지 않게 한다.
            # 해제 표적은 플레이어 중심 화면에서도 보일 때만 다시 허용한다.
            self.visibility_released_ids = {target_id for target_id in self.visibility_released_ids
                if target_id in self.enemies and not self.bounds_intersect_view(
                    self.target_bounds(target_id),
                    self.player_world)}
            excluded = self.visibility_released_ids
        visible.difference_update(excluded)
        preferred, visible, delay = self.distance_switch_preference(visible)
        super().update_world_view(delta_seconds, update_camera=False, active_visible_ids=visible,
                                  excluded_target_ids=excluded, preferred_id=preferred, switch_delay_seconds=delay,
                                  update_markers=update_markers, radar_contacts=contacts)

    def lock_body_rect(self, track, target_id):
        x, y = self.camera.world_to_screen(self.target_anchor(target_id))
        return Rect(x - track.body.width / 2, y - track.body.height / 2, track.body.width, track.body.height)

    def set_target_size(self, amount):
        self.target_scale = amount
        if self.selected_target_id is not None:
            x, y = self.camera.world_to_screen(self.target_anchor(self.selected_target_id))
            size = 52 * amount
            self.state = replace(self.state, target_body=Rect(x - size / 2, y - size / 2, size, size))
        elif self.state.target_body is not None:
            self.state = replace(self.state, target_body=None)

    def update(self, controller, delta_seconds, *, paused, interpolation, attack=None, energy_level=None, training_hits=0):
        self.pause.request(paused)
        if not self.blocking:
            speed = self.overdrive_controller.settings.animation_speed if self.state.overdrive else 1
            self.radar_motion.update(controller.presentation_state, delta_seconds * speed)
            self.map_facing = controller.facing
            self.state = replace(self.state, radar_scale=self.radar_motion.scale.value,
                                 radar_solid_ratio=self.radar_motion.solid_ratio.value,
                                 minimap_range=self.radar_motion.minimap_range.value)
        x, y = controller.position_m
        self.map_position = (self.map_fit.point((x, y)) if self.map_fit
                             else (x / controller.settings.map_size_m, y / controller.settings.map_size_m))
        if energy_level is not None and energy_level != self.state.energy_level:
            self.set_energy_charge(EnergyCharge(energy_level - 1))
        ready = controller.boost_remaining_seconds == 0 and not controller.boost_preparing
        self.state = replace(self.state, dash_ready=ready if self.dash_override is None else self.dash_override)
        if self.dialogue_motion.opened:
            names = {"idle": "대기", "run": "약출력 대시", "dash": "강출력 대시", "boost": "부스트"}
            name = "공격" if attack is not None else names[controller.presentation_state]
            self.state = replace(self.state, dialogue=DialogueInfo("이동·UI 훈련장", (
                "**WASD** 약출력 · **Shift** 강출력 · **Space** 부스트 · **좌클릭** 공격 · **Q** 고정",
                "**F1** 표적 피해 · **F2** 피격 · **F3/F4** 에너지 · **R** Overdrive · **F6** 강제 발동 · **F7** 크기 · **F8** 흡수",
                f"{name} · {controller.speed_mps:.1f}m/s · 명중 {training_hits} · **E/F** 무장/로드아웃 · **T/V/B** UI · **F5** 초기화"),
                dynamic_prefix_line=2))
        super().update(delta_seconds)
        if not self.blocking:
            self.update_break_feedback(delta_seconds)

    def draw(self, mouse, player_screen):
        self.mouse = mouse
        self.prepare_draw_panels()
        self.draw_layers(actors=False)

    def close(self):
        self.exit()
