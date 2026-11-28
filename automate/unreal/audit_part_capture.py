"""완료된 Unreal 캡처의 파츠 공유와 색상 후보를 검사한다."""

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path


def read_surface(part_root, size, index):
    from PIL import Image
    import numpy as np

    def load(label):
        path = part_root / label / "FinalImage" / f"{index:04d}.png"
        with Image.open(path) as image:
            if tuple(image.size) != size:
                raise ValueError(f"네이티브 캡처 크기 불일치: {path}")
            return image.convert("RGBA")

    color, energy = load("forward"), load("energy")
    bounds = color.getbbox()
    if bounds is None or energy.getbbox() != bounds:
        raise ValueError(f"색상·에너지 알파 경계 불일치: {part_root} {index}")
    rgba = np.array(color.crop(bounds))
    mask = np.array(energy.crop(bounds))
    rgba[rgba[..., 3] == 0] = 0
    mask[mask[..., 3] == 0] = 0
    return bounds[:2], rgba, mask


def read_frames(sources, part):
    for source, meta in sources:
        part_root = Path(meta.get("reused_outputs", {}).get(part, source / part))
        sharing = meta.get("capture_sharing", {}).get(part)
        refs = defaultdict(set)
        for segment in meta["segments"]:
            for i in range(segment["start"], segment["start"] + segment["count"]):
                index = sharing["samples"][i][0] if sharing else i
                refs[segment["direction"], index].add(segment["name"])
        for (direction, index), motions in refs.items():
            origin, rgba, mask = read_surface(part_root, tuple(meta["size"]), index)
            yield direction, (source.name, index, sorted(motions), origin), rgba, mask


def compare_tiles(rows, direction, limit=12):
    import numpy as np

    if not rows:
        return {}, []
    tall = max(c.shape[0] for _, c, _ in rows)
    wide = max(c.shape[1] for _, c, _ in rows)
    # 알파의 행·열 투영 차는 실루엣 대칭차의 하한이다.
    projections = np.zeros((len(rows), tall + wide), np.int16)
    areas = np.empty(len(rows), np.int32)
    for i, (_, color, _) in enumerate(rows):
        silhouette = color[..., 3] >= 128
        h, w = silhouette.shape
        projections[i, :h] = silhouette.sum(axis=1)
        projections[i, tall:tall + w] = silhouette.sum(axis=0)
        areas[i] = silhouette.sum()
    candidates = []
    exact, lighting_keys = {}, defaultdict(list)
    near_reps = np.zeros(len(rows), bool)
    totals = dict(exact_duplicate_surfaces=0, aligned_exact_duplicates=0, near_99_additional=0,
                  lighting_proxy_candidates=0, cross_motion_duplicate_groups=0, cross_motion_near_replacements=0)
    placed = defaultdict(list)
    for i, (ref, color, energy) in enumerate(rows):
        content = color.shape, sha256(color.tobytes() + energy.tobytes()).digest()
        located = ref[3], content
        placed[located].append(ref)
        if len(placed[located]) > 1:
            totals["exact_duplicate_surfaces"] += 1
        if content in exact:
            totals["aligned_exact_duplicates"] += 1
            continue
        exact[content] = i
        light_key = color.shape, sha256(color[..., 3].tobytes() + energy.tobytes()).digest()
        for j in lighting_keys[light_key]:
            other = rows[j][1]
            foreground = color[..., 3] >= 128
            if not foreground.any():
                continue
            delta = color[..., :3][foreground].astype(np.int16) - other[..., :3][foreground]
            # 같은 알파·에너지에서 작은 명암 변화만 보이는 후보.
            if (np.abs(delta).mean() <= 12 and
                    (np.ptp(delta, axis=1) <= 8).mean() >= .99 and delta.any()):
                totals["lighting_proxy_candidates"] += 1
                if len(candidates) < limit:
                    candidates.append(dict(kind="lighting_proxy", direction=direction, sample=ref,
                                           representative=rows[j][0], rgb_mae=float(np.abs(delta).mean())))
                break
        lighting_keys[light_key].append(i)
        eligible = np.flatnonzero(near_reps[:i] & (np.minimum(areas[:i], areas[i]) * 100 >=
                                                  np.maximum(areas[:i], areas[i]) * 99))
        difference = np.abs(projections[eligible] - projections[i])
        lower_bound = np.maximum(difference[:, :tall].sum(axis=1), difference[:, tall:].sum(axis=1))
        eligible = eligible[lower_bound * 199 <= areas[eligible] + areas[i]]
        for j in eligible:
            other = rows[j][1]
            h, w = max(color.shape[0], other.shape[0]), max(color.shape[1], other.shape[1])
            a, b = (np.zeros((h, w, 4), np.int16) for _ in range(2))
            a[:color.shape[0], :color.shape[1]] = color
            b[:other.shape[0], :other.shape[1]] = other
            aa, ba = a[..., 3] >= 128, b[..., 3] >= 128
            union = (aa | ba).sum()
            if not union or (aa & ba).sum() * 100 < union * 99:
                continue
            visible = (a[..., 3] > 0) | (b[..., 3] > 0)
            matched = (np.abs(a[visible] - b[visible]).max(axis=1) <= 8).sum()
            if matched * 100 < visible.sum() * 99:
                continue
            totals["near_99_additional"] += 1
            if set(ref[2]).isdisjoint(rows[j][0][2]):
                totals["cross_motion_near_replacements"] += 1
            if sum(row["kind"] == "near_99" for row in candidates) < limit:
                candidates.append(dict(kind="near_99", direction=direction, sample=ref,
                                       representative=rows[j][0], pixel_match=float(matched / visible.sum()),
                                       silhouette_iou=float((aa & ba).sum() / union)))
            break
        else:
            near_reps[i] = True
    totals["cross_motion_duplicate_groups"] = sum(len(refs) > 1 and
        len({motion for ref in refs for motion in ref[2]}) > 1 for refs in placed.values())
    return totals, candidates


