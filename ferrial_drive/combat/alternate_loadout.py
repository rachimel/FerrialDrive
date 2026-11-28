"""로드아웃 2 아킴보 산탄과 톤파의 전투 수치 및 연계."""

from dataclasses import dataclass
from math import cos, isfinite, radians, sin

from ferrial_drive.assets.combo import ComboPlayback
from ferrial_drive.assets.directional import SCREEN_DIRECTIONS
from ferrial_drive.assets.sprites import SpriteClip, SpriteFrame
from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.locomotion import direction_name


TONFA_HIT_PHASE = .46


def step_progress(phase):
    phase = max(0, min(1, phase))
    return phase * phase * (3 - 2 * phase)


@dataclass(frozen=True)
class TonfaStrike:
    direction: Vec2
    attack_hand: str
    shotgun_hand: str | None
    offset_seconds: float
    origin_m: Vec2 | None = None


class TonfaCombo:
    def __init__(self, *, damage, shotgun_damage, reach_m, half_angle_degrees, hit_interval_seconds,
                 step_distance_m=1.4):
        if (any(type(amount) is not int or amount < 1 for amount in (damage, shotgun_damage))
                or not isfinite(reach_m) or reach_m <= 0
                or not isfinite(half_angle_degrees) or not 0 < half_angle_degrees < 90
                or not isfinite(hit_interval_seconds) or hit_interval_seconds <= 0
                or not isfinite(step_distance_m) or step_distance_m < 0):
            raise ValueError("톤파 공격의 피해·범위·타격 간격이 올바르지 않다.")
        self.damage = damage
        self.shotgun_damage = shotgun_damage
        self.reach_m = reach_m
        self.half_angle = radians(half_angle_degrees)
        self.dot_limit = cos(self.half_angle)
        self.hit_interval_seconds = hit_interval_seconds
        self.step_distance_m = step_distance_m
        motions = tuple(f"tonfa_{index:02d}" for index in range(1, 7))
        frame = SpriteFrame((0, 0, 1, 1), (0, 0))
        clip = SpriteClip(1 / hit_interval_seconds, (frame,))
        self.combo = ComboPlayback({f"{motion}/{direction}": clip
                                    for motion in motions for direction in SCREEN_DIRECTIONS}, motions=motions)
        self.reset()

    @property
    def active(self):
        return self.combo.active

    @property
    def attack_hand(self):
        return "l" if self.combo.attack_index % 2 else "r"

    @property
    def off_hand(self):
        return "r" if self.attack_hand == "l" else "l"

    def reset(self):
        self.combo.reset()
        self.direction = Vec2(1, 0)

    def request(self, aim):
        selected = aim.normalized(self.direction)
        if not self.active or self.combo.waiting_for_input:
            self.direction = selected
            self.combo.direction = direction_name((selected.x, selected.y))
        return self.combo.request(direction_name((selected.x, selected.y)))

    def update(self, seconds, aim, *, held, overdrive, moved=False, advance=None):
        if moved and self.combo.waiting_for_input and not held:
            self.reset()
        speed = 2 if overdrive else 1
        remaining = seconds * speed
        hits = []
        while remaining > 1e-9:
            if held:
                self.request(aim)
            if not self.active or self.combo.waiting_for_input:
                break
            previous_index = self.combo.attack_index
            start = self.combo.elapsed_seconds
            interval = self.hit_interval_seconds
            consumed = min(remaining, interval - start)
            impact = interval * TONFA_HIT_PHASE
            origin = None
            if advance is not None and start < impact:
                distance = self.step_distance_m * (step_progress((start + consumed) / impact)
                                                    - step_progress(start / impact))
                origin = advance(self.direction, distance)
            if start < impact <= start + consumed:
                offset = seconds - (remaining - (impact - start)) / speed
                hits.append(TonfaStrike(self.direction, self.attack_hand,
                                        self.off_hand if overdrive else None, offset, origin))
            next_direction = aim.normalized(self.direction)
            self.combo.update(consumed, next_direction=direction_name((next_direction.x, next_direction.y)))
            if self.active and self.combo.attack_index != previous_index:
                self.direction = next_direction
            remaining -= consumed
        return hits

    def sector_edge(self, origin, direction, segments=8):
        side = Vec2(-direction.y, direction.x)
        angles = (self.half_angle * (2 * i / segments - 1) for i in range(segments + 1))
        return tuple(origin + (direction * cos(a) + side * sin(a)) * self.reach_m for a in angles)

    def touches(self, origin, direction, point):
        offset = point - origin
        distance = offset.length
        return distance <= self.reach_m and (distance < 1e-9
            or (offset.x * direction.x + offset.y * direction.y) >= distance * self.dot_limit)
