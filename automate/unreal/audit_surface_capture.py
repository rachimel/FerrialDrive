"""같은 프레임의 베이크 컬러와 분리 표면 데이터의 중복량을 센다."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import sys
from time import monotonic, sleep


def read_exr(path):
    import OpenEXR

    with OpenEXR.File(str(path)) as image:
        return next(iter(image.channels().values())).pixels


def albedo_sample(rgb):
    import numpy as np

    linear = np.clip(rgb, 0, 1)
    return np.where(linear <= .0031308, linear * 12.92, 1.055 * np.power(linear, 1 / 2.4) - .055)


def audit_part(source, meta, part, excluded_motions):
    from PIL import Image
    import numpy as np

    path = source / part / "forward"
    pbr = meta.get("surface_mode") == "pbr"
    caches = {name: set() for name in ("lit", "albedo", "normal", "paired")}
    counts = dict(samples=0, lit_duplicates=0, albedo_duplicates=0, normal_duplicates=0,
                  paired_duplicates=0, additional_paired_duplicates=0)
    if pbr:
        from automate.unreal.motion_vector_capture import MATERIAL_BUFFER_PASSES
        caches["pbr"] = set()
        counts["pbr_duplicates"] = 0
    sharing = meta.get("capture_sharing", {}).get(part)
    for segment in meta["segments"]:
        if segment["name"] in excluded_motions:
            continue
        direction = segment["direction"]
        for i in range(segment["start"], segment["start"] + segment["count"]):
            index = sharing["samples"][i][0] if sharing else i
            name = f"{index:04d}"
            with Image.open(path / "FinalImage" / (name + ".png")) as image:
                rgba = image.convert("RGBA")
                bounds = rgba.getbbox()
                if bounds is None:
                    raise ValueError(f"빈 파츠 이미지: {part} {name}")
                lit = np.array(rgba.crop(bounds))
            x, y, right, bottom = bounds
            mask = lit[..., 3] > 0
            lit[~mask] = 0
            alpha = lit[..., 3].tobytes()
            color = read_exr(path / "FinalImageBaseColor" / (name + ".exr"))[y:bottom, x:right, :3]
            normal = read_exr(path / "FinalImageWorldNormal" / (name + ".exr"))[y:bottom, x:right, :3]
            if not np.isfinite(color[mask]).all() or not np.isfinite(normal[mask]).all():
                raise ValueError(f"비정상 표면 값: {part} {name}")
            shade = np.rint(albedo_sample(color[mask]) * 255).astype(np.uint8).tobytes()
            normals = np.rint(np.clip(normal[mask], 0, 1) * 255).astype(np.uint8).tobytes()
            keys = {"lit": lit.tobytes(), "albedo": shade + alpha, "normal": normals + alpha,
                    "paired": shade + normals + alpha}
            if pbr:
                attributes = [read_exr(path / ("FinalImage" + field) / (name + ".exr"))[y:bottom, x:right, 0][mask]
                              for field in MATERIAL_BUFFER_PASSES]
                if not all(np.isfinite(channel).all() for channel in attributes):
                    raise ValueError(f"비정상 PBR 재질 값: {part} {name}")
                packed = np.rint(np.clip(np.stack(attributes), 0, 1) * 255).astype(np.uint8).tobytes()
                keys["pbr"] = keys["paired"] + packed
            counts["samples"] += 1
            hits = {}
            for kind, pixels in keys.items():
                # 피봇을 따로 보관할 수 있으므로 같은 알파 경계 원점에 정렬한다.
                key = direction, lit.shape, sha256(pixels).digest()
                hits[kind] = key in caches[kind]
                counts[kind + "_duplicates"] += int(hits[kind])
                caches[kind].add(key)
            counts["additional_paired_duplicates"] += int(hits["paired"] and not hits["lit"])
    return counts


def audit(source, output, *, wait_seconds=0, workers=3, replacements=(), resume=None, excluded_motions=()):
    from automate.unreal.part_render_capture import capture_job_complete

    meta = json.loads((source / "provenance.json").read_text(encoding="utf-8"))
    planned = [job for job in meta["jobs"] if job["pass"] == "forward"]
    if meta.get("surface_mode") not in ("audit", "pbr") or len(planned) != len(meta["parts"]):
        raise ValueError("독립적인 audit 또는 PBR 표면 캡처가 필요하다.")
    excluded = set(excluded_motions)
    selected = [segment for segment in meta["segments"] if segment["name"] not in excluded]
    sample_count = sum(segment["count"] for segment in selected)
    sources = dict.fromkeys(meta["parts"], source)
    for replacement in replacements:
        status = json.loads((replacement / "status.json").read_text(encoding="utf-8"))
        retry = json.loads((replacement / "provenance.json").read_text(encoding="utf-8"))
        if not status["success"] or any(retry[key] != meta[key] for key in
                                      ("surface_mode", "fps", "size", "camera", "segments", "source_sha256")):
            raise ValueError("같은 원본·시각·촬영 조건으로 완료된 재출력이 필요하다.")
        for part in retry["parts"]:
            if part not in sources or sources[part] != source:
                raise ValueError("재출력한 파츠가 원본에 없거나 중복됐다: " + part)
            sources[part] = replacement
    deadline = monotonic() + wait_seconds
    counts = {}
    if resume:
        previous = json.loads(resume.read_text(encoding="utf-8"))
        if (previous["source"] != str(source) or previous["fps"] != meta["fps"]
                or set(previous.get("excluded_motions", [])) != excluded):
            raise ValueError("같은 원본 캡처의 검사 결과가 필요하다.")
        counts = {part: row for part, row in previous["parts"].items()
                  if sources.get(part) == source and row["samples"] == sample_count}
    jobs = [job for job in planned if job["part"] not in counts]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending = {}
        while True:
            for job in tuple(jobs):
                part = job["part"]
                root = sources[part]
                if capture_job_complete(root / job["name"], job):
                    pending[part] = pool.submit(audit_part, root, meta, part, excluded)
                    jobs.remove(job)
            for part, task in tuple(pending.items()):
                if task.done():
                    counts[part] = task.result()
                    pending.pop(part)
                    print(part, counts[part], flush=True)
            result = {
                "source": str(source), "replacement_sources": {part: str(path) for part, path in sources.items()
                                                                if path != source},
                "fps": meta["fps"], "parts": counts,
                "sampled_motion_directions": len(selected), "all_parts": len(meta["parts"]),
                "excluded_motions": sorted(excluded), "surface_mode": meta["surface_mode"],
                "complete": len(counts) == len(meta["parts"]),
                "totals": {field: sum(row[field] for row in counts.values())
                           for field in next(iter(counts.values()), {})},
            }
            temporary = output.with_suffix(".tmp")
            temporary.write_text(json.dumps(result, indent=2), encoding="utf-8")
            temporary.replace(output)
            if not pending and (not jobs or monotonic() >= deadline):
                break
            sleep(3)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--wait-seconds", type=float, default=0)
    parser.add_argument("--replace-part", type=Path, action="append", default=[])
    parser.add_argument("--resume", type=Path)
    parser.add_argument("--exclude-motion", action="append", default=[])
    args = parser.parse_args()
    print(audit(args.source.resolve(), args.output.resolve(), wait_seconds=args.wait_seconds,
                replacements=[path.resolve() for path in args.replace_part], resume=args.resume,
                excluded_motions=args.exclude_motion)["totals"])


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    main()
