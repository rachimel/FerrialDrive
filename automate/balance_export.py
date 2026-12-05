"""밸런스 CSV의 수치를 배포용 설정 JSON과 교전 JSON에 반영한다. JSON의 서식은 유지한다."""

import argparse
import csv
import json
from json.decoder import WHITESPACE, scanstring
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ferrial_drive.combat.balance_csv import (DEFAULT_BALANCE_CSV, load_combat_balance_csv,  # noqa: E402
                                              split_encounter_overrides)


DEFAULT_CONFIG = ROOT / "samples/sword_movement/movement_config.json"
# 적 프로필·역할 키(enemy.*, enemy_role.*)를 반영할 교전 JSON. 프로필이 있는 파일에만 적용한다.
DEFAULT_ENCOUNTERS = (
    ROOT / "game/training_encounter.json",
    ROOT / "samples/combat_test_v1_5/encounter.json",
    ROOT / "samples/enemy_roles/encounter.json",
)


def value_spans(text):
    """JSON 문서의 각 수치·문자열 경로가 차지하는 문자 범위를 반환한다."""
    decoder = json.JSONDecoder()
    spans = {}

    def skip(index):
        return WHITESPACE.match(text, index).end()

    def walk(index, path):
        index = skip(index)
        opener = text[index]
        if opener not in "{[":
            _, end = decoder.raw_decode(text, index)
            spans[path] = (index, end)
            return end
        closer = "}" if opener == "{" else "]"
        index = skip(index + 1)
        position = 0
        while text[index] != closer:
            key = position
            if opener == "{":
                key, index = scanstring(text, index + 1)
                index = skip(index) + 1  # 콜론
            index = skip(walk(index, path + (key,)))
            if text[index] == ",":
                index = skip(index + 1)
            position += 1
        return index + 1

    walk(1 if text.startswith("﻿") else 0, ())
    return spans


def number_text(value):
    return str(int(value)) if value == int(value) else repr(value)


def apply_balance(text, overrides):
    """달라진 수치만 바꾼 JSON 문자열과 (경로, 이전 값, 새 값) 목록을 반환한다."""
    config = json.loads(text.removeprefix("﻿"))
    spans = value_spans(text)
    changes = []
    for path, value in overrides.items():
        if path not in spans:
            raise ValueError(f"설정 JSON에 없는 밸런스 경로다. {path}")
        # 실행 중 덮어쓰기는 이 경우 damage_total을 제거한다. 값 교체만으로는 같은 결과가 되지 않는다.
        total_path = (*path[:-1], "damage_total")
        if path[-1] == "damage_per_hit" and total_path in spans and total_path not in overrides:
            raise ValueError(f"damage_per_hit을 반영하려면 damage_total을 함께 지정한다. {path}")
        node = config
        for key in path:
            node = node[key]
        if node != value:
            changes.append((path, node, value))
    for start, end, value in sorted(((*spans[path], value) for path, _, value in changes), reverse=True):
        text = text[:start] + number_text(value) + text[end:]
    return text, changes


def encounter_overrides_for(text, overrides):
    """이 교전 JSON에 프로필·역할 구역이 있는 덮어쓰기만 고른다. 구역은 있는데 항목이 없으면 실패한다."""
    config = json.loads(text.removeprefix("﻿"))
    chosen = {}
    for path, value in overrides.items():
        section, name, field = path
        node = config.get(section, {}).get(name)
        if node is None:
            continue
        if field not in node:
            raise ValueError(f"교전 JSON의 {section}.{name}에 {field} 항목이 없다. 먼저 JSON에 추가한다.")
        chosen[path] = value
    return chosen


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=DEFAULT_BALANCE_CSV)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--encounter", type=Path, action="append",
                        help="적 수치를 반영할 교전 JSON. 생략하면 기본 교전 JSON 목록을 쓴다.")
    parser.add_argument("--check", action="store_true", help="파일을 쓰지 않고 차이가 있으면 실패한다.")
    args = parser.parse_args(arguments)
    encounters = args.encounter or [path for path in DEFAULT_ENCOUNTERS if path.is_file()]
    try:
        movement, enemy = split_encounter_overrides(load_combat_balance_csv(args.csv))
        documents = [(args.config, movement)]
        used = set()
        for path in encounters:
            chosen = encounter_overrides_for(path.read_bytes().decode("utf-8"), enemy)
            used.update(chosen)
            documents.append((path, chosen))
        unused = set(enemy) - used
        if unused:
            raise ValueError("어느 교전 JSON에도 없는 적 밸런스 키다. "
                             + ", ".join(".".join(map(str, path)) for path in sorted(unused)))
        results = []
        for path, overrides in documents:
            updated, changes = apply_balance(path.read_bytes().decode("utf-8"), overrides)
            results.append((path, updated, changes))
    except (OSError, UnicodeError, ValueError, csv.Error) as error:
        parser.error(str(error))
    total = 0
    for path, updated, changes in results:
        for key, before, after in changes:
            print(f"{path.name}: {'.'.join(map(str, key))}: {before} -> {number_text(after)}")
        total += len(changes)
    if not total:
        print("CSV와 JSON의 밸런스 수치가 같다.")
    elif args.check:
        print(f"반영하지 않은 수치 {total}개")
        return 1
    else:
        for path, updated, changes in results:
            if changes:
                path.write_bytes(updated.encode("utf-8"))
                print(f"{len(changes)}개 반영: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
