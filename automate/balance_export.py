"""밸런스 CSV의 수치를 배포용 설정 JSON에 반영한다. JSON의 서식은 유지한다."""

import argparse
import csv
import json
from json.decoder import WHITESPACE, scanstring
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ferrial_drive.combat.balance_csv import DEFAULT_BALANCE_CSV, load_combat_balance_csv  # noqa: E402


DEFAULT_CONFIG = ROOT / "samples/sword_movement/movement_config.json"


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


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=DEFAULT_BALANCE_CSV)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--check", action="store_true", help="파일을 쓰지 않고 차이가 있으면 실패한다.")
    args = parser.parse_args(arguments)
    try:
        text = args.config.read_bytes().decode("utf-8")
        updated, changes = apply_balance(text, load_combat_balance_csv(args.csv))
    except (OSError, UnicodeError, ValueError, csv.Error) as error:
        parser.error(str(error))
    for path, before, after in changes:
        print(f"{'.'.join(map(str, path))}: {before} -> {number_text(after)}")
    if not changes:
        print("CSV와 JSON의 밸런스 수치가 같다.")
    elif args.check:
        print(f"반영하지 않은 수치 {len(changes)}개")
        return 1
    else:
        args.config.write_bytes(updated.encode("utf-8"))
        print(f"{len(changes)}개 반영: {args.config}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
