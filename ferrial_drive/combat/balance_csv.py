"""개발에서 설정 JSON 위에 덮어쓰는 밸런스 CSV 입력. 배포본은 CSV 없이 JSON을 쓴다."""

import csv
from math import isfinite
from pathlib import Path


DEFAULT_BALANCE_CSV = Path(__file__).resolve().parents[2] / "combat_balance.csv"


# 런타임 설정 경로와 CSV에서 허용하는 수치형을 명시한다.
BALANCE_FIELDS = {
    "sword.damage_lv1": (("combat", "damage_by_energy_level", 0), int),
    "sword.damage_lv2": (("combat", "damage_by_energy_level", 1), int),
    "sword.damage_lv3": (("combat", "damage_by_energy_level", 2), int),
    "sword.overdrive_damage": (("overdrive", "sword_damage"), int),
    "sword.attack_speed_multiplier": (("combat", "playback_speed"), float),
    "smg.damage_lv1": (("weapons", "damage_by_energy_level", 0), int),
    "smg.damage_lv2": (("weapons", "damage_by_energy_level", 1), int),
    "smg.damage_lv3": (("weapons", "damage_by_energy_level", 2), int),
    "smg.overdrive_damage": (("weapons", "overdrive_damage"), int),
    "smg.shot_interval_seconds": (("weapons", "gun", "shot_interval_seconds"), float),
    "smg.range_m": (("weapons", "range_m"), float),
    "smg.overdrive_explosion_damage": (("weapons", "overdrive_explosion", "damage"), int),
    "smg.overdrive_explosion_radius_m": (("weapons", "overdrive_explosion", "radius_m"), float),
    "shotgun.damage_per_pellet": (("shotgun", "damage_by_energy_level", 0), int),
    "shotgun.magazine_rounds": (("shotgun", "magazine_rounds"), int),
    "shotgun.hip_interval_seconds": (("shotgun", "hip_interval_seconds"), float),
    "shotgun.pan_interval_seconds": (("shotgun", "pan_interval_seconds"), float),
    "shotgun.reload_delay_seconds": (("shotgun", "reload_delay_seconds"), float),
    "shotgun.reload_interval_seconds": (("shotgun", "reload_interval_seconds"), float),
    "shotgun.hip_range_m": (("shotgun", "hip", "range_m"), float),
    "shotgun.pan_range_m": (("shotgun", "pan", "range_m"), float),
    "shotgun.overdrive_range_m": (("shotgun", "overdrive_range_m"), float),
    "shotgun.overdrive_penetration_count": (("shotgun", "overdrive_penetration_count"), int),
    "tonfa.damage": (("tonfa", "damage"), int),
    "tonfa.shotgun_damage": (("tonfa", "shotgun_damage"), int),
    "tonfa.reach_m": (("tonfa", "reach_m"), float),
    "tonfa.half_angle_degrees": (("tonfa", "half_angle_degrees"), float),
    "tonfa.hit_interval_seconds": (("tonfa", "hit_interval_seconds"), float),
    "counter.cooldown_seconds": (("swap_actions", "counter_cooldown_seconds"), float),
    "missile.cooldown_seconds": (("swap_actions", "missile_cooldown_seconds"), float),
    "missile.damage": (("swap_actions", "missile_damage"), int),
    "missile.overdrive_damage": (("swap_actions", "missile_overdrive_damage"), int),
    "missile.range_m": (("swap_actions", "missile_range_m"), float),
    "missile.blast_radius_m": (("swap_actions", "missile_blast_radius_m"), float),
}

for name in ("capacity", "duration_seconds", "recovery_immunity_seconds", "decay_delay_seconds",
             "decay_per_second", "pdw_impact", "shotgun_pellet_impact", "missile_impact"):
    BALANCE_FIELDS[f"break.{name}"] = (("enemy_break", name), float)

for name in ("reduction_ratio", "energy_cost_per_damage", "limit_lv1", "limit_lv2", "limit_lv3",
             "break_threshold"):
    BALANCE_FIELDS[f"guard.{name}"] = (("guard", name), float)

