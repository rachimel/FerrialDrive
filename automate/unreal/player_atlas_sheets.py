"""Unreal 전신 참조와 그림자를 같은 시간축의 SDL 호환 시트로 패킹한다."""

import argparse
import json
from math import ceil, floor
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ferrial_drive.assets.catalog import AssetCatalog, read_document
from ferrial_drive.assets.alpha_data import prepare_alpha_data
from ferrial_drive.assets.directional import SCREEN_DIRECTIONS
from ferrial_drive.assets.mech import MechBundle
from ferrial_drive.rendering.motion_atlas import AtlasItem, pack_items


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def shadow_samples(sheet, name, count, loop, size, pivot, pixel_scale, fps):
    from PIL import Image

    clip = sheet.clips[name]
    with Image.open(sheet.image_path) as source:
        frames = []
        for frame in clip.frames:
            x, y, width, height = frame.rect
            top = source.height - y - height
            alpha = source.crop((x, top, x + width, top + height)).getchannel("A")
            alpha = alpha.resize((ceil(width / pixel_scale), ceil(height / pixel_scale)), Image.Resampling.BOX)
            canvas = Image.new("L", size)
            offset = (round(pivot[0] - frame.pivot[0] / pixel_scale),
                      round(size[1] - pivot[1] - (height - frame.pivot[1]) / pixel_scale))
            canvas.paste(alpha, offset)
            frames.append(canvas)
    for index in range(count):
        position = index * clip.fps / fps
        first = min(floor(position), len(frames) - 1)
        second = (first + 1) % len(frames) if loop else min(first + 1, len(frames) - 1)
        alpha = Image.blend(frames[first], frames[second], min(1, position - first))
        shadow = Image.new("RGBA", size)
        shadow.putalpha(alpha)
        yield shadow


def pack_bundle(folder, clips, pivot, *, fps=30):
    from PIL import Image

    folder.mkdir(parents=True)
    layers = ("body", "shadow")
    layer_items = {name: [] for name in layers}
    pivots = []
    for _, frames in clips:
        for body, shadow in frames:
            bounds = body.getchannel("A").getbbox()
            shadow_bounds = shadow.getchannel("A").getbbox() or bounds
            left = max(0, min(bounds[0], shadow_bounds[0], floor(pivot[0])) - 2)
            top = max(0, min(bounds[1], shadow_bounds[1], floor(body.height - pivot[1])) - 2)
            right = min(body.width, max(bounds[2], shadow_bounds[2], ceil(pivot[0])) + 2)
            bottom = min(body.height, max(bounds[3], shadow_bounds[3], ceil(body.height - pivot[1])) + 2)
            for layer, image in zip(layers, (body, shadow), strict=True):
                tile = image.crop((left, top, right, bottom))
                layer_items[layer].append(AtlasItem(tile.width, tile.height, tile.tobytes()))
            pivots.append([pivot[0] - left, pivot[1] - body.height + bottom])
    layout = None
    rows = {}
    for layer in layers:
        pages, placements = pack_items(layer_items[layer], max_side=4096)
        page, = pages
        if layout is not None and layout != placements:
            raise ValueError("본체와 그림자의 새 시트 배치가 다르다.")
        layout = placements
        path = folder / f"{layer}.png"
        Image.frombytes("RGBA", (page.width, page.height), page.pixels).save(path, compress_level=3)
        if layer == "shadow":
            prepare_alpha_data(path)
        animations, index = [], 0
        for name, frames in clips:
            entries = []
            for _ in frames:
                x, y, width, height = layout[index]["rect"]
                entries.append({"rect": [x, page.height - y - height, width, height],
                                "pivot": pivots[index]})
                index += 1
            animations.append({"name": name, "fps": fps, "frames": entries})
            rows[name] = {"source_clip": name, "source_frames": list(range(len(entries))), "fps": fps,
                          "order": ["shadow", "body"], "events": []}
        write(folder / f"{layer}.json", {"version": 1, "coordinates": "bottom-left",
             "image": {"path": f"{layer}.png", "size": [page.width, page.height]}, "animations": animations})
    write(folder / "mech.json", {"version": 2, "type": "mech", "asset_id": folder.name, "layers": {
          layer: {"sheet": f"{layer}.json", "name": layer, "anchor": "root"} for layer in layers}, "clips": rows})
    MechBundle.load(folder / "mech.json")


