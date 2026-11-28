"""기관단총의 연사·회복·투영 월드 좌표 탄환. 창·HUD·이미지와 독립이다."""

from dataclasses import dataclass
from math import cos, floor, hypot, isfinite, radians, sin
from random import Random

from .ammo import recovered_rounds
from .config import CombatConfig
from .geometry import Vec2
from .entity_storage import EntityRegistry
from .projectile_storage import GunProjectile, GunProjectileView, ProjectileGroup, projectile_storage
from .projectile_contacts import ProjectileContacts


@dataclass(frozen=True)
class GunImpact:
    position: Vec2
    direction: Vec2
    damage: int
    explosion_radius_m: float = 0
    explosion_damage: int = 0


@dataclass(frozen=True)
class ShotPattern:
    pellet_count: int
    spread_degrees: float
    range_m: float

    def __post_init__(self):
        if type(self.pellet_count) is not int or self.pellet_count < 1:
            raise ValueError("산탄 개수는 양수 정수다.")
        if not isfinite(self.spread_degrees) or not 0 <= self.spread_degrees < 90:
            raise ValueError("산탄 퍼짐 반각은 0 이상 90도 미만이다.")
        if not isfinite(self.range_m) or self.range_m <= 0:
            raise ValueError("산탄 사거리는 양수 유한 미터 값이어야 한다.")


def explosion_targets(impact, primary_target, targets, projection):
    """명중점과 적 중심의 지면 거리를 비교한다. 표시 높이는 거리에서 제외한다."""
    impact_x, impact_y = impact.position.x, impact.position.y
    center = primary_target.center
    offset_x, offset_y = projection.unproject((impact_x - center.x, impact_y - center.y))
    primary_position = primary_target.position_m
    radius = impact.explosion_radius_m
    for target in targets:
        position = target.position_m
        if primary_position is not None and position is not None:
            # 경계의 반올림과 후보 순서를 보존하고 임시 벡터만 생략한다.
            dx = (position[0] - primary_position[0]) - offset_x
            dy = (position[1] - primary_position[1]) - offset_y
        else:
            center = target.center
            dx, dy = projection.unproject((center.x - impact_x, center.y - impact_y))
        if hypot(dx, dy) <= radius:
            yield target