for level in range(3):
    BALANCE_FIELDS[f"missile.damage_lv{level + 1}"] = (("swap_actions", "missile_damage_by_energy_level", level), int)
    BALANCE_FIELDS[f"shotgun.damage_lv{level + 1}"] = (("shotgun", "damage_by_energy_level", level), int)
    BALANCE_FIELDS[f"shotgun.pellets_lv{level + 1}"] = (("shotgun", "pellet_count_by_energy_level", level), int)

for index, name in enumerate(("sword_ultimate", "rail_ultimate")):
    prefix = ("ultimates", index)
    BALANCE_FIELDS[f"{name}.cooldown_seconds"] = (prefix + ("cooldown_seconds",), float)
    for field, number_type in (("energy_cost", float), ("base_chance", float), ("kill_bonus", float),
                               ("pity_step", float), ("guaranteed_after_failures", int)):
        BALANCE_FIELDS[f"{name}.{field}"] = (prefix + ("growth", field), number_type)
    for level in range(3):
        for field, number_type in (("range_m", float), ("radius_m", float), ("hit_count", int), ("damage_per_hit", int)):
            BALANCE_FIELDS[f"{name}.lv{level + 1}.{field}"] = (prefix + ("levels", level, field), number_type)
        if index == 0:
            BALANCE_FIELDS[f"{name}.lv{level + 1}.travel_m"] = (prefix + ("levels", level, "travel_m"), float)
            BALANCE_FIELDS[f"{name}.lv{level + 1}.damage_total"] = (prefix + ("levels", level, "damage_total"), int)
    if index == 0:
        BALANCE_FIELDS[f"{name}.impact_delay_seconds"] = (prefix + ("timing", "impact_delay_seconds"), float)
        BALANCE_FIELDS[f"{name}.impact_seconds"] = (prefix + ("timing", "impact_seconds"), float)
        BALANCE_FIELDS[f"{name}.hit_effect_sweep_seconds"] = (prefix + ("timing", "hit_effect_sweep_seconds"), float)
        BALANCE_FIELDS[f"{name}.overdrive.damage_total"] = (prefix + ("overdrive_damage_total",), int)
        BALANCE_FIELDS[f"{name}.overdrive.hit_count"] = (prefix + ("overdrive_hit_count",), int)
        for field in ("damage_multiplier", "hit_count_multiplier", "range_multiplier"):
            BALANCE_FIELDS[f"{name}.overdrive.{field}"] = (prefix + (f"overdrive_{field}",), float)


def load_default_balance():
    """기본 시트가 있으면 덮어쓸 수치를, 없으면(배포본) None을 반환한다."""
    return load_combat_balance_csv(DEFAULT_BALANCE_CSV) if DEFAULT_BALANCE_CSV.is_file() else None


def load_combat_balance_csv(path):
    """수정할 설정 경로와 수치를 반환한다. 행을 생략하면 기존 설정을 쓴다."""
    path = Path(path)
    overrides = {}
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source, strict=True)
        if reader.fieldnames != ["key", "value", "description"]:
            raise ValueError(f"{path}: CSV 열은 key, value, description 순서여야 한다.")
        for row in reader:
            location = f"{path}:{reader.line_num}"
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"{location}: CSV 열 개수가 올바르지 않다.")
            key = row["key"].strip()
            if key not in BALANCE_FIELDS:
                raise ValueError(f"{location}: 지원하는 밸런스 키가 아니다. {key!r}")
            config_path, number_type = BALANCE_FIELDS[key]
            if config_path in overrides:
                raise ValueError(f"{location}: 중복된 밸런스 키다. {key!r}")
            try:
                value = number_type(row["value"])
            except ValueError as error:
                raise ValueError(f"{location}: {key!r}에 수치가 필요하다.") from error
            allows_zero = key.endswith((".base_chance", ".kill_bonus", ".pity_step", ".damage_per_hit", ".damage_total",
                                        ".overdrive_penetration_count", ".impact_delay_seconds", ".hit_effect_sweep_seconds"))
            if key.startswith("break."):
                allows_zero = key not in ("break.capacity", "break.duration_seconds")
            if value < 0 or (value == 0 and not allows_zero) or (number_type is float and not isfinite(value)):
                raise ValueError(f"{location}: {key!r}에 허용 범위의 유한한 수치가 필요하다.")
            overrides[config_path] = value
    return overrides