def audit(source, *, jobs=4, pose_plan=None):
    roots = (source,) if isinstance(source, Path) else source
    sources = []
    for root in roots:
        status = json.loads((root / "status.json").read_text(encoding="utf-8"))
        if not status.get("success") or status.get("phase") == "plan":
            raise ValueError(f"완료된 네이티브 캡처가 필요하다: {root}")
        sources.append((root, json.loads((root / "provenance.json").read_text(encoding="utf-8"))))
    metas = [meta for _, meta in sources]
    parts = metas[0]["parts"]
    if any((meta["parts"], meta["size"], meta["camera"], meta["fps"]) !=
           (parts, metas[0]["size"], metas[0]["camera"], metas[0]["fps"]) for meta in metas):
        raise ValueError("같은 파츠 구성·캔버스·카메라·FPS의 캡처가 필요하다.")
    motions = {(seg["name"], seg["direction"]) for meta in metas for seg in meta["segments"]}
    if len(motions) != sum(len(meta["segments"]) for meta in metas):
        raise ValueError("같은 모션·방향이 여러 캡처에 있다.")
    if pose_plan is not None:
        return audit_pose_plan(sources, pose_plan, jobs=jobs)

    def analyze(part):
        groups = defaultdict(list)
        for direction, ref, color, energy in read_frames(sources, part):
            groups[direction].append((ref, color, energy))
        row = dict(requested_samples=sum(meta["frame_count"] for meta in metas),
                   rendered_timeline_frames=sum(meta.get("capture_sharing", {}).get(part, meta)["frame_count"]
                                                for meta in metas),
                   used_surface_samples=sum(map(len, groups.values())))
        examples = []
        for direction, tiles in groups.items():
            result, samples = compare_tiles(tiles, direction)
            for key, value in result.items():
                row[key] = row.get(key, 0) + value
            examples.extend(samples)
        row["skipped_timeline_frames"] = row["requested_samples"] - row["rendered_timeline_frames"]
        return part, row, examples

    with ThreadPoolExecutor(max_workers=jobs) as workers:
        results = list(workers.map(analyze, parts))
    per_part = {part: row for part, row, _ in results}
    return {"scope": "같은 파츠·방향. 완전 일치는 알파 0의 RGB를 제외한 컬러·에너지.",
            "near_99": "알파 경계 정렬, IoU ≥ 99%, 가시 픽셀 중 RGBA 오차 ≤ 8인 비율 ≥ 99%, 첫 대표 기준",
            "lighting_proxy": "알파·에너지 완전 일치, RGB 평균 절대차 ≤ 12, 채널별 차이의 범위 ≤ 8인 픽셀 ≥ 99%",
            "sources": [str(root) for root in roots], "motion_count": len({name for name, _ in motions}),
            "motion_direction_count": len(motions), "fps": metas[0]["fps"],
            "parts": per_part, "examples": {part: samples for part, _, samples in results},
            "totals": {key: sum(row[key] for row in per_part.values()) for key in next(iter(per_part.values()))}}


