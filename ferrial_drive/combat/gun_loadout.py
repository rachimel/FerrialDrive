"""기관단총·샷건 무장 설정의 해석·검증과 샷건 발사 계획. 상태·렌더러·입력을 갖지 않는다."""

from dataclasses import dataclass, replace
from math import isfinite

from ferrial_drive.combat.ranged_combat import ShotPattern


@dataclass(frozen=True)
class GunSettings:
    """기관단총의 에너지 단계별 피해·Overdrive 폭발·명중 카메라 수치."""
    damage_by_energy_level: tuple
    overdrive_damage: int
    explosion_radius_m: float
    explosion_damage: int
    hit_camera_pixels: float
    overdrive_hit_camera_pixels: float

    @classmethod
    def from_config(cls, weapons):
        damage = tuple(weapons.get("damage_by_energy_level", (15, 20, 25)))
        overdrive_damage = weapons.get("overdrive_damage", 25)
        if len(damage) != 3 or any(type(v) is not int or v <= 0 for v in (*damage, overdrive_damage)):
            raise ValueError("기관단총 피해량은 레벨별 3개와 Overdrive의 양수 정수다.")
        explosion = weapons.get("overdrive_explosion", {})
        radius, explosion_damage = explosion.get("radius_m", 3), explosion.get("damage", 13)
        if (not isfinite(radius) or radius <= 0
                or type(explosion_damage) is not int or explosion_damage <= 0):
            raise ValueError("Overdrive 폭발은 양수 미터 반경·정수 피해가 필요하다.")
        effects = weapons.get("effects", {})
        hit, overdrive_hit = effects.get("hit_camera_pixels", 6), effects.get("overdrive_hit_camera_pixels", 8)
        if not all(isfinite(v) and v >= 0 for v in (hit, overdrive_hit)):
            raise ValueError("기관단총 카메라 피드백은 0 이상의 유한한 픽셀 값이다.")
        return cls(damage, overdrive_damage, radius, explosion_damage, hit, overdrive_hit)

    def damage(self, energy_level, overdrive):
        return self.overdrive_damage if overdrive else self.damage_by_energy_level[energy_level - 1]


@dataclass(frozen=True)
class ShotgunFirePlan:
    """한 프레임의 샷건 사격 방식. 입력·탄약 상태와 무관하게 설정과 표시 상태로 결정된다."""
    mode: str
    pattern: ShotPattern
    rate: float
    damage: int
    max_shots: int | None
    penetration_count: int
    panning: bool


@dataclass(frozen=True)
class ShotgunSettings:
    config: dict
    patterns: dict
    damage: tuple

    @classmethod
    def from_config(cls, shotgun):
        patterns = {mode: ShotPattern(**shotgun[mode]) for mode in ("hip", "pan")}
        patterns["overdrive"] = replace(patterns["pan"],
            range_m=shotgun.get("overdrive_range_m", patterns["hip"].range_m * 1.2))
        by_level = {
            mode: tuple(replace(pattern, pellet_count=count)
                        for count in shotgun.get("pellet_count_by_energy_level", (pattern.pellet_count,) * 3))
            for mode, pattern in patterns.items()
        }
        damage = tuple(shotgun.get("damage_by_energy_level", (shotgun.get("damage_per_pellet", 11),) * 3))
        if (len(damage) != 3 or any(type(value) is not int or value <= 0 for value in damage)
                or any(len(levels) != 3 for levels in by_level.values())):
            raise ValueError("샷건 피해와 펠릿은 에너지 1~3레벨 수치가 필요하다.")
        return cls(shotgun, by_level, damage)

    def combat_config(self, gun_config):
        """기관단총 기본 탄도 설정에 샷건 탄창·간격·장전 지연을 덮어쓴다."""
        shotgun = self.config
        return replace(gun_config, magazine_rounds=shotgun["magazine_rounds"],
                       shot_interval_seconds=shotgun["hip_interval_seconds"],
                       ammo_recovery_delay_seconds=shotgun["reload_delay_seconds"])

    def fire_plan(self, energy_level, *, aiming, overdrive):
        """조준·Overdrive면 연사(pan), 아니면 단발(hip)이다. Overdrive는 1.5배 연사와 관통을 더한다."""
        shotgun = self.config
        panning = aiming or overdrive
        mode = "overdrive" if overdrive else "pan" if panning else "hip"
        level = energy_level - 1
        rate = shotgun["hip_interval_seconds"] / shotgun["pan_interval_seconds"] if panning else 1
        return ShotgunFirePlan(mode, self.patterns[mode][level], rate * (1.5 if overdrive else 1),
                               self.damage[level], None if panning else 1,
                               shotgun.get("overdrive_penetration_count", 1) if overdrive else 0, panning)