def pack(request, destination):
    from PIL import Image

    aliases = read(ROOT / request["aliases"])
    reference = {}
    for folder_path in request["captures"]:
        folder = ROOT / folder_path
        meta = read(folder / "provenance.json")
        status = read(folder / "status.json")
        if meta["fps"] not in (24, 30) or not status["success"] or status.get("phase") == "plan":
            raise ValueError("성공한 24/30fps 원본 캡처가 필요하다.")
        for segment in meta["segments"]:
            key = segment["name"], SCREEN_DIRECTIONS[segment["direction"]]
            if key in reference:
                raise ValueError("동작·방향이 중복됐다.")
            reference[key] = folder, meta, segment
    first = next(iter(reference.values()))[1]
    fps = first["fps"]
    divisor = 2
    size = tuple(value // divisor for value in first["size"])
    pivot = tuple(value / divisor for value in first["pivot"])
    pixel_scale = first["pixel_scale"] * divisor
    destination.mkdir(parents=True)
    summary = {}
    for group, path in request["shadows"].items():
        shadows = {}
        for definition in AssetCatalog.load(ROOT / path).definitions.values():
            document = read_document(definition)
            for name, row in document.mech.rows.items():
                shadows[name] = document.mech.sheets["shadow"], row["source_clip"]
        assets, clips = [], []
        frame_count = 0

        def submit():
            identifier = f"player_{group}_{len(assets):03}"
            pack_bundle(destination / group / identifier, clips, pivot, fps=fps)
            assets.append({"id": identifier, "kind": "mech", "source": f"{identifier}/mech.json"})
            clips.clear()

        for name, (shadow, source_name) in sorted(shadows.items()):
            motion, direction = name.rsplit("/", 1)
            folder, meta, segment = reference[aliases.get(motion, motion), direction]
            if any(meta[key] != first[key] for key in ("size", "pivot", "pixel_scale", "fps")):
                raise ValueError("참조 프레임의 기준점·크기·FPS가 다르다.")
            count = segment["count"] - 1
            location = Path(meta.get("reused_outputs", {}).get("reference", folder / "reference"))
            multiple = meta["reference_multiplier"]
            start = segment.get("reference_start", segment["start"] * multiple)
            if clips and sum(len(frames) for _, frames in clips) + count > 100:
                submit()
            samples = []
            for index, shadow_frame in enumerate(shadow_samples(
                    shadow, source_name, count, segment["loop"], size, pivot, pixel_scale, fps)):
                with Image.open(location / "FinalImage" / f"{start + index * multiple:04d}.png") as image:
                    body = image.convert("RGBA").resize(size, Image.Resampling.BOX)
                samples.append((body, shadow_frame))
            clips.append((name, samples))
            frame_count += count
        if clips:
            submit()
        write(destination / group / "catalog.json", {"version": 1, "assets": assets})
        summary[group] = {"clips": len(shadows), "frames": frame_count, "sheets": len(assets)}
    write(destination / "provenance.json", {"fps": fps, "pixel_scale": pixel_scale, "counts": summary,
          "capture_sources": request["captures"], "shadow_sampling": f"원본에서 고정 피봇 {fps}fps 알파 보간"})
    return summary


def pack_attachments(source, destination, part_spaces=None):
    """텍스처와 관계없는 원본 본 추적만 재생 카탈로그에 저장한다."""
    from automate.unreal.part_render import prepare
    from automate.unreal.pose_table_pack import attachment_tracks

    source_request = read(source)
    scene, capture = prepare({"source_request": str(source), "motions": list(source_request["motions"]),
                              "workspace": source.parent, "asset_root": "/Game/MechLab/RenderUnits_Tracks",
                              "directions": [0], "sample_fps": 30, "canvas_factor": 1.5})
    definitions, motions = {}, {}
    for name, path in source_request["motions"].items():
        definition = read(ROOT / path)
        loop = bool(definition.get("loop"))
        count = definition["frame_count"]
        drivers = {"gun": ("weapon_gun", "hand_r")}
        held = [{"bone": drivers[part][0], "driver": drivers[part][1]}
                for part, space in (part_spaces or {}).get(name, {}).items() if part in drivers and space == "upper"]
        definitions[name] = {"source": path, "tracking": definition["tracking"]["output"],
                             "attachments": [*definition.get("attachments", []), *held]}
        motions[name] = {"source_frame_count": count, "frames": count + int(not loop), "loop": loop}
    table = {"motions": definitions, "rig_plan": source_request["rig_plan"]}
    camera = {**scene["camera"], "size": scene["size"]}
    destination.parent.mkdir(parents=True, exist_ok=True)
    write(destination, {"version": 1, "type": "upper_lower_pose_table", "directions": 8, "fps": 12,
          "pixel_scale": capture["pixel_scale"], "camera": camera, "motions": motions,
          "source_sha256": capture["source_sha256"], "attachments": attachment_tracks(table, source_request)})


def pack_demo(destination):
    from PIL import Image, ImageDraw

    sample = read(ROOT / "samples/unreal_pipeline/independent_parts/rectangles.json")
    size = tuple(sample["size"])
    frames = []
    for phase in sample["phases"]:
        body = Image.new("RGBA", size)
        draw = ImageDraw.Draw(body)
        for part in sample["parts"]:
            box = tuple(round(a + (b - a) * phase) for a, b in zip(part["from"], part["to"]))
            draw.rectangle(box, fill=tuple(round(channel * 255) for channel in part["color"]))
        shadow = Image.new("RGBA", size)
        ImageDraw.Draw(shadow).ellipse((size[0] // 4, size[1] * 3 // 4, size[0] * 3 // 4, size[1] * 7 // 8),
                                      fill=(0, 0, 0, 110))
        frames.append((body, shadow))
    pack_bundle(destination, [("demo/e", frames)], (size[0] / 2, size[1] / 8))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--request", type=Path)
    mode.add_argument("--attachments", type=Path)
    mode.add_argument("--demo", action="store_true")
    parser.add_argument("--part-spaces", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.demo:
        pack_demo(args.output)
    elif args.attachments:
        pack_attachments(args.attachments.resolve(), args.output, read(args.part_spaces) if args.part_spaces else None)
    else:
        print(json.dumps(pack(read(args.request), args.output), ensure_ascii=False))