def audit_pose_plan(sources, plan, *, jobs):
    """독립 캡처된 원래 프레임과 파츠 포즈만 본 대표 프레임을 직접 비교한다."""
    import numpy as np

    by_segment = {(seg["name"], seg["direction"]): (root, meta, seg)
                  for root, meta in sources for seg in meta["segments"]}
    if any(meta.get("capture_sharing") or any(meta[key] != plan[key] for key in ("fps", "size", "camera"))
           for _, meta in sources):
        raise ValueError("공유 전 원본 캡처와 같은 설정의 포즈 계획이 필요하다.")
    size = tuple(plan["size"])

    def compare(part):
        rows = plan["pose_only_sharing"][part]
        representatives = {row["start"] + i: (row["name"], row["direction"], i)
                           for row in rows["segments"] for i in range(row["count"])}
        counts = dict(replacements=0, equal_color_energy=0, equal_alpha_energy_rgb_changed=0, alpha_or_energy_changed=0)
        examples = []

        @lru_cache(maxsize=256)
        def read_frame(motion, direction, i):
            root, meta, segment = by_segment[motion, direction]
            path = Path(meta.get("reused_outputs", {}).get(part, root / part))
            return read_surface(path, size, segment["start"] + i)

        for segment in plan["segments"]:
            motion, direction = segment["name"], segment["direction"]
            if by_segment[motion, direction][2]["count"] != segment["count"]:
                raise ValueError(f"포즈 계획의 프레임 수가 다르다: {motion}/{direction}")
            for i in range(segment["count"]):
                original = (motion, direction, i)
                representative = representatives[rows["samples"][segment["start"] + i][0]]
                if original == representative:
                    continue
                counts["replacements"] += 1
                a_origin, a, a_energy = read_frame(*original)
                b_origin, b, b_energy = read_frame(*representative)
                if a_origin != b_origin or not np.array_equal(a[..., 3], b[..., 3]) or not np.array_equal(a_energy, b_energy):
                    counts["alpha_or_energy_changed"] += 1
                elif np.array_equal(a, b):
                    counts["equal_color_energy"] += 1
                else:
                    counts["equal_alpha_energy_rgb_changed"] += 1
                    if len(examples) < 12:
                        delta = np.abs(a[..., :3].astype(np.int16) - b[..., :3])
                        visible = a[..., 3] > 0
                        examples.append({"original": original, "representative": representative,
                                         "rgb_mae": float(delta[visible].mean()), "rgb_max": int(delta.max())})
        return part, counts, examples

    with ThreadPoolExecutor(max_workers=jobs) as workers:
        results = list(workers.map(compare, plan["parts"]))
    return {"fps": plan["fps"], "parts": {part: row for part, row, _ in results},
            "totals": {key: sum(row[key] for _, row, _ in results) for key in results[0][1]},
            "examples": {part: examples for part, _, examples in results}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--pose-plan", type=Path)
    args = parser.parse_args()
    plan = json.loads(args.pose_plan.read_text(encoding="utf-8")) if args.pose_plan else None
    result = audit([source.resolve() for source in args.source], jobs=args.jobs, pose_plan=plan)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    print(json.dumps(result["totals"]))
