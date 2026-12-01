"""두 레이어 PSD를 레이어 단위로 대조한다(그룹·이름·혼합·표시·위치·화소, 병합 이미지).

python Tools/adv_background/check_psd_match.py 기준.psd 후보.psd [--report 결과.json]
코어 교체·리팩터링 뒤 같은 결과인지 확인할 때 쓴다. 종료 코드 0은 완전 일치다.
"""
import argparse
import json
from pathlib import Path
import sys

import numpy as np


def layer_records(psd):
    records = []
    for item in psd.descendants():
        if item.is_group():
            continue
        parent = item.parent
        records.append({
            "group": parent.name if parent is not None and parent is not psd else "",
            "name": item.name, "blend": str(item.blend_mode), "visible": bool(item.visible),
            "box": [item.left, item.top, item.width, item.height], "layer": item,
        })
    return records


def compare(base_path, cand_path):
    from psd_tools import PSDImage
    base, cand = PSDImage.open(base_path), PSDImage.open(cand_path)
    a, b = layer_records(base), layer_records(cand)
    result = {"base": str(base_path), "candidate": str(cand_path), "size": [list(base.size), list(cand.size)],
              "layers": [len(a), len(b)], "mismatches": []}
    for index, (x, y) in enumerate(zip(a, b)):
        problems = [key for key in ("group", "name", "blend", "visible", "box") if x[key] != y[key]]
        if not problems and x["box"][2] and x["box"][3]:
            px = np.asarray(x["layer"].topil().convert("RGBA")).astype(int)
            py = np.asarray(y["layer"].topil().convert("RGBA")).astype(int)
            if px.shape != py.shape:
                problems.append("pixels_shape")
            else:
                delta = np.abs(px - py)
                if delta.max():
                    problems.append(f"pixels(max={int(delta.max())}, changed={int((delta.max(axis=-1) > 0).sum())})")
        if problems:
            result["mismatches"].append({"index": index, "group": x["group"], "name": x["name"], "problems": problems})
    merged = np.abs(np.asarray(base.topil().convert("RGBA")).astype(int) - np.asarray(cand.topil().convert("RGBA")).astype(int))
    result["merged_max_diff"] = int(merged.max())
    result["match"] = (base.size == cand.size and len(a) == len(b) and not result["mismatches"]
                       and result["merged_max_diff"] == 0)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("base", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--report", type=Path, help="결과 JSON 경로")
    args = parser.parse_args()
    result = compare(args.base, args.candidate)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.report:
        args.report.write_text(text, encoding="utf-8")
    print(text)
    sys.exit(0 if result["match"] else 1)


if __name__ == "__main__":
    main()
