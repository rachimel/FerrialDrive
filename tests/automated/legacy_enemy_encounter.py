"""테스트 전용 기준 구현. 군집 배치 이동 도입 전의 Python 적 갱신 경로를 그대로 보존한다.

런타임에서 import하지 않는다. 적 수와 무관하게 `movement_batch`가 없는 교전으로 동작하며,
배치 경로의 위치·속도·이동거리·phase·명중을 매 틱 대조하는 기준이다.
"""

from math import ceil, hypot, inf, isfinite

from ferrial_drive.combat.enemy_encounter import EnemyEncounter, EnemyHit
from ferrial_drive.combat.enemy_steering import MELEE_ATTACK, lunge_step, pursuit, ranged_recovery
from ferrial_drive.combat.geometry import Vec2, _segment_circle_fraction, moving_circle_touches_polygon

from tests.automated.legacy_enemy_spacing import EnemySpacing


class LegacyEnemyEncounter(EnemyEncounter):
    """적 갱신 전체를 Python으로 계산하는 기준 교전."""

    def reset(self):
        spawns, waves, taken = {}, {}, set()
        for row in self.settings["spawns"]:
            enemy = self._spawn_enemy(row, taken)
            taken.add(row["id"])
            if row.get("wave"):
                waves.setdefault(row["wave"], []).append(row)
            else:
                spawns[row["id"]] = enemy
        if not spawns and not waves and self.clear_wins:
            raise ValueError("교전에는 적이 한 기 이상 필요하다.")
        self.waves = waves
        self.enemies.clear()
        self.enemies.update(spawns)
        self.movement_batch = None
        self._spacing = None
        self._sync_spacing()
        self.changed_health_ids = set()
        self.break_gauges = {}
        self.broken_ids.clear()
        self.break_immune_until = {}
        self.projectiles.clear()
        self.hit_events = []
        self.counter_events = []
        self.defeat_events = []
        self._burst_left = {}
        self._pending_throws = []
        self._held_breaks = {}
        self.elapsed_seconds = 0
        self.reaction_elapsed_seconds = 0.
        self.result = "running"
        self.shots_fired = 0

    def _sync_spacing(self):
        enemies = self.enemies.values()
        if self._spacing is None:
            self._spacing = EnemySpacing(enemies, 2 * max((enemy.profile.radius_m for enemy in enemies), default=.5))
        else:
            self._spacing = self._spacing.sync(enemies)
        return self._spacing

    @property
    def spacing(self):
        return self._sync_spacing()

    def retire_defeated(self, can_retire=None):
        finished = [enemy for enemy in self.enemies.values() if not enemy.alive
                    and enemy.death_remaining_seconds <= 0 and enemy.knockback_remaining_seconds <= 0]
        keys = [enemy._key for enemy in finished if enemy.enemy_id not in self.changed_health_ids
                and (can_retire is None or can_retire(enemy._key))]
        self.enemies.retire(keys)
        return keys

    def spawn_wave(self, name):
        rows = self.waves.pop(name)
        spawns = {row["id"]: self._spawn_enemy(row, set(self.enemies)) for row in rows}
        self.enemies.update(spawns)
        self._sync_spacing()
        return list(spawns)

    def carry(self, enemy_id, position_m):
        enemy = self.enemies[enemy_id]
        radius = enemy.profile.radius_m
        low_x, low_y, high_x, high_y = self.bounds_m
        candidate = Vec2(max(low_x + radius, min(high_x - radius, position_m.x)),
                         max(low_y + radius, min(high_y - radius, position_m.y)))
        enemy.position_m = candidate
        if self._spacing is not None and enemy.alive:
            self._spacing.moved(enemy, candidate)

    def advance_limit_m(self, origin_m, direction, *, lane_margin_m, stop_gap_m):
        limit = inf
        for enemy in self.enemies.values():
            if not enemy.alive:
                continue
            offset = enemy.position_m - origin_m
            along = offset.x * direction.x + offset.y * direction.y
            across = abs(offset.x * direction.y - offset.y * direction.x)
            if along > 0 and across <= enemy.profile.radius_m + lane_margin_m:
                limit = min(limit, max(0, along - enemy.profile.radius_m - self.player_radius_m - stop_gap_m))
        return limit

    def melee_cues(self):
        candidates = (enemy for enemy in self.enemies.values()
                      if enemy.phase == "windup" and enemy.attack_kind == "melee" and enemy.health > 0)
        return [enemy for enemy in candidates
                if 0 < enemy.remaining_seconds <= enemy.profile.cue_lead_seconds]

    def _take_reaction_movement(self, enemy, seconds):
        remaining = enemy.knockback_remaining_seconds
        elapsed = min(seconds, remaining)
        movement = None
        if elapsed > 0:
            amount = (remaining * elapsed - elapsed * elapsed / 2) / enemy.knockback_duration_seconds
            movement = enemy.knockback_velocity_mps * amount
            enemy.knockback_remaining_seconds = max(0, remaining - elapsed)
            if enemy.knockback_remaining_seconds < 1e-9:
                enemy.knockback_remaining_seconds = 0
                if enemy.alive and enemy.knockback_interrupts and enemy.phase != "break":
                    enemy.phase = "move"
        if not enemy.alive:
            enemy.death_remaining_seconds = max(0, enemy.death_remaining_seconds - seconds)
        return movement

    def _advance_reaction(self, enemy, seconds):
        movement = self._take_reaction_movement(enemy, seconds)
        if movement is not None:
            self._move(enemy, movement)

    def advance_reactions(self, seconds):
        if not isfinite(seconds) or seconds < 0:
            raise ValueError("피격 표현 갱신은 0 이상의 유한한 초다.")
        self.reaction_elapsed_seconds += seconds
        self._sync_spacing()
        for enemy in self.enemies.values():
            self._advance_reaction(enemy, seconds)

    def _move(self, enemy, movement, *, locomotion=False):
        body = enemy._record
        radius = body.radius
        low_x, low_y, high_x, high_y = self.bounds_m
        low_x, low_y, high_x, high_y = low_x + radius, low_y + radius, high_x - radius, high_y - radius
        candidate = Vec2(max(low_x, min(high_x, body.x + movement.x)),
                         max(low_y, min(high_y, body.y + movement.y)))
        if enemy.alive:
            resolved = self._spacing.separate(enemy, candidate)
            if resolved is not candidate:
                candidate = Vec2(max(low_x, min(high_x, resolved.x)), max(low_y, min(high_y, resolved.y)))
            self._spacing.moved(enemy, candidate)
        dx, dy = candidate.x - body.x, candidate.y - body.y
        distance = hypot(dx, dy)
        body.travel += distance
        if locomotion and movement.length > 1e-9:
            body.walk += distance
            body.walk_x += dx
            body.walk_y += dy
        body.x, body.y = candidate.x, candidate.y

    def _think(self, enemy, seconds, player):
        body = enemy._record
        dx, dy = player.x - body.x, player.y - body.y
        reach = body.melee_reach + self.player_radius_m if body.melee_reach >= 0 else -1.
        fx, fy, mx, my, attack = pursuit(dx, dy, body.fx, body.fy, body.speed * seconds,
                                         body.radius, self.player_radius_m, reach, body.fire_distance)
        body.fx, body.fy = fx, fy
        if attack:
            self._begin_attack(enemy, "melee" if attack == MELEE_ATTACK else "ranged")
        else:
            self._move(enemy, Vec2(mx, my), locomotion=True)

    def _advance_enemy(self, enemy, seconds, start, end):
        if enemy.defeat_deferred:
            return
        interrupts = enemy.knockback_interrupts and enemy.knockback_remaining_seconds > 0
        if enemy.knockback_remaining_seconds > 0 or not enemy.alive:
            self._advance_reaction(enemy, seconds)
            if (interrupts and enemy.phase != "break") or not enemy.alive:
                return
        if enemy.phase == "break":
            enemy.remaining_seconds = max(0, enemy.remaining_seconds - seconds)
            if enemy.remaining_seconds <= 1e-9:
                enemy.phase = "move"
            return
        profile = enemy.profile
        body = enemy._record
        if (body.lunge_speed > 0 and enemy.phase == "active" and enemy.attack_kind == "melee"
                and not enemy.hit_player):
            fx, fy, mx, my = lunge_step(end.x - body.x, end.y - body.y, body.lunge_speed * seconds,
                                        body.radius, self.player_radius_m)
            if fx != 0. or fy != 0.:
                body.fx, body.fy = fx, fy
            if mx != 0. or my != 0.:
                self._move(enemy, Vec2(mx, my))
        if enemy.phase == "move":
            self._think(enemy, seconds, end)
        elif enemy.phase == "recovery":
            if enemy.attack_kind == "ranged":
                delta = end - enemy.position_m
                movement = ranged_recovery(delta.x, delta.y, profile.speed_mps * seconds, profile.preferred_range_m)
                self._move(enemy, Vec2(*movement), locomotion=True)
        self._advance_attack(enemy, seconds, start, end)

    def _advance_enemies(self, step, start, end, cell_size):
        for enemy in self.enemies.values():
            self._advance_enemy(enemy, step, start, end)

    def advance(self, seconds, previous_player_m, player_m):
        if not isfinite(seconds) or seconds < 0:
            raise ValueError("교전 갱신 시간은 0 이상의 유한한 초다.")
        self.hit_events = []
        stationary = Vec2()
        for enemy in self.enemies.values():
            enemy.locomotion_step_m = stationary
        if self.result != "running" or seconds == 0:
            return ()
        start, end = Vec2(*previous_player_m), Vec2(*player_m)
        if not all(isfinite(v) for v in (start.x, start.y, end.x, end.y)):
            raise ValueError("플레이어 위치는 유한한 미터 좌표다.")
        if (not self.projectiles and not self.broken_ids
                and not any(enemy.alive or enemy.death_remaining_seconds > 0
                            or enemy.knockback_remaining_seconds > 0 for enemy in self.enemies.values())):
            self.elapsed_seconds += seconds
            return ()
        count = max(1, ceil(seconds * 120))
        step = seconds / count
        self._sync_spacing()
        displacement = end - start
        first = start
        for index in range(count):
            last = start + displacement * ((index + 1) / count)
            self._advance_projectiles(step, first, last)
            self._advance_enemies(step, first, last, None)
            first = last
            self.elapsed_seconds += step
            if self._held_breaks:
                self._restore_held_breaks()
            if self._pending_throws:
                self._apply_pending_throws()
        if self.broken_ids:
            self.broken_ids.difference_update(enemy_id for enemy_id in tuple(self.broken_ids)
                if (enemy := self.enemies.get(enemy_id)) is None or not enemy.alive or enemy.phase != "break")
        return tuple(self.hits)

    def _advance_projectiles(self, seconds, start, end):
        if not self.projectiles:
            return
        expired = []
        move_x, move_y = end.x - start.x, end.y - start.y
        radius = self.player_radius_m + .35
        for bullet in self.projectiles:
            row = bullet._record
            step = row.speed * seconds
            distance = min(row.remaining, step)
            x, y = row.x, row.y
            dx, dy = x + row.dx * distance, y + row.dy * distance
            fraction = distance / step
            from_x, from_y = x - start.x, y - start.y
            ray_x = dx - (start.x + move_x * fraction) - from_x
            ray_y = dy - (start.y + move_y * fraction) - from_y
            if _segment_circle_fraction(ray_x, ray_y, ray_x * ray_x + ray_y * ray_y, from_x, from_y, radius) >= 0:
                self.hit_events.append(EnemyHit(bullet.owner, "ranged", bullet.damage, bullet.direction,
                                                Vec2(x, y) - bullet.direction * 8, Vec2(dx, dy)))
                expired.append(bullet)
                continue
            row.previous_x, row.previous_y, row.x, row.y = x, y, dx, dy
            row.remaining -= distance
            low_x, low_y, high_x, high_y = self.bounds_m
            if row.remaining <= 1e-9 or not (low_x <= dx <= high_x and low_y <= dy <= high_y):
                expired.append(bullet)
        for bullet in expired:
            self.projectiles.discard(bullet)
