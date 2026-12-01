"""소형 근접·중형 사격·인간형 복합 교전. 거리 m·시간 초이며 창을 소유하지 않는다."""

from dataclasses import dataclass, field, replace
from math import ceil, hypot, inf, isfinite, isqrt

from .geometry import Vec2, _segment_circle_fraction, moving_circle_touches_polygon, segment_circle
from .enemy_spacing import EnemySpacing
from .enemy_storage import EncounterEnemy, EnemyActors
from .entity_storage import EntityRegistry
from .attack_telegraph import phase_duration_seconds
from .projectile_storage import EnemyProjectile, EnemyProjectileView, ProjectileGroup, projectile_storage
from .enemy_steering import MELEE_ATTACK, pursuit, ranged_recovery
from .numeric_runtime import configure_combat_blas


ENEMY_KINDS = ("small", "medium", "humanoid", "drone")
MIN_BATCH_ENEMIES = 8
# 제압 타이머를 멈출 때 보장하는 남은 시간. 갱신 한 번에 풀리지 않을 만큼 크다.
MIN_HELD_BREAK_SECONDS = .5


def _movement_batch(count):
    if count < MIN_BATCH_ENEMIES:
        return None
    configure_combat_blas()
    try:
        from numba import config
    except ModuleNotFoundError as error:
        if error.name not in {"numba", "numpy"}:
            raise
        return None
    if config.DISABLE_JIT:
        return None
    from .enemy_movement_batch import EnemyMovementBatch
    return EnemyMovementBatch(count)


