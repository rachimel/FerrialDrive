"""스왑 카운터의 짧은 유효 구간과 백웨폰 발사 상태."""

from collections import Counter
from dataclasses import dataclass
from math import atan2, cos, isfinite, pi, radians, sin

from .back_weapon import BackWeaponDeployment
from .geometry import Vec2, segment_circle


MISSILE_SPEED_MPS = 210
MISSILE_BOOST_SECONDS = .14
MISSILE_STEER_STEP_SECONDS = 1 / 60
MISSILE_SMOKE_INTERVAL_SECONDS = .0075
MISSILE_CONTACT_RADIUS_M = 4
MISSILE_DOUBLE_FLYBY_DISTANCE_M = 32
MISSILE_FLYBY_WAYPOINT_RADIUS_M = 3
MISSILE_RETARGET_SPREAD_MARGIN_M = 25
MISSILE_WAVE_DELAY_SECONDS = .10
MISSILE_BLAST_HIT_COUNT = 3
MISSILE_BLAST_HIT_INTERVAL_SECONDS = .07
MISSILE_BLAST_SHAKE_PIXELS = 36


@dataclass
class Missile:
    trail_id: int
    target_id: str
    target_position: Vec2
    position: Vec2
    direction: Vec2
    remaining_m: float
    height_pixels: float
    flyby_offsets: tuple[Vec2, ...]
    damage: int
    flybys_completed: int = 0
    smoke_seconds: float = 0
    age_seconds: float = 0


@dataclass(frozen=True)
class MissileTrailSample:
    trail_id: int
    position: Vec2
    height_pixels: float
    direction: Vec2
    age_seconds: float = 0
    flight_seconds: float = 0


@dataclass(frozen=True)
class MissileImpact:
    position: Vec2
    age_seconds: float
    damage: int


@dataclass
class MissileBlastHits:
    impact: MissileImpact
    targets: tuple[str, ...]
    age_seconds: float
    emitted: int = 0


