"""서로 다른 표본 속도의 독립 파츠 후보를 복사 없이 하나의 카탈로그로 연결한다."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import sys
import zlib

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def validate(source, output, *, workers=4):
    from PIL import Image
    from ferrial_drive.rendering.motion_vectors import load_clip
    source, output = Path(source).resolve(), Path(output).resolve()
    if type(workers) is not int or not 1 <= workers <= 8:
        raise ValueError("파일 검사 작업 수는 1~8이어야 한다.")
    if output.exists():
        raise FileExistsError(output)
    catalog = json.loads(source.read_text(encoding="utf-8"))
    if catalog.get("type") != "independent_part_motion" or catalog.get("version") != 1:
        raise ValueError("독립 파츠 카탈로그 v1이 필요하다.")
    for path, digest in catalog["source_sha256"].items():
        if hashlib.sha256((ROOT / path).read_bytes()).hexdigest() != digest:
            raise ValueError("렌더 이후 제작 입력이 변경됐다: " + path)
    def validate_record(item):
        name, record = item
        counts = {"clips": 0, "part_clips": 0, "frames": 0, "pairs": 0, "maximum_pairs_per_clip": 0}
        if set(record["parts"]) != set(catalog["parts"]):
            raise ValueError("클립마다 같은 파츠가 필요하다.")
        for spec in record["parts"].values():
            path = (source.parent / spec["clip"]).resolve()
            if not path.is_relative_to(source.parent):
                raise ValueError("후보 폴더 밖의 파츠 참조다.")
            cache = {}

            def read_image(path):
                if path not in cache:
                    with Image.open(path) as image:
                        if image.mode != "RGBA":
                            raise ValueError("색상은 RGBA여야 한다.")
                        cache[path] = (*image.size, image.tobytes())
                return cache[path]

            motion = load_clip(path, read_image)
            width, height = spec["crop"][2:]
            if (len(motion.pairs) != len(spec["frames"]) - 1 or len(record["anchors"]) != len(spec["frames"])
                    or (motion.pairs[0].width, motion.pairs[0].height) != (width, height)
                    or abs(len(motion.pairs) * motion.pairs[0].duration_seconds - record["duration_seconds"]) > .000001
                    or abs(motion.pairs[0].duration_seconds - 1 / record["fps"]) > .000001):
                raise ValueError("원본 길이·표본 수·크롭 규격이 맞지 않는다: " + name)
            for frame in spec["frames"]:
                color = read_image(path.parent / frame["color"])
                with Image.open(path.parent / frame["energy"]) as energy:
                    if energy.mode != "RGBA" or energy.size != (width, height) or energy.tobytes()[3::4] != color[2][3::4]:
                        raise ValueError("색상/에너지 크기·알파가 다르다: " + name)
                if len(zlib.decompress((path.parent / frame["depth"]).read_bytes())) != width * height * 4:
                    raise ValueError("깊이 바이트 수가 다르다: " + name)
            counts["part_clips"] += 1
            counts["frames"] += len(spec["frames"])
            counts["pairs"] += len(motion.pairs)
            counts["maximum_pairs_per_clip"] = max(counts["maximum_pairs_per_clip"], len(motion.pairs))
        counts["clips"] += 1
        print(json.dumps({"validated": name}), flush=True)
        return counts

    counts = {"clips": 0, "part_clips": 0, "frames": 0, "pairs": 0, "maximum_pairs_per_clip": 0}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for row in pool.map(validate_record, catalog["clips"].items()):
            for key, value in row.items():
                counts[key] = max(counts[key], value) if key == "maximum_pairs_per_clip" else counts[key] + value
    report = {"success": True, **counts, "workers": workers, "source_hashes": len(catalog["source_sha256"]),
              "scope": "existing MotionClip loader, input hashes, duration, color/energy alpha, depth bytes; no GPU integration"}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def combine(sources, output):
    from automate.unreal.part_render import SUPPORTED_SAMPLE_FPS

    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError(output)
    combined = None
    members = []
    for source in sources:
        source = Path(source).resolve()
        if not source.is_relative_to(output.parent) or source == output:
            raise ValueError("통합 카탈로그 폴더 아래의 완성 후보가 필요하다.")
        member = json.loads(source.read_text(encoding="utf-8"))
        if member.get("type") != "independent_part_motion" or member.get("version") != 1 or not member.get("clips"):
            raise ValueError("완성된 독립 파츠 카탈로그 v1이 필요하다.")
        if combined is None:
            combined = {key: value for key, value in member.items() if key not in ("fps", "clips", "ownership", "source_sha256")}
            combined.update(clips={}, ownership={}, source_sha256={})
        for key in ("size", "pivot", "pixel_scale", "parts", "decoder", "depth_units", "depth_encoding"):
            if combined[key] != member[key]:
                raise ValueError("후보의 출력 규격이 다르다: " + key)
        for path, digest in member["source_sha256"].items():
            if path in combined["source_sha256"] and combined["source_sha256"][path] != digest:
                raise ValueError("후보마다 원본 해시가 다르다: " + path)
            combined["source_sha256"][path] = digest
        for name, ownership in member["ownership"].items():
            if name in combined["ownership"] and combined["ownership"][name] != ownership:
                raise ValueError("같은 동작의 파츠 추종 공간이 다르다: " + name)
            combined["ownership"][name] = ownership
        for name, clip in member["clips"].items():
            if name in combined["clips"]:
                raise ValueError("중복 동작·방향: " + name)
            clip["fps"] = clip.get("fps", member.get("fps"))
            if type(clip["fps"]) is not int or clip["fps"] not in SUPPORTED_SAMPLE_FPS:
                raise ValueError("클립마다 검증된 표본 속도가 필요하다.")
            for spec in clip["parts"].values():
                path = (source.parent / spec["clip"]).resolve()
                if not path.is_relative_to(source.parent) or not path.is_file():
                    raise ValueError("후보 내부의 파츠 clip.json이 필요하다.")
                spec["clip"] = path.relative_to(output.parent).as_posix()
            combined["clips"][name] = clip
        members.append(source.relative_to(output.parent).as_posix())
    if combined is None:
        raise ValueError("통합할 후보가 필요하다.")
    combined.update(members=members, composition="per_part_interpolation_then_per_pixel_depth",
                    game_assets_replaced=False)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(combined, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"catalog": str(output), "clips": len(combined["clips"]), "parts": len(combined["parts"]),
            "sample_rates": sorted({clip["fps"] for clip in combined["clips"].values()})}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--sources", type=Path, nargs="+")
    mode.add_argument("--validate", type=Path)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(validate(args.validate, args.output, workers=args.workers) if args.validate else combine(args.sources, args.output), ensure_ascii=False))