class RangedCombat:
    def __init__(self, settings=None, *, seed=0, range_m=None, projection=None, penetration_count=0,
                 projectiles=None, owner_eid=None, recovery_interval_seconds=None):
        if (range_m is None) != (projection is None):
            raise ValueError("미터 사거리와 월드 투영은 함께 지정해야 한다.")
        if range_m is not None and (isinstance(range_m, bool) or not isfinite(range_m) or range_m <= 0):
            raise ValueError("탄환 사거리는 양수 유한 미터 값이어야 한다.")
        if type(penetration_count) is not int or penetration_count < 0:
            raise ValueError("탄환 관통 횟수는 0 이상 정수다.")
        if recovery_interval_seconds is not None and (not isfinite(recovery_interval_seconds)
                                                       or recovery_interval_seconds <= 0):
            raise ValueError("고정 탄약 회복 간격은 양수 유한 초 단위다.")
        self.penetration_count = penetration_count
        self.settings = settings or CombatConfig()
        self.seed = seed
        self.range_m, self.projection = range_m, projection
        self.recovery_interval_seconds = recovery_interval_seconds
        self._contacts = ProjectileContacts()
        storage = projectile_storage(EntityRegistry()) if projectiles is None else projectiles
        self.projectiles = ProjectileGroup(storage, GunProjectileView)
        self.registry = storage.registry
        self.owner_eid = self.registry.create() if owner_eid is None else owner_eid
        self._target_ids = {}
        self.reset()

    def warm_collision(self):
        self._contacts.warm_up()

    def reset(self):
        self.random = Random(self.seed)
        self.elapsed_seconds = 0.0
        self.ammo = self.settings.magazine_rounds
        self.recovery_fraction = 0.0
        self.last_shot_seconds = -1e6
        self.next_shot_seconds = 0.0
        self.projectiles.clear()
        for eid in self._target_ids.values():
            self.registry.release(eid)
        self._target_ids.clear()
        self.hits = []
        self.hit_details = {}
        self.impact_events = []
        self.trigger_events = []
        self.shot_events = []
        self.reloaded_rounds = 0
        self.shots_fired = 0
        self.muzzle = Vec2()
        self.shot_direction = Vec2(1, 0)
        self.rate = 1.0

    @property
    def shot_age_seconds(self):
        return self.elapsed_seconds - self.last_shot_seconds

    @property
    def interval_seconds(self):
        return self.settings.shot_interval_seconds / self.rate

    def _recover_until(self, time_seconds):
        if self.recovery_interval_seconds is None:
            amount = recovered_rounds(self.settings, self.elapsed_seconds, time_seconds, self.last_shot_seconds)
        else:
            recovery_start = self.last_shot_seconds + self.settings.ammo_recovery_delay_seconds
            amount = max(0, time_seconds - max(self.elapsed_seconds, recovery_start)) / self.recovery_interval_seconds
        progress = self.recovery_fraction + amount
        whole = min(self.settings.magazine_rounds - self.ammo, floor(progress + 1e-9))
        self.ammo += whole
        self.reloaded_rounds += whole
        self.recovery_fraction = max(0, progress - whole) if self.ammo < self.settings.magazine_rounds else 0
        self.elapsed_seconds = time_seconds

    def _target_eid(self, target):
        eid = getattr(target, "eid", None)
        if eid is not None:
            return eid
        if target.target_id not in self._target_ids:
            self._target_ids[target.target_id] = self.registry.create()
        return self._target_ids[target.target_id]

    def _advance_projectile(self, projectile, seconds, targets):
        origin, direction = projectile.position, projectile.direction
        distance = min(projectile.remaining_pixels, projectile._record.speed * seconds)
        end = origin + direction * distance
        contacts = self._contacts.find(origin, end, targets, self.settings.bullet_radius_units)
        for time, target in sorted(contacts, key=lambda hit: (hit[0], hit[1].target_id)):
            eid, target_id = self._target_eid(target), target.target_id
            if not self.registry.valid(eid) or eid in projectile.hit_target_ids:
                continue
            position = origin + (end - origin) * time
            impact = GunImpact(position, direction, projectile.damage,
                               projectile.explosion_radius_m, projectile.explosion_damage)
            self.hits.append((projectile.shot_id, target_id))
            self.hit_details[projectile.shot_id] = impact
            self.impact_events.append((projectile.shot_id, target_id, impact))
            projectile.hit_target_ids.add(eid)
            if projectile.penetrations_remaining <= 0:
                projectile.previous, projectile.position = projectile.position, position
                projectile.traveled_pixels += distance * time
                projectile.remaining_pixels -= distance * time
                return False
            projectile.penetrations_remaining -= 1
        projectile.previous, projectile.position = projectile.position, end
        projectile.remaining_pixels -= distance
        projectile.traveled_pixels += distance
        return projectile.remaining_pixels > 1e-9

    def update(self, delta_seconds, origin, target, targets=(), *, firing=False, aiming=False, rate=1, max_shots=None,
               damage=None, consume_ammo=True, explosion_radius_m=0, explosion_damage=0, pattern=None,
               penetration_count=None):
        if not isfinite(delta_seconds) or delta_seconds < 0 or not isfinite(rate) or rate <= 0:
            raise ValueError("갱신 시간은 0 이상 초, 연사 배율은 양수다.")
        if max_shots is not None and (type(max_shots) is not int or max_shots <= 0):
            raise ValueError("단발 요청의 발사 한도는 양수 정수다.")
        damage = self.settings.bullet_damage if damage is None else damage
        if type(damage) is not int or damage <= 0 or type(consume_ammo) is not bool:
            raise ValueError("총탄 피해량은 양수 정수, 탄약 소모 여부는 bool이다.")
        if (not isfinite(explosion_radius_m) or explosion_radius_m < 0
                or type(explosion_damage) is not int or explosion_damage < 0
                or bool(explosion_radius_m) != bool(explosion_damage)):
            raise ValueError("폭발 반경·피해는 함께 양수 또는 함께 0이어야 한다.")
        if pattern is not None and self.projection is None:
            raise ValueError("산탄의 미터 사거리에는 월드 투영이 필요하다.")
        penetrations = self.penetration_count if penetration_count is None else penetration_count
        if type(penetrations) is not int or penetrations < 0:
            raise ValueError("탄환 관통 횟수는 0 이상 정수다.")
        start, end = self.elapsed_seconds, self.elapsed_seconds + delta_seconds
        self.hits = []
        self.hit_details = {}
        self.impact_events = []
        self.trigger_events = []
        self.shot_events = []
        self.reloaded_rounds = 0
        if rate != self.rate:
            self.next_shot_seconds = start + max(0, self.next_shot_seconds - start) * self.rate / rate
            self.rate = rate
        if self.projectiles or (firing and max(start, self.next_shot_seconds) < end - 1e-10):
            self._contacts.prepare(targets, self.settings.bullet_radius_units)
        expired = [p for p in self.projectiles if not self._advance_projectile(p, delta_seconds, targets)]
        for projectile in expired:
            self.projectiles.discard(projectile)
        if firing:
            time = max(start, self.next_shot_seconds)
            attempts = 0
            while time < end - 1e-10 and (max_shots is None or attempts < max_shots):
                attempts += 1
                self._recover_until(time)
                if self.ammo or not consume_ammo:
                    muzzle = origin(time - start) if callable(origin) else origin
                    spread = self.settings.aim_spread_degrees if aiming else self.settings.hip_spread_degrees
                    aim_direction = (target - muzzle).normalized(Vec2(1, 0))
                    pellet_count = pattern.pellet_count if pattern else 1
                    if pattern:
                        spread = pattern.spread_degrees
                    if consume_ammo:
                        self.ammo -= 1
                        self.recovery_fraction = 0
                    self.last_shot_seconds = time
                    self.shots_fired += 1
                    self.trigger_events.append("shot")
                    self.muzzle = muzzle
                    range_m = pattern.range_m if pattern else self.range_m
                    for _ in range(pellet_count):
                        angle = radians(self.random.uniform(-spread, spread))
                        direction = Vec2(aim_direction.x * cos(angle) - aim_direction.y * sin(angle),
                                         aim_direction.x * sin(angle) + aim_direction.y * cos(angle))
                        self._spawn_projectile(muzzle, direction, range_m, damage, end - time, targets,
                                               explosion_radius_m, explosion_damage, penetrations)
                    self.shot_direction = aim_direction if pattern else direction
                    if pattern:
                        self.shot_events.append((muzzle, aim_direction))
                else:
                    self.trigger_events.append("empty")
                self.next_shot_seconds = time + self.interval_seconds
                time = self.next_shot_seconds
        else:
            self.next_shot_seconds = max(start, self.next_shot_seconds)
        self._recover_until(end)

    def fire_followup(self, muzzle, direction, targets, *, range_m, damage, seconds):
        self._contacts.prepare(targets, self.settings.bullet_radius_units)
        self.shots_fired += 1
        self.muzzle, self.shot_direction = muzzle, direction
        self.trigger_events.append("shot")
        self.shot_events.append((muzzle, direction))
        self._spawn_projectile(muzzle, direction, range_m, damage, seconds, targets, 0, 0, 0)

    def _spawn_projectile(self, muzzle, direction, range_m, damage, seconds, targets,
                          explosion_radius_m, explosion_damage, penetrations):
        range_pixels = self.settings.bullet_range_units
        if range_m is not None:
            # 실제 발사 방향을 역투영해 1 투영 픽셀에 해당하는 미터를 구한다.
            meters_per_pixel = hypot(*self.projection.unproject((direction.x, direction.y)))
            range_pixels = range_m / meters_per_pixel
        projectile = self.projectiles.spawn(self.owner_eid, shot_id=self.shots_fired,
            position=muzzle, direction=direction, remaining_pixels=range_pixels, previous=muzzle,
            traveled_pixels=0., damage=damage, penetrations_remaining=penetrations,
            hit_target_ids=set(), explosion_radius_m=explosion_radius_m, explosion_damage=explosion_damage)
        projectile._record.speed = self.settings.bullet_speed_units_per_second
        if not self._advance_projectile(projectile, seconds, targets):
            self.projectiles.discard(projectile)