class SwapActions:
    def __init__(self, settings):
        self.settings = settings
        self.back = BackWeaponDeployment(duration_seconds=settings["back_weapon_seconds"])
        self.vent_seconds = settings.get("back_weapon_vent_seconds", .65)
        self.launch_height_pixels = settings.get("missile_launch_height_pixels", 169)
        self.blast_radius_m = settings.get("missile_blast_radius_m", 8)
        self.damage_by_energy_level = tuple(settings.get("missile_damage_by_energy_level", (75, 100, 150)))
        self.overdrive_damage = settings.get("missile_overdrive_damage", 200)
        if "missile_damage" in settings:
            self.damage_by_energy_level = (settings["missile_damage"],) * 3
        if len(self.damage_by_energy_level) != 3 or any(type(damage) is not int or damage <= 0
                                                        for damage in (*self.damage_by_energy_level,
                                                                       self.overdrive_damage)):
            raise ValueError("미사일의 에너지 레벨별 피해와 Overdrive 피해는 양의 정수여야 한다.")
        self.launch_offsets_m = settings.get("missile_launch_offsets_m", ((-1.11, -1.85), (-1.11, -1.30), (-1.11, -.76)))
        if (not all(isfinite(value) and value > 0 for value in (self.vent_seconds, self.launch_height_pixels))
                or len(self.launch_offsets_m) != 3
                or any(len(offset) != 2 or not all(map(isfinite, offset)) for offset in self.launch_offsets_m)):
            raise ValueError("백웨폰 냉각 시간, 발사 높이, 세 셀의 2축 좌표가 필요하다.")
        for name in ("counter_cooldown_seconds", "counter_window_seconds",
                     "missile_cooldown_seconds", "missile_range_m"):
            if not isfinite(settings[name]) or settings[name] <= 0:
                raise ValueError(f"{name}은 양수 유한값이어야 한다.")
        self.counter_half_angle_degrees = settings.get("counter_half_angle_degrees", 100)
        if not 0 < self.counter_half_angle_degrees <= 180:
            raise ValueError("counter_half_angle_degrees는 0 초과 180 이하여야 한다.")
        if not isfinite(self.blast_radius_m) or self.blast_radius_m <= 0:
            raise ValueError("미사일 폭발 반경은 양수 유한값이어야 한다.")
        self.reset()

    def reset(self):
        self.cooldown = self.missile_cooldown = self.window = self.success_seconds = 0.0
        self.pending_counter = self.pending_missile = False
        self.counter_motion = "counter_success"
        self.back.swap(None, back_weapon_equipped=False)
        self.back.phase = 0.0
        self.back_stage = "stowed"
        self.back_elapsed_seconds = 0.0
        self.missiles = []
        self.followup_targets = ()
        self.followup_seconds = 0.
        self.followup_damage = 0
        self.blast_hits = []
        self.next_trail_id = 0

    def swapped(self, slot, *, sword_transition, back_weapon_equipped):
        self.pending_counter = sword_transition and self.cooldown <= 0
        if back_weapon_equipped and self.missile_cooldown <= 0 and self.back_stage == "stowed":
            self.pending_missile = True
            self.back.selected_slot = slot

    def update(self, seconds, *, cooldown_rate=1, animation_rate=1):
        self.cooldown = max(0, self.cooldown - seconds * cooldown_rate)
        self.missile_cooldown = max(0, self.missile_cooldown - seconds * cooldown_rate)
        self.window = max(0, self.window - seconds)
        self.success_seconds = max(0, self.success_seconds - seconds)
        self.update_back_slot(seconds, animation_rate)

    def update_back_slot(self, seconds, animation_rate):
        while seconds > 0 and self.back_stage not in ("stowed", "launching"):
            moving = self.back_stage != "cooling"
            rate = animation_rate if moving else 1
            duration = self.back.duration_seconds if moving else self.vent_seconds
            elapsed = min(seconds, (duration - self.back_elapsed_seconds) / rate)
            seconds -= elapsed
            self.back_elapsed_seconds += elapsed * rate
            if moving:
                self.back.update(elapsed * animation_rate)
            if self.back_elapsed_seconds < duration - 1e-9:
                return
            self.back_elapsed_seconds = 0
            if self.back_stage == "extending":
                self.back.phase = 1.0
                self.back_stage = "cooling"
            elif self.back_stage == "cooling":
                self.back.swap(self.back.selected_slot, back_weapon_equipped=False)
                self.back_stage = "retracting"
            else:
                self.back.phase = 0.0
                self.back_stage = "stowed"

    def blade_swept(self, vertices, motion):
        """칼 궤적이 처음 생긴 순간부터 판정 창을 연다."""
        self.counter_motion = "counter_success_sheath" if motion == "sword_sheath" else "counter_success"
        if vertices and self.pending_counter:
            self.pending_counter = False
            self.window = self.settings["counter_window_seconds"]
            self.cooldown = self.settings["counter_cooldown_seconds"]

    def counter(self, incoming, facing):
        """판정 창 동안 전방 각도 안에서 온 공격을 받아낸다.

        incoming은 플레이어에서 공격이 온 쪽, facing은 시선 방향이며 같은 월드 좌표계다.
        칼 궤적의 모양은 판정에 쓰지 않는다.
        """
        scale = incoming.length * facing.length
        limit = cos(radians(self.counter_half_angle_degrees))
        if (self.window <= 0 or scale <= 1e-9
                or (incoming.x * facing.x + incoming.y * facing.y) / scale < limit - 1e-9):
            return False
        self.window = 0
        self.success_seconds = .32
        return True

    def launch(self, origin, facing, targets, *, seconds=0., energy_level=1, overdrive=False, locked_target_id=None):
        if self.followup_targets:
            self.followup_seconds -= seconds
            if self.followup_seconds > 1e-9:
                return ()
            positions = dict(targets)
            candidates = [(distance, target_id, positions.get(target_id, point))
                          for distance, target_id, point in self.followup_targets]
            self.followup_targets = ()
            self.begin_deployment()
            return self.launch_wave(origin, facing, candidates, self.followup_damage, followup=True)
        if not self.pending_missile:
            return ()
        self.pending_missile = False
        radius = self.settings["missile_range_m"]
        candidates = [(distance, target_id, point) for target_id, point in targets
                      if (distance := (point - origin).length) <= radius]
        locked = next((row for row in candidates if row[1] == locked_target_id), None)
        candidates = [locked] if locked is not None else sorted(candidates, key=lambda row: (row[0], row[1]))[:3]
        if not candidates:
            self.begin_deployment()
            return ()
        damage = self.overdrive_damage if overdrive else self.damage_by_energy_level[energy_level - 1]
        self.followup_targets = tuple(candidates)
        self.followup_seconds = MISSILE_WAVE_DELAY_SECONDS
        self.followup_damage = damage
        self.missile_cooldown = self.settings["missile_cooldown_seconds"]
        self.back_stage = "launching"
        return self.launch_wave(origin, facing, candidates, damage)

    def begin_deployment(self):
        self.back.swap(self.back.selected_slot, back_weapon_equipped=True)
        self.back_stage = "extending"

    def launch_wave(self, origin, facing, candidates, damage, *, followup=False):
        side = Vec2(-facing.y, facing.x)
        salvo = []
        spread = (-.54, -.16, .54) if followup else (-.40, .12, .42)
        for index, (forward_m, side_m) in enumerate(self.launch_offsets_m):
            distance, target_id, target_position = candidates[index % len(candidates)]
            direction = (facing + side * spread[index]).normalized(facing)
            position = origin + facing * forward_m + side * side_m
            approach = (target_position - origin).normalized(facing)
            bank = Vec2(-approach.y, approach.x) * (-1 if (index == 0 or followup and index == 1) else 1)
            flyby_offsets = (approach * 10 + bank * (9 + 2 * index),)
            if distance >= MISSILE_DOUBLE_FLYBY_DISTANCE_M:
                flyby_offsets += (approach * -11 + bank * (13 + 2 * index),)
            travel_budget_m = distance + 32 + 48 * len(flyby_offsets)
            salvo.append(Missile(self.next_trail_id, target_id, target_position, position, direction, travel_budget_m,
                                 self.launch_height_pixels, flyby_offsets, damage))
            self.next_trail_id += 1
        self.missiles.extend(salvo)
        return salvo

    def take_blast_hits(self, seconds, new_blasts):
        for blast in self.blast_hits:
            blast.age_seconds += seconds
        self.blast_hits.extend(new_blasts)
        due = []
        for blast in self.blast_hits:
            while blast.emitted < MISSILE_BLAST_HIT_COUNT:
                elapsed = blast.age_seconds - blast.emitted * MISSILE_BLAST_HIT_INTERVAL_SECONDS
                if elapsed < -1e-9:
                    break
                index = blast.emitted
                due.append((elapsed, blast.impact.position, blast.targets, blast.impact.damage, index))
                blast.emitted += 1
        self.blast_hits[:] = [blast for blast in self.blast_hits if blast.emitted < MISSILE_BLAST_HIT_COUNT]
        return sorted(due, key=lambda hit: hit[0], reverse=True)

    def steer(self, seconds, targets):
        impacts, smoke, active = [], [], []
        incoming = Counter(missile.target_id for missile in self.missiles)
        for missile in self.missiles:
            coast = min(seconds, max(0., MISSILE_BOOST_SECONDS - missile.age_seconds))
            remaining = seconds - coast
            impact = self.advance_missile(missile, coast, None, smoke, remaining) if coast else None
            if impact is None:
                self.update_missile_target(missile, targets, incoming)
            while impact is None and remaining > 1e-9:
                step_seconds = min(remaining, MISSILE_STEER_STEP_SECONDS)
                remaining -= step_seconds
                impact = self.advance_missile(missile, step_seconds, missile.target_position, smoke, remaining)
            if impact is None:
                active.append(missile)
            else:
                impacts.append(impact)
        self.missiles = active
        return impacts, smoke

    def update_missile_target(self, missile, targets, incoming):
        target = targets.get(missile.target_id)
        if target is not None:
            missile.target_position = target
            return
        max_distance_m = min(missile.remaining_m, self.settings["missile_range_m"])
        candidates = [(distance_m, target_id, point) for target_id, point in targets.items()
                      if (distance_m := (point - missile.position).length) <= max_distance_m]
        if not candidates:
            return
        nearest_m = min(distance_m for distance_m, _, _ in candidates)
        _, target_id, target = min(
            (row for row in candidates if row[0] <= nearest_m + MISSILE_RETARGET_SPREAD_MARGIN_M),
            key=lambda row: (incoming[row[1]], row[0], row[1]),
        )
        incoming[target_id] += 1
        missile.target_id = target_id
        missile.target_position = target
        missile.flyby_offsets = ()
        missile.flybys_completed = 0

    def advance_missile(self, missile, seconds, target, smoke, frame_remainder):
        start, previous_height = missile.position, missile.height_pixels
        previous_direction = missile.direction
        missile.age_seconds += seconds
        speed = MISSILE_SPEED_MPS * min(1., .36 + missile.age_seconds * 2.7)
        height = self.launch_height_pixels + 30 * min(1., missile.age_seconds / MISSILE_BOOST_SECONDS)
        flying_past = target is not None and missile.flybys_completed < len(missile.flyby_offsets)
        waypoint = None
        if target is not None:
            if flying_past:
                waypoint = target + missile.flyby_offsets[missile.flybys_completed]
            delta = (waypoint if waypoint is not None else target) - start
            angle = atan2(missile.direction.y, missile.direction.x)
            difference = (atan2(delta.y, delta.x) - angle + pi) % (2 * pi) - pi
            turn_phase = min(1., (missile.age_seconds - MISSILE_BOOST_SECONDS) / .055)
            turn = (9 + 23 * turn_phase) * seconds
            angle += max(-turn, min(turn, difference))
            missile.direction = Vec2(cos(angle), sin(angle))
            speed *= (.55 + .45 * max(0., cos(difference))) * (.55 + .45 * min(1., delta.length / 18))
            floor_height = 94 if flying_past else 48
            height = floor_height + (height - floor_height) * min(1., delta.length / 38)
        step = min(seconds * speed, missile.remaining_m)
        displacement = missile.direction * step
        contact = None
        if waypoint is not None:
            if segment_circle(start, start + displacement, waypoint, MISSILE_FLYBY_WAYPOINT_RADIUS_M) is not None:
                missile.flybys_completed += 1
        elif target is not None:
            contact = segment_circle(start, start + displacement, target, MISSILE_CONTACT_RADIUS_M)
        travel_fraction = 1. if contact is None else contact
        travel_seconds = step * travel_fraction / speed
        missile.position = start + displacement * travel_fraction
        missile.height_pixels += (height - missile.height_pixels) * min(1., travel_seconds * 13)
        missile.remaining_m -= step * travel_fraction
        sample_time = MISSILE_SMOKE_INTERVAL_SECONDS - missile.smoke_seconds
        while 0 < travel_seconds and sample_time <= travel_seconds + 1e-12:
            phase = min(1., sample_time / travel_seconds)
            sample_height = previous_height + (missile.height_pixels - previous_height) * phase
            age = seconds - sample_time
            heading = previous_direction + (missile.direction - previous_direction) * (sample_time / seconds)
            smoke.append(MissileTrailSample(missile.trail_id, start + (missile.position - start) * phase,
                         sample_height, heading, max(0., age + frame_remainder), missile.age_seconds - age))
            sample_time += MISSILE_SMOKE_INTERVAL_SECONDS
        missile.smoke_seconds = max(0., travel_seconds - sample_time + MISSILE_SMOKE_INTERVAL_SECONDS)
        if contact is not None or missile.remaining_m <= 1e-9:
            return MissileImpact(missile.position, max(0., seconds - travel_seconds + frame_remainder), missile.damage)
        return None
