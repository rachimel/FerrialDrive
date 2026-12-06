"""개발에서 설정 JSON 위에 덮어쓰는 밸런스 CSV 입력. 배포본은 CSV 없이 JSON을 쓴다."""

import csv
from math import isfinite
from pathlib import Path
import re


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
             "break_threshold", "restore_seconds"):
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


# 교전 JSON의 적 프로필·역할 수치. 키는 enemy.<프로필>.<항목>, enemy_role.<역할>.<항목>이며
# 설정 경로는 ("encounter", "profiles"|"roles", 이름, 항목)이다. 해당 프로필이 있는 교전 JSON에만 적용한다.
ENEMY_PROFILE_FIELDS = {
    "health": int, "radius_m": float, "speed_mps": float, "melee_reach_m": float, "melee_damage": int,
    "preferred_range_m": float, "fire_range_m": float, "shot_damage": int, "projectile_speed_mps": float,
    "projectile_range_m": float, "windup_seconds": float, "active_seconds": float, "recovery_seconds": float,
    "melee_windup_seconds": float, "cue_lead_seconds": float, "strike_seconds": float, "burst_count": int,
    "lunge_range_m": float, "lunge_speed_mps": float, "spacing_m": float,
    "hit_radius_pixels": float,
}
ENEMY_ZERO_FIELDS = {"melee_windup_seconds", "cue_lead_seconds", "strike_seconds", "lunge_range_m", "lunge_speed_mps",
                     "spacing_m"}
ENEMY_ROLE_FIELDS = {
    "assault": {"slot_radius_m": float, "max_turn_degrees": float, "inward_step_m": float},
    "guardian": {"radius_m": float, "ranged_damage_multiplier": float},
    "buffer": {"radius_m": float, "speed_multiplier": float, "windup_multiplier": float, "recovery_multiplier": float,
               "min_player_distance_m": float},
    "support": {"refresh_seconds": float, "flock_radius_m": float, "rear_offset_m": float,
                "min_player_distance_m": float},
}
ENEMY_ROLE_ZERO_FIELDS = {"ranged_damage_multiplier", "rear_offset_m", "min_player_distance_m", "inward_step_m"}
ENCOUNTER_ROOT = "encounter"
_NAME = re.compile(r"[a-z][a-z0-9_]*")


def balance_field(key):
    """CSV 키의 (설정 경로, 수치형, 0 허용)을 반환한다. 지원하지 않는 키면 None."""
    if key in BALANCE_FIELDS:
        return (*BALANCE_FIELDS[key], None)
    parts = key.split(".")
    if len(parts) == 3 and parts[0] == "enemy" and _NAME.fullmatch(parts[1]) and parts[2] in ENEMY_PROFILE_FIELDS:
        return ((ENCOUNTER_ROOT, "profiles", parts[1], parts[2]), ENEMY_PROFILE_FIELDS[parts[2]],
                parts[2] in ENEMY_ZERO_FIELDS)
    if len(parts) == 3 and parts[0] == "enemy_role" and parts[2] in ENEMY_ROLE_FIELDS.get(parts[1], {}):
        return ((ENCOUNTER_ROOT, "roles", parts[1], parts[2]), ENEMY_ROLE_FIELDS[parts[1]][parts[2]],
                parts[2] in ENEMY_ROLE_ZERO_FIELDS)
    return None


def split_encounter_overrides(overrides):
    """(이동 설정 덮어쓰기, 교전 JSON 덮어쓰기)로 나눈다. 교전 쪽 경로는 "encounter"를 뺀 경로다."""
    movement, encounter = {}, {}
    for path, value in (overrides or {}).items():
        if path[0] == ENCOUNTER_ROOT:
            encounter[path[1:]] = value
        else:
            movement[path] = value
    return movement, encounter


def apply_encounter_overrides(settings, overrides):
    """교전 설정에 있는 프로필·역할에만 수치를 덮어쓰고 적용한 경로를 반환한다."""
    applied = []
    for path, value in overrides.items():
        section, name, field = path
        if section == "profiles" and name not in settings.get("profiles", {}):
            continue
        if section == "roles" and "roles" not in settings:
            continue
        settings.setdefault(section, {}).setdefault(name, {})[field] = value
        applied.append(path)
    return applied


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
            field = balance_field(key)
            if field is None:
                raise ValueError(f"{location}: 지원하는 밸런스 키가 아니다. {key!r}")
            config_path, number_type, enemy_zero = field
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
            if enemy_zero is not None:
                allows_zero = enemy_zero
            if value < 0 or (value == 0 and not allows_zero) or (number_type is float and not isfinite(value)):
                raise ValueError(f"{location}: {key!r}에 허용 범위의 유한한 수치가 필요하다.")
            overrides[config_path] = value
    return overrides