def crowd_spawns(source, count, spacing_m, center_m, map_size_m):
    """기존 출현 순서의 기종을 반복해 플레이어 중심의 시험 대형을 만든다."""
    if type(count) is not int or count < 1 or not source:
        raise ValueError("대형에는 양수 적 수와 기존 출현 기종이 필요하다.")
    if not isfinite(spacing_m) or spacing_m <= 0:
        raise ValueError("적 간격은 양수 유한 거리여야 한다.")
    columns = isqrt(count - 1) + 1
    rows = (count + columns - 1) // columns
    px, py = center_m
    half_width = (columns - 1) * spacing_m / 2
    half_height = (rows - 1) * spacing_m / 2
    if half_width > min(px, map_size_m - px) or half_height > min(py, map_size_m - py):
        raise ValueError("적 대형이 전장 범위를 벗어난다.")
    return [{"id": f"crowd{i:04}", "profile": source[i % len(source)]["profile"],
             "position_m": [px - half_width + (i % columns) * spacing_m,
                            py - half_height + (i // columns) * spacing_m]} for i in range(count)]


@dataclass(frozen=True)
class EnemyProfile:
    name: str
    kind: str
    health: int
    radius_m: float
    height_pixels: float
    hit_radius_pixels: float
    speed_mps: float
    melee_reach_m: float
    melee_damage: int
    preferred_range_m: float
    fire_range_m: float
    shot_damage: int
    projectile_speed_mps: float
    projectile_range_m: float
    windup_seconds: float
    active_seconds: float
    recovery_seconds: float
    color: str
    # 근접 예고. 0이면 원거리와 같은 준비 시간을 쓰고 신호를 내지 않는다.
    melee_windup_seconds: float = 0
    cue_lead_seconds: float = 0
    strike_seconds: float = 0
    windup_hold_fraction: float = 0
    # Break 상태에서 피니셔를 맞은 결과. 처치(kill) 또는 빈사(cripple)
    finisher_result: str = "kill"
    # 참이면 움직이거나 공격하지 않는다(훈련 표적, 깨우기 전의 훈련 드론). 피해·Break는 받는다.
    passive: bool = False

    def __post_init__(self):
        if self.kind not in ENEMY_KINDS:
            raise ValueError("적 유형은 small/medium/humanoid/drone이다.")
        for name in ("health", "melee_damage", "shot_damage"):
            if type(getattr(self, name)) is not int or getattr(self, name) <= 0:
                raise ValueError("적 HP·피해량은 양수 정수다.")
        for name in ("radius_m", "height_pixels", "hit_radius_pixels", "speed_mps", "melee_reach_m",
                     "preferred_range_m", "fire_range_m", "projectile_speed_mps", "projectile_range_m",
                     "windup_seconds", "active_seconds", "recovery_seconds"):
            if not isfinite(getattr(self, name)) or getattr(self, name) <= 0:
                raise ValueError(f"적 설정 {name}은 양수 유한값이다.")
        if self.fire_range_m < self.preferred_range_m:
            raise ValueError("사격 개시 거리는 유지 거리 이상이어야 한다.")
        if type(self.passive) is not bool:
            raise ValueError("passive는 참·거짓이다.")
        if self.finisher_result not in ("kill", "cripple"):
            raise ValueError("피니셔 결과는 kill 또는 cripple이다.")
        if not isfinite(self.melee_windup_seconds) or self.melee_windup_seconds < 0:
            raise ValueError("근접 준비 시간은 0 이상의 유한값이다.")
        if self.cue_lead_seconds != 0 and not (
                0 < self.strike_seconds < self.cue_lead_seconds
                < (self.melee_windup_seconds or self.windup_seconds)
                and 0 < self.windup_hold_fraction < 1):
            raise ValueError("근접 신호는 0 < 타격 전진 < 신호 < 근접 준비 시간이고 정지 자세는 0~1 사이다.")


@dataclass(frozen=True, slots=True)
class EnemyHit:
    attacker_id: str
    attack_kind: str
    damage: int
    direction: Vec2
    attack_start: Vec2 | None = field(default=None, compare=False)
    attack_end: Vec2 | None = field(default=None, compare=False)


@dataclass(frozen=True, slots=True)
class BreakSettings:
    capacity: float = 100
    duration_seconds: float = 3
    recovery_immunity_seconds: float = 1
    pdw_impact: float = 8
    shotgun_pellet_impact: float = 3
    missile_impact: float = 18

    def __post_init__(self):
        for name in self.__dataclass_fields__:
            value = getattr(self, name)
            if not isfinite(value) or value < 0 or (value == 0 and name in ("capacity", "duration_seconds")):
                raise ValueError(f"Break 설정 {name}의 값이 범위를 벗어났다.")


class EnemyEncounter:
    def __init__(self, settings, *, map_size_m, player_radius_m, registry=None, projectiles=None,
                 break_settings=None, bounds_m=None):
        self.settings = settings
        self.map_size_m, self.player_radius_m = map_size_m, player_radius_m
        if not all(isfinite(v) and v > 0 for v in (map_size_m, player_radius_m)):
            raise ValueError("훈련장 크기·플레이어 반경은 양수다.")
        # 적 몸체와 적 탄환이 머무는 (최소 x, 최소 y, 최대 x, 최대 y) 미터 직사각형. 없으면 훈련장 전체다.
        self.bounds_m = (0.0, 0.0, map_size_m, map_size_m) if bounds_m is None else tuple(bounds_m)
        bounds = self.bounds_m
        if not (len(bounds) == 4 and all(isfinite(v) for v in bounds)
                and bounds[0] < bounds[2] and bounds[1] < bounds[3]):
            raise ValueError("적 이동 경계는 최소가 최대보다 작은 유한한 직사각형이다.")
        # 끄면 적이 모두 쓰러져도(또는 처음부터 없어도) 승리로 끝내지 않는다. 맵 훈련에서 쓴다.
        self.clear_wins = True
        self.profiles = {key: EnemyProfile(**value) for key, value in settings["profiles"].items()}
        reaction = settings.get("knockback", {})
        self.knockback_seconds = reaction.get("duration_seconds", .12)
        self.death_seconds = reaction.get("death_seconds", .22)
        self.sprite_death_seconds = {}
        self.knockback_distances = {"small": 3, "medium": 1.4, "humanoid": .7, "drone": .7,
                                   **reaction.get("distance_m_by_kind", {})}
        gun = settings.get("gun_knockback", {})
        self.gun_knockback_seconds = gun.get("duration_seconds", .06)
        self.gun_knockback_distances = {"small": .3, "medium": .14, "humanoid": .07, "drone": .07,
                                       **gun.get("distance_m_by_kind", {})}
        if not all(isfinite(value) and value > 0 for value in
                   (self.knockback_seconds, self.death_seconds, *self.knockback_distances.values(),
                    self.gun_knockback_seconds, *self.gun_knockback_distances.values())):
            raise ValueError("넉백 거리·시간과 사망 표시 시간은 양수 유한값이다.")
        self.registry = registry if registry is not None else EntityRegistry()
        self.break_settings = break_settings if break_settings is not None else BreakSettings()
        self.broken_ids = set()
        self.enemies = EnemyActors(self.registry, len(settings["spawns"]))
        self.pursuit_flow = None
        storage = projectile_storage(self.registry) if projectiles is None else projectiles
        self._projectiles = ProjectileGroup(storage, EnemyProjectileView)
        self.reset()

    @property
    def projectiles(self):
        return self._projectiles

    @projectiles.setter
    def projectiles(self, bullets):
        bullets = list(bullets)
        self._projectiles.clear()
        for bullet in bullets:
            owner = self.enemies.get(bullet.owner)
            self._projectiles.append(bullet, owner_eid=owner.eid if owner is not None else None)

    def enable_pursuit_flow(self):
        if self.movement_batch is None:
            raise ValueError("방향장 비교에는 군집 이동 경로가 필요하다.")
        from .enemy_movement_batch import open_ground_flow
        flow = open_ground_flow(self.map_size_m)
        if not len(flow):
            raise ValueError("방향장 비교 격자 크기 초과")
        self.pursuit_flow = self.movement_batch.flow = flow

    def _spawn_enemy(self, row, taken):
        profile = self.profiles[row["profile"]]
        position = Vec2(*row["position_m"])
        radius = profile.radius_m
        low_x, low_y, high_x, high_y = self.bounds_m
        if (row["id"] in taken or not row["id"]
                or not (isfinite(position.x) and low_x + radius <= position.x <= high_x - radius)
                or not (isfinite(position.y) and low_y + radius <= position.y <= high_y - radius)):
            raise ValueError("적 ID 중복 또는 출현 위치 범위 오류")
        return EncounterEnemy(row["id"], profile, position, profile.health)

    def reset(self):
        """`wave`가 없는 출현만 바로 만든다. `wave`가 있는 출현은 spawn_wave()가 부를 때 만든다."""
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
        # 아직 투입하지 않은 웨이브 이름 → 출현 행. 남아 있으면 적을 모두 쓰러뜨려도 승리가 아니다.
        self.waves = waves
        self.enemies.clear()
        self.enemies.update(spawns)
        self.movement_batch = _movement_batch(len(spawns))
        if self.pursuit_flow is not None and self.movement_batch is not None:
            self.movement_batch.flow = self.pursuit_flow
        self._spacing = None
        if self.movement_batch is None:
            self._sync_spacing()
        self.changed_health_ids = set()
        self.break_gauges = {}
        self.broken_ids.clear()
        self.break_immune_until = {}
        self.projectiles.clear()
        self.hit_events = []
        self.counter_events = []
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

    @property
    def hits(self):
        return [(hit.attacker_id, hit.damage) for hit in self.hit_events]

    @property
    def hit_directions(self):
        return [hit.direction for hit in self.hit_events]

    def _set_enemy_health(self, enemy, health):
        before = enemy.health
        enemy.health = max(0, min(enemy.profile.health, health))
        if enemy.health != before:
            self.changed_health_ids.add(enemy.enemy_id)
            if not enemy.alive:
                self._begin_death(enemy)
        return before, enemy.health

    def _begin_death(self, enemy):
        self.break_gauges.pop(enemy.enemy_id, None)
        self.broken_ids.discard(enemy.enemy_id)
        self.break_immune_until.pop(enemy.enemy_id, None)
        duration = self.sprite_death_seconds.get(enemy.profile.kind)
        if duration is not None or enemy.knockback_remaining_seconds > 0:
            enemy.death_remaining_seconds = self.death_seconds if duration is None else duration

    def retire_defeated(self, can_retire=None):
        """사망 처리가 끝난 적을 활성 저장소에서 퇴장시키고 ID 목록을 반환한다."""
        if self.movement_batch is not None:
            views = self.enemies.storage.views
            finished = [views[row] for row in self.movement_batch.finished_rows(self.enemies.storage).tolist()]
        else:
            finished = [enemy for enemy in self.enemies.values() if not enemy.alive
                        and enemy.death_remaining_seconds <= 0 and enemy.knockback_remaining_seconds <= 0]
        # 체력 변경을 아직 화면에 전달하지 않은 적은 다음 프레임까지 남긴다.
        keys = [enemy._key for enemy in finished if enemy.enemy_id not in self.changed_health_ids
                and (can_retire is None or can_retire(enemy._key))]
        self.enemies.retire(keys)
        return keys

    def damage_enemy(self, enemy_id, amount, *, defer_defeat=False):
        """교전에서 피해를 확정하고 피격 직전·직후 HP를 반환한다."""
        if type(amount) is not int or amount < 0:
            raise ValueError("피해량은 0 이상의 정수여야 한다.")
        enemy = self.enemies[enemy_id]
        if defer_defeat and 0 < enemy.health <= amount:
            enemy.defeat_deferred = True
        before, after = self._set_enemy_health(enemy, enemy.health - amount)
        if before > 0 and not enemy.alive:
            self.update_result()
        return before, after

    def resolve_deferred_defeats(self, target_ids):
        for enemy_id in target_ids:
            enemy = self.enemies.get(enemy_id)
            if enemy is not None and enemy.defeat_deferred:
                enemy.defeat_deferred = False
                if not enemy.alive:
                    self._begin_death(enemy)
        self.update_result()

    def sync_health(self, health_by_id, player_health):
        for enemy_id, health in health_by_id.items():
            self._set_enemy_health(self.enemies[enemy_id], health)
        self.update_result(player_health)

    def update_result(self, player_health=None):
        if player_health is not None and player_health <= 0:
            self.result = "defeat"
        elif (self.result == "running" and self.clear_wins and not self.waves
              and not any(enemy.alive for enemy in self.enemies.values())):
            self.result = "victory"
        if self.result != "running":
            self.projectiles.clear()
            self._pending_throws = []

    def spawn_wave(self, name):
        """남은 웨이브의 적을 지금 만든다. 만든 적 ID를 출현 순서대로 반환한다."""
        rows = self.waves.pop(name)
        spawns = {row["id"]: self._spawn_enemy(row, set(self.enemies)) for row in rows}
        self.enemies.update(spawns)
        if self.movement_batch is None:
            self._sync_spacing()
        return list(spawns)

    def set_passive(self, enemy_id, passive):
        """적을 멈춰 두거나 다시 움직이게 한다. 이동 속도·공격 거리를 기록에 다시 쓴다."""
        enemy = self.enemies[enemy_id]
        if enemy.profile.passive != passive:
            enemy.profile = replace(enemy.profile, passive=passive)

    def carry(self, enemy_id, position_m):
        """연출이 적을 정해진 위치로 옮긴다. 교전 구역 안으로 제한하고 간격 격자를 함께 갱신한다."""
        enemy = self.enemies[enemy_id]
        radius = enemy.profile.radius_m
        low_x, low_y, high_x, high_y = self.bounds_m
        candidate = Vec2(max(low_x + radius, min(high_x - radius, position_m.x)),
                         max(low_y + radius, min(high_y - radius, position_m.y)))
        enemy.position_m = candidate
        if self._spacing is not None and enemy.alive:
            self._spacing.moved(enemy, candidate)

    def advance_limit_m(self, origin_m, direction, *, lane_margin_m, stop_gap_m):
        """단위 방향으로 전진할 때 진행선 위의 첫 적 앞에서 멈추기까지 남은 거리. 없으면 inf.

        진행선은 적 반경에 좌우 여유를 더한 폭이다. 중심이 옆이나 뒤로 넘어간 적은 보지 않는다.
        """
        if self.movement_batch is not None:
            return self.movement_batch.advance_limit_m(
                self.enemies.storage, origin_m, direction, lane_margin_m=lane_margin_m,
                stop_distance_m=self.player_radius_m + stop_gap_m)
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

    def knock_back(self, enemy_id, direction, *, source="sword", throw=None):
        """명중 한 번의 감속 이동. 총탄은 행동을 끊지 않으며 강한 검 넉백을 덮지 않는다."""
        if source not in ("sword", "gun"):
            raise ValueError("넉백 발생원은 sword 또는 gun이다.")
        enemy = self.enemies[enemy_id]
        if not all(isfinite(value) for value in (direction.x, direction.y)):
            raise ValueError("넉백 방향은 유한한 벡터다.")
        if not enemy.alive or direction.length < 1e-9:
            return
        if source == "gun" and enemy.knockback_interrupts and enemy.knockback_remaining_seconds > 0:
            return
        interrupts = source == "sword"
        duration = self.knockback_seconds if interrupts else self.gun_knockback_seconds
        distances = self.knockback_distances if interrupts else self.gun_knockback_distances
        distance = distances[enemy.profile.kind]
        if throw is not None:
            distance, duration = throw
        enemy.knockback_velocity_mps = direction.normalized() * (2 * distance / duration)
        enemy.knockback_remaining_seconds = enemy.knockback_duration_seconds = duration
        enemy.knockback_interrupts = interrupts
        if interrupts and enemy.phase != "break":
            enemy.phase, enemy.remaining_seconds = "stagger", 0

    def break_ratio(self, enemy_id):
        if enemy_id in self.broken_ids:
            enemy = self.enemies[enemy_id]
            return enemy.remaining_seconds / enemy.break_duration_seconds
        return self.break_gauges.get(enemy_id, 0) / self.break_settings.capacity

    def _can_break(self, enemy):
        return (enemy is not None and enemy.health > 0 and enemy.phase != "break"
                and self.elapsed_seconds + 1e-9 >= self.break_immune_until.get(enemy.enemy_id, 0))

    def _start_break(self, enemy, duration_seconds):
        enemy_id = enemy.enemy_id
        self.break_gauges.pop(enemy_id, None)
        self.broken_ids.add(enemy_id)
        self.break_immune_until[enemy_id] = (
            self.elapsed_seconds + duration_seconds + self.break_settings.recovery_immunity_seconds)
        enemy.phase = "break"
        enemy.remaining_seconds = enemy.break_duration_seconds = duration_seconds

    def add_break_impact(self, enemy_id, amount):
        """실제 명중한 적의 제압치를 더하고 새로 제압됐는지 반환한다."""
        enemy = self.enemies.get(enemy_id)
        if amount <= 0 or not self._can_break(enemy):
            return False
        points = self.break_gauges.get(enemy_id, 0) + amount
        if points < self.break_settings.capacity:
            self.break_gauges[enemy_id] = points
            return False
        self._start_break(enemy, self.break_settings.duration_seconds)
        return True

    def release_break(self, enemy_id):
        enemy = self.enemies[enemy_id]
        if enemy.phase == "break" and enemy.alive:
            enemy.phase, enemy.remaining_seconds = "move", 0
            self.broken_ids.discard(enemy_id)
            self.break_immune_until[enemy_id] = self.elapsed_seconds + self.break_settings.recovery_immunity_seconds

    def counter_break(self, enemy_id, direction, duration_seconds=None, *, throw=None):
        enemy = self.enemies.get(enemy_id)
        if not self._can_break(enemy):
            return False
        self.knock_back(enemy_id, direction, throw=throw)
        self._start_break(enemy, self.break_settings.duration_seconds if duration_seconds is None else duration_seconds)
        return True

    def counter_sweep(self, attacker_id, player_m, *, length_m, radius_m, ripple_seconds,
                      throw_distance_m_by_kind, throw_seconds):
        """받아친 적과 그 방향 캡슐 안의 적을 날려 제압한다.

        받아친 적은 캡슐 밖이어도 바로 적용하고, 나머지는 가까운 순서로 최대 ripple_seconds만큼 늦춘다.
        결과는 적용 시점에 counter_events로 쌓인다.
        """
        attacker = self.enemies.get(attacker_id)
        if attacker is None:
            return
        toward = attacker.position_m - player_m
        axis = toward.normalized(Vec2(1, 0))
        end = player_m + axis * length_m
        swept = []
        for enemy in self.enemies.values():
            if (enemy.alive and enemy.enemy_id != attacker_id and segment_circle(
                    player_m, end, enemy.position_m, radius_m + enemy.profile.radius_m) is not None):
                swept.append((min(1., (enemy.position_m - player_m).length / length_m), enemy.enemy_id))
        for fraction, enemy_id in [(0., attacker_id), *sorted(swept)]:
            self._pending_throws.append((self.elapsed_seconds + fraction * ripple_seconds, enemy_id, player_m, axis,
                                         throw_distance_m_by_kind, throw_seconds))
        self._apply_pending_throws()

    def _apply_pending_throws(self):
        waiting = []
        for row in self._pending_throws:
            due, enemy_id, origin, axis, distances, seconds = row
            if due > self.elapsed_seconds + 1e-9:
                waiting.append(row)
                continue
            enemy = self.enemies.get(enemy_id)
            if enemy is None or not enemy.alive:
                continue
            away = (enemy.position_m - origin).normalized(axis)
            throw = distances[enemy.profile.kind], seconds
            broke = self.counter_break(enemy_id, away, throw=throw)
            if not broke:
                # 제압 중이거나 면역인 적은 밀리기만 한다.
                self.knock_back(enemy_id, away, throw=throw)
            self.counter_events.append((enemy_id, broke))
        self._pending_throws = waiting

    def _take_reaction_movement(self, enemy, seconds):
        remaining = enemy.knockback_remaining_seconds
        elapsed = min(seconds, remaining)
        movement = None
        if elapsed > 0:
            # 선형 감속 속도를 구간 적분해 프레임 수와 관계없이 지정 거리만큼 민다.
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
        """교전 종료 뒤에도 잔여 밀림·사망 표시만 진행한다. 공격·게임 시간은 멈춘다."""
        if not isfinite(seconds) or seconds < 0:
            raise ValueError("피격 표현 갱신은 0 이상의 유한한 초다.")
        self.reaction_elapsed_seconds += seconds
        if self.movement_batch is not None:
            self.movement_batch.advance(self, seconds, Vec2(), Vec2(), reactions_only=True)
        else:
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

    def _begin_attack(self, enemy, kind):
        enemy.attack_kind = kind
        enemy.phase = "windup"
        enemy.remaining_seconds = phase_duration_seconds(enemy.profile, "windup", kind)
        enemy.hit_player = False

    def melee_cues(self):
        """신호 구간에 있는 근접 준비 적. 상태만 읽으며 Break·넉백으로 끊긴 공격은 빠진다."""
        if self.movement_batch is not None:
            storage = self.enemies.storage
            views = storage.views
            candidates = (views[row] for row in self.movement_batch.melee_windup_rows(storage).tolist())
        else:
            candidates = (enemy for enemy in self.enemies.values()
                          if enemy.phase == "windup" and enemy.attack_kind == "melee" and enemy.health > 0)
        return [enemy for enemy in candidates
                if 0 < enemy.remaining_seconds <= enemy.profile.cue_lead_seconds]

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
        if enemy.phase == "move":
            self._think(enemy, seconds, end)
        elif enemy.phase == "recovery":
            # 사격 후 회수 중에 거리를 조절한다. 준비·공격 중에는 방향을 고정한다.
            if enemy.attack_kind == "ranged":
                delta = end - enemy.position_m
                movement = ranged_recovery(delta.x, delta.y, profile.speed_mps * seconds, profile.preferred_range_m)
                self._move(enemy, Vec2(*movement), locomotion=True)
        self._advance_attack(enemy, seconds, start, end)

    def _advance_attack(self, enemy, seconds, start, end):
        profile = enemy.profile
        if enemy.phase == "active" and enemy.attack_kind == "melee" and not enemy.hit_player:
            x, y = enemy.position_xy
            fx, fy = enemy.facing_xy
            reach = profile.melee_reach_m
            tip_x, tip_y = x + fx * reach, y + fy * reach
            side_x, side_y = abs(fy) * reach * .3, abs(fx) * reach * .3
            radius = self.player_radius_m
            close = (max(start.x, end.x) >= min(x, tip_x) - side_x - radius
                     and min(start.x, end.x) <= max(x, tip_x) + side_x + radius
                     and max(start.y, end.y) >= min(y, tip_y) - side_y - radius
                     and min(start.y, end.y) <= max(y, tip_y) + side_y + radius)
            if close and moving_circle_touches_polygon(start, end, radius, enemy.attack_polygon):
                self.hit_events.append(EnemyHit(enemy.enemy_id, "melee", profile.melee_damage, enemy.facing,
                                                enemy.position_m, end))
                enemy.hit_player = True
        if enemy.phase == "move":
            return
        enemy.remaining_seconds -= seconds
        if enemy.remaining_seconds > 1e-9:
            return
        if enemy.phase == "windup":
            enemy.phase = "active"
            enemy.remaining_seconds += profile.active_seconds
            if enemy.attack_kind == "ranged":
                muzzle = enemy.position_m + enemy.facing * (profile.radius_m + .5)
                self.projectiles.spawn(enemy.eid, owner=enemy.enemy_id, position_m=muzzle, previous_m=muzzle,
                    direction=enemy.facing, remaining_m=profile.projectile_range_m,
                    speed_mps=profile.projectile_speed_mps, damage=profile.shot_damage)
                self.shots_fired += 1
        elif enemy.phase == "active":
            enemy.phase = "recovery"
            enemy.remaining_seconds += profile.recovery_seconds
        else:
            enemy.phase, enemy.remaining_seconds = "move", 0

    def _advance_enemies(self, step, start, end, cell_size):
        if self.movement_batch is not None:
            return self.movement_batch.advance(self, step, start, end, cell_size=cell_size)
        else:
            for enemy in self.enemies.values():
                self._advance_enemy(enemy, step, start, end)

    def advance(self, seconds, previous_player_m, player_m):
        if not isfinite(seconds) or seconds < 0:
            raise ValueError("교전 갱신 시간은 0 이상의 유한한 초다.")
        self.hit_events = []
        if self.movement_batch is None:
            stationary = Vec2()
            for enemy in self.enemies.values():
                enemy.locomotion_step_m = stationary
        else:
            self.movement_batch.reset_locomotion(self.enemies.storage)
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
        if self.movement_batch is None:
            self._sync_spacing()
        displacement = end - start
        first = start
        # 이동할 때 공간 탐색 자료를 갱신하므로 같은 교전 갱신의 서브스텝끼리 공유한다.
        cell_size = None
        for index in range(count):
            last = start + displacement * ((index + 1) / count)
            # 새 탄환은 다음 구간부터 이동시켜 발사 전 시간을 소비하지 않는다.
            self._advance_projectiles(step, first, last)
            cell_size = self._advance_enemies(step, first, last, cell_size)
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


    def hold_breaks(self, enemy_ids):
        """피니셔 연출 동안 대상의 제압 타이머를 멈춘다. 남은 시간이 짧으면 최소 여유를 준다."""
        self.release_held_breaks()
        for enemy_id in enemy_ids:
            enemy = self.enemies.get(enemy_id)
            if enemy is not None and enemy.alive and enemy.phase == "break":
                self._held_breaks[enemy_id] = max(enemy.remaining_seconds, MIN_HELD_BREAK_SECONDS)
        self._restore_held_breaks()

    def release_held_breaks(self):
        self._held_breaks = {}

    def _restore_held_breaks(self):
        for enemy_id, held in self._held_breaks.items():
            enemy = self.enemies.get(enemy_id)
            if enemy is None or not enemy.alive or enemy.phase != "break":
                continue
            added = held - enemy.remaining_seconds
            if added <= 0:
                continue
            enemy.remaining_seconds = held
            # 쓰러짐 동작의 경과(지속 - 남은 시간)는 계속 흐르고 면역 시각도 같은 만큼 늦춘다.
            enemy.break_duration_seconds += added
            if enemy_id in self.break_immune_until:
                self.break_immune_until[enemy_id] += added

    def finisher_sweep(self, target_id, *, radius_m, splash_damage, cripple_health_ratio):
        """결정타가 주 대상 주변에 주는 결과를 (적 ID, 결과, 피해) 순서로 반환한다.

        Break 상태의 적만 체급별 처치·빈사를 받는다. 그 밖의 적은 죽지 않는 피해를 받는다.
        주 대상은 항상 Break 상태로 취급하며 첫 항목이다.
        """
        target = self.enemies.get(target_id)
        if target is None or not target.alive:
            return []
        center = target.position_m
        nearby = sorted(((enemy.position_m - center).length, enemy.enemy_id) for enemy in self.enemies.values()
                        if enemy.alive and enemy.enemy_id != target_id
                        and (enemy.position_m - center).length <= radius_m + enemy.profile.radius_m)
        results = []
        for enemy_id in (target_id, *(enemy_id for _, enemy_id in nearby)):
            enemy = self.enemies[enemy_id]
            if enemy_id != target_id and enemy.phase != "break":
                results.append((enemy_id, "splash", max(0, min(splash_damage, enemy.health - 1))))
                continue
            floor = ceil(enemy.profile.health * cripple_health_ratio)
            if enemy.profile.finisher_result == "cripple" and enemy.health > floor:
                results.append((enemy_id, "cripple", enemy.health - floor))
            else:
                results.append((enemy_id, "kill", enemy.health))
        return results

    def _advance_projectiles(self, seconds, start, end):
        if not self.projectiles:
            return
        if self.movement_batch is not None:
            expired = self.movement_batch.advance_projectiles(self.projectiles, seconds, start, end,
                                                            self.player_radius_m + .35, self.bounds_m)
            for bullet, hit in expired:
                if hit:
                    row = bullet._record
                    origin = Vec2(row.x, row.y)
                    direction = bullet.direction
                    endpoint = origin + direction * min(row.remaining, row.speed * seconds)
                    self.hit_events.append(EnemyHit(bullet.owner, "ranged", bullet.damage, direction,
                                                    origin - direction * 8, endpoint))
                self.projectiles.discard(bullet)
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
