"""테스트 전용 기준 구현. HUD 항목에 좌표를 기록하던 교전 표적 동기화를 그대로 보존한다.

런타임에서 import하지 않는다. 적 수와 무관하게 Python 반복으로 표적을 갱신하고 `hud.enemies` 항목의
`position`·`position_m`·`world_bounds`·`body_position`에 좌표를 쓴다. 표적 배열을 쓰는 현행 경로의
HUD 좌표 접근·시야·레이더 결과를 대조하는 기준이다. HUD는 표적 배열이 없는 상태여야 한다.
"""

from ferrial_drive.combat.encounter_application import ENEMY_BODY_EXTENTS, EncounterApplication, EncounterTarget
from ferrial_drive.ui.state import Health


class LegacyTargetApplication(EncounterApplication):
    """HUD 항목이 좌표의 원본인 교전 응용."""

    def bind_hud_world(self):
        hud = self.hud
        if hud:
            self.bind_hud_player()
            hud.target_columns = None
        sprites = self.encounter_view.sprites if self.encounter_view else {}
        pixels_per_meter, y_scale = self.projection.pixels_per_meter, self.projection.y_scale
        sprite_bounds = self.enemy_sprite_bounds
        geometry_context = (pixels_per_meter, y_scale, tuple(sprite_bounds.items()),
                            tuple(sprites), self.enemy_sprite_scale)
        same_geometry = geometry_context == self.target_geometry_context
        self.target_geometry_context = geometry_context
        targets = self.targets_by_id
        hud_enemies = hud.enemies if hud else None
        membership_changed = profiles_changed = False
        geometry_changed = not same_geometry
        live_count = 0
        enemies = self.encounter.enemies
        membership = enemies.storage.revision, id(self.target_hits)
        if self.target_hit_membership != membership:
            for enemy_id in enemies:
                self.target_hits.setdefault(enemy_id, 0)
            self.target_hit_membership = membership
        for enemy in enemies.values():
            if not enemy.alive:
                continue
            position = enemy.position_xy
            live_count += 1
            enemy_id = enemy._key
            profile = enemy.profile
            target = targets.get(enemy_id)
            if target is None or target.eid != enemy.eid:
                target = targets[enemy_id] = EncounterTarget(enemy_id, enemy.eid)
                membership_changed = True
            profile_changed = target.profile is not profile
            profiles_changed |= profile_changed
            if profile_changed or not same_geometry:
                bounds = sprite_bounds.get(profile.kind)
                if bounds is not None:
                    left, top, width, height = bounds
                    body_offset = top + height / 2
                else:
                    half_width, head = ENEMY_BODY_EXTENTS[profile.kind]
                    scale = self.enemy_sprite_scale if profile.kind in sprites else 1
                    body_height = profile.height_pixels + head
                    left, top = -half_width * scale, -body_height * scale
                    width, height = half_width * 2 * scale, (body_height + 8) * scale
                    body_offset = None
                target.geometry = (profile.hit_radius_pixels, profile.height_pixels,
                                   left, top, width, height, body_offset)
                target.profile = profile
            radius, height_pixels, left, top, width, height, body_offset = target.geometry
            entry = hud_enemies.get(enemy_id) if hud_enemies is not None else None
            same_target = target.position_m == position and target.radius_pixels == radius
            if (same_geometry and not profile_changed and same_target
                    and (hud_enemies is None or (entry is not None and entry.get("position_m") == position))):
                continue
            geometry_changed = True
            x, foot = position[0] * pixels_per_meter, position[1] * pixels_per_meter * y_scale
            center = x, foot - height_pixels
            if not same_target or target.center_xy != center:
                target.place(position, center, radius)
            if hud_enemies is not None:
                if entry is None:
                    name = f"{profile.name} {enemy_id}" if self.debug_controls else profile.name
                    entry = hud_enemies[enemy_id] = {"name": name, "health": Health(enemy.health, profile.health)}
                entry["position"], entry["position_m"] = target.center_xy, target.position_m
                entry["world_bounds"] = (x + left, foot + top, width, height)
                if body_offset is not None:
                    entry["body_position"] = x, foot + body_offset
                elif "body_position" in entry:
                    del entry["body_position"]
        if hud:
            hud.track_encounter_geometry(geometry_changed or membership_changed or live_count != len(targets))
        if membership_changed or live_count != len(targets):
            self.targets_by_id = {key: targets[key] for key, enemy in enemies.items() if enemy.alive}
            self.sword_targets = list(self.targets_by_id.values())
