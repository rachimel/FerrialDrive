"""이전 판과 새 판의 병합 이미지를 비교해 허용 구역 밖의 변화를 보고한다.

python Tools/adv_background/check_region_diff.py 이전.png 새판.png --allow x0,y0,x1,y1 [--allow ...]
       [--threshold 3] [--max-outside-ratio 0] [--map 차이지도.png] [--report 결과.json]

국소 수정이 지정 구역만 바꿨는지 확인한다. 구역 밖 변화 화소 비율이 --max-outside-ratio를 넘으면 종료 코드 1이다.
화소 변화는 RGB 채널 차이의 최댓값이 threshold를 넘는 곳이다.
"""
import argparse
import json
from pathlib import Path
import sys

import numpy as np
from PIL import Image


def parse_box(text):
    values = [int(v) for v in text.split(",")]
    if len(values) != 4 or values[0] >= values[2] or values[1] >= values[3]:
        raise argparse.ArgumentTypeError(f"x0,y0,x1,y1 형식이 아니다: {text}")
    return tuple(values)


def region_diff(before, after, boxes, threshold=3):
    a = np.asarray(Image.open(before).convert("RGB")).astype(int)
    b = np.asarray(Image.open(after).convert("RGB")).astype(int)
    if a.shape != b.shape:
        raise ValueError(f"크기가 다르다: {a.shape[1::-1]} / {b.shape[1::-1]}")
    changed = np.abs(a - b).max(axis=-1) > threshold
    allowed = np.zeros(changed.shape, bool)
    for x0, y0, x1, y1 in boxes:
        allowed[max(y0, 0):y1, max(x0, 0):x1] = True
    outside = changed & ~allowed
    total = changed.size
    report = {
        "size": [int(changed.shape[1]), int(changed.shape[0])], "threshold": threshold,
        "allow": [list(box) for box in boxes],
        "changed_pixels": int(changed.sum()), "changed_ratio": round(float(changed.sum()) / total, 6),
        "outside_pixels": int(outside.sum()), "outside_ratio": round(float(outside.sum()) / total, 6),
    }
    if outside.any():
        ys, xs = np.nonzero(outside)
        report["outside_bbox"] = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]
    return report, changed, allowed


def save_map(path, changed, allowed):
    """구역 안 변화는 초록, 구역 밖 변화는 빨강, 허용 구역은 옅은 파랑."""
    image = np.full(changed.shape + (3,), 24, np.uint8)
    image[allowed] = (24, 40, 72)
    image[changed & allowed] = (60, 220, 90)
    image[changed & ~allowed] = (255, 50, 50)
    Image.fromarray(image).save(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--allow", type=parse_box, action="append", default=[], help="허용 구역 x0,y0,x1,y1(출력 화소)")
    parser.add_argument("--threshold", type=int, default=3)
    parser.add_argument("--max-outside-ratio", type=float, default=0.0)
    parser.add_argument("--map", type=Path, help="차이 지도 PNG 경로")
    parser.add_argument("--report", type=Path, help="결과 JSON 경로")
    args = parser.parse_args()
    report, changed, allowed = region_diff(args.before, args.after, args.allow, args.threshold)
    report["pass"] = report["outside_ratio"] <= args.max_outside_ratio
    if args.map:
        save_map(args.map, changed, allowed)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.report:
        args.report.write_text(text, encoding="utf-8")
    print(text)
    sys.exit(0 if report["pass"] else 1)


if __name__ == "__main__":
    main()
