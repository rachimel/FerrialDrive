"""Blender를 EXR 디코더로만 사용해 독립 파츠의 색상·벡터·깊이를 패킹한다."""

import argparse
import json
from pathlib import Path
import shutil
import sys
import zlib

ROOT = Path(__file__).resolve().parents[2]


def surface_camera(source, meta, read_pixels):
    import numpy as np

    camera = meta["camera"]
    direction = np.array(camera["target"]) - camera["position"]
    direction /= np.linalg.norm(direction)
    path = source / meta["parts"][0] / "forward"
    frame_count = meta.get("capture_sharing", {}).get(meta["parts"][0], meta)["frame_count"]
    errors = []
    for index in (0, frame_count // 2, frame_count - 1):
        name = f"{index:04d}"
        visible = read_pixels(path / "FinalImage" / (name + ".png"))[..., 3] > .99
        position = read_pixels(path / "FinalImageWorldPosition" / (name + ".exr"))[visible, :3]
        depth = read_pixels(path / "FinalImageWorldDepth" / (name + ".exr"))[visible, 0]
        errors.extend(depth - (position - camera["position"]) @ direction)
    offset = np.median(errors)
    residual = np.max(np.abs(errors - offset))
    if not np.isfinite(residual) or residual > 1:
        raise ValueError(f"WorldDepth와 WorldPosition의 좌표계 검사 실패: {residual}cm")
    return {**camera, "depth_offset_cm": float(offset), "max_residual_cm": float(residual)}


def convert(source, destination, *, reuse_converted=None, motion=None, native_images=False, excluded_motions=()):
    import numpy as np
    from motion_vector_convert import calibrate, decode, encode, pad_vectors, read_native_pixels, read_pixels, write_png
    from part_render import read, segment_anchors
    source, destination = source.resolve(), destination.resolve()
    state = json.loads((source / "status.json").read_text(encoding="utf-8"))
    if not state.get("success"):
        raise ValueError("완료된 네이티브 출력이 필요하다.")
    meta = json.loads((source / "provenance.json").read_text(encoding="utf-8"))
    if native_images:
        read_pixels = read_native_pixels
    pbr = meta.get("surface_mode") == "pbr"
    if destination.exists() or not (destination.is_relative_to(ROOT / "data") or
                                    pbr and destination.is_relative_to(ROOT / "output")):
        raise ValueError("새 패킹 후보 경로가 필요하다. PBR 중간 출력은 output에 둘 수 있다.")
    surface = pbr or meta.get("surface_mode") == "runtime"
    if meta.get("surface_mode") == "audit":
        raise ValueError("표면 비교용 캡처에는 런타임 벡터가 없다.")
    if surface and reuse_converted and (not pbr or not meta.get("reused_outputs")):
        raise ValueError("네이티브 재사용을 검증한 PBR 파츠만 기존 표면 변환본을 재사용한다.")
    excluded = set(excluded_motions)
    segments = [segment for segment in meta["segments"]
                if segment["name"] not in excluded and (motion is None or segment["name"] == motion)]
    if not segments:
        raise ValueError("변환할 모션이 없다.")
    selected_motions = {segment["name"] for segment in segments}
    destination.mkdir(parents=True)
    convention = {"channels": [0, 1], "signs": [-1, 1], "scale": 2}
    catalog = {"version": 1, "type": "independent_part_motion", "size": meta["size"], "pivot": meta["pivot"],
               "fps": meta["fps"], "pixel_scale": meta["pixel_scale"], "parts": meta["parts"], "clips": {},
               "ownership": meta["ownership"], "decoder": convention, "depth_units": "Unreal centimeters",
               "depth_encoding": "little_endian_float32_zlib", "source_sha256": meta["source_sha256"],
               "anchor_depth_usage": "camera-axis offset differences; WorldDepth may use an additional constant origin"}
    if "upscale_filter" in meta:
        catalog["upscale_filter"] = meta["upscale_filter"]
    if surface:
        from audit_surface_capture import albedo_sample
        from automate.unreal.pose_table import upper_bone_names

        catalog["surface_camera"] = surface_camera(source, meta, read_pixels)
        proxy = meta["shadow_proxy"]
        catalog["shadow_proxy"] = {**proxy, "clips": {name: proxy["clips"][name] for name in selected_motions}}
        rig = read(meta["rig_plan"])
        for name, row in catalog["shadow_proxy"]["clips"].items():
            definition = read(meta["sources"][name])
            row["upper_bones"] = sorted(upper_bone_names(rig, definition.get("attachments", []), motion=name))
    if pbr:
        from motion_vector_capture import MATERIAL_BUFFER_PASSES
        catalog["material_channels"] = list(MATERIAL_BUFFER_PASSES)
    manifest = {"version": 1, "type": "unreal_prerender", "asset_id": "independent_parts",
                "size": meta["size"], "pivot": meta["pivot"],
                "layers": {part: {"name": part, "anchor": "root"} for part in meta["parts"]}, "clips": [],
                "renderer": "Unreal MRQ isolated complete part surfaces; depth compositing required"}
    checks = {"parts": len(meta["parts"]), "clips": len(segments), "frames": 0,
              "maximum_forward_reverse_rgba_error": 0, "maximum_mask_alpha_error": 0,
              "minimum_forward_reverse_alpha_iou": 1,
              "minimum_valid_depth_cm": float("inf"), "maximum_valid_depth_cm": 0,
              "maximum_displacement_pixels": 0, "calibration": None, "logical_bytes": 0,
              "reused_converted_frames": 0}
    reused_parts = set(meta.get("reused_outputs", {})) & set(meta["parts"])
    previous = previous_manifest = None
    if reuse_converted is not None:
        reuse_converted = reuse_converted.resolve()
        previous = json.loads((reuse_converted / "part_catalog.json").read_text(encoding="utf-8"))
        for key in ("fps", "size", "pivot", "pixel_scale", "decoder", "depth_encoding"):
            if previous[key] != catalog[key]:
                raise ValueError("변환본 재사용 조건이 다르다: " + key)
        if pbr:
            from math import isclose

            prior_native = {Path(meta["reused_outputs"][part]).resolve().parent for part in reused_parts}
            for folder in prior_native:
                native = read(folder / "provenance.json")
                if not folder.is_relative_to(ROOT / "output") or native["source_sha256"] != previous["source_sha256"]:
                    raise ValueError("재사용하는 원래 네이티브 캡처의 변환본을 지정한다.")
            old_camera, new_camera = previous["surface_camera"], catalog["surface_camera"]
            if (previous["material_channels"] != catalog["material_channels"]
                    or any(old_camera[key] != new_camera[key] for key in meta["camera"])
                    or not isclose(old_camera["depth_offset_cm"], new_camera["depth_offset_cm"], abs_tol=.001)):
                raise ValueError("표면 변환본의 재질·카메라·깊이 기준이 다르다.")
        elif previous["source_sha256"] != catalog["source_sha256"]:
            raise ValueError("변환본의 원본 해시가 다르다.")
        previous_manifest = {record["name"]: record for record in
                             json.loads((reuse_converted / "manifest.json").read_text(encoding="utf-8"))["clips"]}
    tracking_cache = {}
    capture_sharing = meta.get("capture_sharing", {})
    for segment in segments:
        key = segment["name"] + "/d" + str(segment["direction"])
        clip = {"name": key, "fps": meta["fps"], "frames": [{} for _ in range(segment["count"])],
                "energy_frames": [{} for _ in range(segment["count"])], "order": meta["parts"]}
        record = {"parts": {}, "source_frame_count": segment["source_frame_count"], "loop": segment["loop"],
                  "duration_seconds": segment["duration_seconds"], "direction": segment["direction"],
                  "fps": meta["fps"], "source_attachments": segment["attachments"]}
        if "anchors" in segment:
            record["anchors"] = segment["anchors"]
        else:
            name = segment["name"]
            if name not in tracking_cache:
                definition = read(meta["sources"][name])
                tracking_cache[name] = definition, read(definition["tracking"]["output"])
            definition, tracking = tracking_cache[name]
            record["anchors"] = segment_anchors(definition, segment, meta["camera"], meta["size"], meta["fps"], tracking)
        for part in meta["parts"]:
            if previous is not None and part in reused_parts:
                old = previous["clips"][key]
                spec = old["parts"][part]
                if (old["anchors"] != record["anchors"] or len(spec["frames"]) != segment["count"]
                        or spec["space"] != meta["ownership"][segment["name"]][part]):
                    raise ValueError("재사용 파츠의 시간·공간 기준이 다르다: " + key + "/" + part)
                for relative in (Path(spec["clip"]).parent, Path("full") / key / part):
                    if relative.is_absolute() or ".." in relative.parts:
                        raise ValueError("후보 내부의 파츠 데이터만 복사할 수 있다.")
                    shutil.copytree(reuse_converted / relative, destination / relative)
                for field in ("frames", "energy_frames"):
                    for current, prior in zip(clip[field], previous_manifest[key][field], strict=True):
                        current[part] = prior[part]
                record["parts"][part] = spec
                count = len(spec["frames"])
                checks["reused_converted_frames"] += count
                checks["frames"] += count
                checks["logical_bytes"] += count * spec["crop"][2] * spec["crop"][3] * 20
                continue
            base = Path(meta.get("reused_outputs", {}).get(part, source / part))
            full_indices = list(range(segment["start"], segment["start"] + segment["count"]))
            if part in capture_sharing:
                samples = [capture_sharing[part]["samples"][i] for i in full_indices]
            else:
                samples = [(index, full_indices[-1] - local, False) for local, index in enumerate(full_indices)]
            colors_by_index = {index: read_pixels(base / "forward/FinalImage" / f"{index:04d}.png")
                               for index in dict.fromkeys(row[0] for row in samples)}
            colors = [colors_by_index[index] for index, _, _ in samples]
            visible = np.logical_or.reduce([image[..., 3] > 0 for image in colors])
            yy, xx = np.nonzero(visible)
            if not len(xx):
                raise ValueError("완전히 비어 있는 파츠: " + key + "/" + part)
            left, top = max(0, int(xx.min()) - 4), max(0, int(yy.min()) - 4)
            right, bottom = min(meta["size"][0], int(xx.max()) + 5), min(meta["size"][1], int(yy.max()) + 5)
            if xx.min() == 0 or yy.min() == 0 or xx.max() == meta["size"][0] - 1 or yy.max() == meta["size"][1] - 1:
                raise ValueError("파츠가 원본 캔버스에서 잘렸다: " + key + "/" + part)
            folder = destination / "motion" / segment["name"] / ("d" + str(segment["direction"])) / part
            folder.mkdir(parents=True)
            if part == "sword" and checks["calibration"] is None and not any(row[2] for row in samples):
                raws = [read_pixels(base / "forward/FinalImageMotionVectors" / f"{i:04d}.exr") for i, _, _ in samples]
                checks["calibration"] = calibrate(raws, colors, only=convention)[0]
            names = []
            previous_index = None
            for local, ((index, reverse_index, static), color) in enumerate(zip(samples, colors, strict=True)):
                if (index, reverse_index) != previous_index:
                    reverse = read_pixels(base / "reverse/FinalImage" / f"{reverse_index:04d}.png")
                    mask = read_pixels(base / "energy/FinalImage" / f"{index:04d}.png")
                    depth = read_pixels(base / "forward/FinalImageWorldDepth" / f"{index:04d}.exr")[..., 0]
                    previous_index = index, reverse_index
                checks["maximum_forward_reverse_rgba_error"] = max(checks["maximum_forward_reverse_rgba_error"], float(np.abs(color - reverse).max()))
                a, b = color[..., 3] > .5, reverse[..., 3] > .5
                checks["minimum_forward_reverse_alpha_iou"] = min(checks["minimum_forward_reverse_alpha_iou"], float((a & b).sum() / max(1, (a | b).sum())))
                checks["maximum_mask_alpha_error"] = max(checks["maximum_mask_alpha_error"], float(np.abs(color[..., 3] - mask[..., 3]).max()))
                opaque = color[..., 3] > .9
                values = depth[opaque]
                if not values.size or not np.isfinite(values).all() or (values <= 0).any():
                    raise ValueError("양수인 네이티브 표면 깊이가 필요하다: " + key + "/" + part)
                checks["minimum_valid_depth_cm"] = min(checks["minimum_valid_depth_cm"], float(values.min()))
                checks["maximum_valid_depth_cm"] = max(checks["maximum_valid_depth_cm"], float(values.max()))
                depth_crop = np.where(color[..., 3] > 0, depth, np.inf)[top:bottom, left:right].astype("<f4")
                (folder / f"depth_{local:03d}.f32.zlib").write_bytes(zlib.compress(depth_crop.tobytes()))
                valid = color[top:bottom, left:right, 3] > 0
                for label, field in (("forward", base / "reverse/FinalImageMotionVectors" / f"{reverse_index:04d}.exr"),
                                     ("backward", base / "forward/FinalImageMotionVectors" / f"{index:04d}.exr")):
                    if static or (label == "forward" and local == segment["count"] - 1) or (label == "backward" and local == 0):
                        flow = np.zeros((*valid.shape, 2), np.float32)
                    else:
                        flow = decode(read_pixels(field)[top:bottom, left:right], convention, *meta["size"])
                    maximum = float(np.linalg.norm(flow[valid], axis=1).max()) if valid.any() else 0
                    checks["maximum_displacement_pixels"] = max(checks["maximum_displacement_pixels"], maximum)
                    padded = pad_vectors(flow, valid, min(max(flow.shape[:2]), int(np.ceil(maximum)) + 3))
                    (folder / f"{label}_{local:03d}.rgba").write_bytes(encode(padded))
                color_tile = color[top:bottom, left:right].copy()
                if surface:
                    name = f"{index:04d}.exr"
                    albedo = read_pixels(base / "forward/FinalImageBaseColor" / name)[top:bottom, left:right, :3]
                    normal = read_pixels(base / "forward/FinalImageWorldNormal" / name)[top:bottom, left:right]
                    color_tile[..., :3] = np.where(valid[..., None], albedo_sample(albedo), 0)
                    normal[..., 3] = color_tile[..., 3]
                    normal[~valid] = 0
                    write_png(folder / f"normal_{local:03d}.png", normal)
                if pbr:
                    properties = np.zeros_like(color_tile)
                    for channel, field in enumerate(MATERIAL_BUFFER_PASSES):
                        values = read_pixels(base / "forward" / ("FinalImage" + field) / name)[top:bottom, left:right, 0]
                        if not np.isfinite(values[valid]).all():
                            raise ValueError(f"유효 영역에 {field} 유한 값이 없다: {key}/{part}/{name}")
                        properties[..., channel] = np.where(valid, np.clip(values, 0, 1), 0)
                    properties[..., 3] = color_tile[..., 3]
                    write_png(folder / f"material_{local:03d}.png", properties)
                write_png(folder / f"color_{local:03d}.png", color_tile)
                write_png(folder / f"energy_{local:03d}.png", mask[top:bottom, left:right])
                for field, original in (("frames", base / "forward/FinalImage" / f"{index:04d}.png"),
                                        ("energy_frames", base / "energy/FinalImage" / f"{index:04d}.png")):
                    target = destination / "full" / key / part / (f"{local:03d}.png" if field == "frames" else f"energy_{local:03d}.png")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(original, target)
                    clip[field][local][part] = target.relative_to(destination).as_posix()
                names.append({"color": f"color_{local:03d}.png", "energy": f"energy_{local:03d}.png",
                              "depth": f"depth_{local:03d}.f32.zlib"})
                if surface:
                    names[-1]["normal"] = f"normal_{local:03d}.png"
                if pbr:
                    names[-1]["material"] = f"material_{local:03d}.png"
                checks["frames"] += 1
                checks["logical_bytes"] += (right - left) * (bottom - top) * 20
            pairs = []
            for i in range(segment["count"] - 1):
                name = f"pair_{i:03d}.json"
                pair = {"schema_version": 1, "size_pixels": [right - left, bottom - top], "duration_seconds": 1 / meta["fps"],
                        "origin": "top_left", "vector_units": "pixels_per_pair", "vector_encoding": "signed16_rgba_x64",
                        "image_a": names[i]["color"], "image_b": names[i + 1]["color"],
                        "forward_a_to_b": f"forward_{i:03d}.rgba", "backward_b_to_a": f"backward_{i + 1:03d}.rgba"}
                (folder / name).write_text(json.dumps(pair, indent=2), encoding="utf-8")
                pairs.append(name)
            (folder / "clip.json").write_text(json.dumps({"schema_version": 1, "pairs": pairs,
                        "energy_frames": [name["energy"] for name in names]}, indent=2), encoding="utf-8")
            record["parts"][part] = {"clip": (folder / "clip.json").relative_to(destination).as_posix(),
                                      "crop": [left, top, right - left, bottom - top], "frames": names,
                                      "space": meta["ownership"][segment["name"]][part]}
        catalog["clips"][key] = record
        manifest["clips"].append(clip)
        print(json.dumps({"packed": key, "parts": len(meta["parts"])}), flush=True)
    for name, data in (("part_catalog.json", catalog), ("manifest.json", manifest), ("conversion.json", checks)):
        (destination / name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(checks, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(Path(__file__).parent))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--reuse-converted", type=Path, help="네이티브 재사용 파츠의 기존 변환본 폴더")
    parser.add_argument("--motion", help="한 번에 변환할 모션")
    parser.add_argument("--exclude-motion", action="append", default=[], help="폐기 동작의 아틀라스 생성을 건너뛴다.")
    parser.add_argument("--native-images", action="store_true", help="OpenEXR·Pillow 디코더 사용")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:])
    convert(args.source, args.output, reuse_converted=args.reuse_converted, motion=args.motion, native_images=args.native_images,
            excluded_motions=args.exclude_motion)
