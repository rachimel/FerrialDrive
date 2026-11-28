"""파츠 깊이 합성·보간을 같은 시각의 Unreal 참조와 독립 비교한다."""

import argparse
from functools import lru_cache
import json
from pathlib import Path
import sys
import zlib

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


@lru_cache(maxsize=1)
def review_style():
    from PIL import ImageFont
    theme = json.loads((ROOT / "Tools/theme_reference/theme.json").read_text(encoding="utf-8"))
    font = theme["fonts"]["small"]
    return theme["colors"], ImageFont.truetype(str(ROOT / "data/fonts" / font["path"]), font["size"])


def read_color(path):
    import numpy as np
    from PIL import Image
    with Image.open(path) as image:
        return np.array(image.convert("RGBA"), dtype=np.float32) / 255


def flow(path, width, height):
    import numpy as np
    values = np.frombuffer(path.read_bytes(), dtype=np.uint8).reshape(height, width, 4).astype(np.int32)
    return np.stack((values[..., 0] * 256 + values[..., 1], values[..., 2] * 256 + values[..., 3]), axis=-1).astype(np.float32) / 64 - 512


def load_frame(folder, names, size):
    import numpy as np
    width, height = size
    color = read_color(folder / names["color"])
    depth = np.frombuffer(zlib.decompress((folder / names["depth"]).read_bytes()), dtype="<f4").reshape(height, width)
    return color, depth


def place(layer, crop, size):
    import numpy as np
    x, y, width, height = crop
    color, depth = layer
    whole_color = np.zeros((size[1], size[0], 4), dtype=np.float32)
    whole_depth = np.full((size[1], size[0]), np.inf, dtype=np.float32)
    whole_color[y:y + height, x:x + width] = color
    whole_depth[y:y + height, x:x + width] = depth
    return whole_color, whole_depth


def compose_frame(catalog_path, catalog, clip, frame, phase=0):
    import numpy as np
    from ferrial_drive.rendering.part_composition import compose_depth_layers, interpolate_depth_layer
    specs = clip["parts"]
    left = min(spec["crop"][0] for spec in specs.values())
    top = min(spec["crop"][1] for spec in specs.values())
    right = max(spec["crop"][0] + spec["crop"][2] for spec in specs.values())
    bottom = max(spec["crop"][1] + spec["crop"][3] for spec in specs.values())
    layers = []
    for part, spec in specs.items():
        folder = catalog_path.parent / Path(spec["clip"]).parent
        color, depth = load_frame(folder, spec["frames"][frame], spec["crop"][2:])
        if phase:
            other, other_depth = load_frame(folder, spec["frames"][frame + 1], spec["crop"][2:])
            forward = flow(folder / f"forward_{frame:03d}.rgba", *spec["crop"][2:])
            backward = flow(folder / f"backward_{frame + 1:03d}.rgba", *spec["crop"][2:])
            color, depth = interpolate_depth_layer(color, other, forward, backward, depth, other_depth, phase)
        local = [spec["crop"][0] - left, spec["crop"][1] - top, *spec["crop"][2:]]
        layers.append(place((color, depth), local, [right - left, bottom - top]))
    composed = compose_depth_layers(layers)
    result = np.zeros((catalog["size"][1], catalog["size"][0], 4), dtype=np.float32)
    result[top:bottom, left:right] = composed
    return result


def metrics(actual, reference):
    import numpy as np
    a, b = actual[..., 3] > .5, reference[..., 3] > .5
    union = a | b
    overlap = a & b
    return {"alpha_iou": float((a & b).sum() / max(1, union.sum())),
            "rgba_mean": float(np.abs(actual - reference)[union].mean()) if union.any() else 0,
            "rgb_mean_overlap": float(np.abs(actual[..., :3] - reference[..., :3])[overlap].mean()) if overlap.any() else 0,
            "rgb_max_overlap": float(np.abs(actual[..., :3] - reference[..., :3])[overlap].max()) if overlap.any() else 0}


def preview(actual, reference, path, *, labels=("Unreal 참조", "파츠 깊이 합성")):
    import numpy as np
    from PIL import Image, ImageDraw
    colors, font = review_style()
    visible = (actual[..., 3] > 0) | (reference[..., 3] > 0)
    yy, xx = np.nonzero(visible)
    box = (max(0, int(xx.min()) - 12), max(0, int(yy.min()) - 12), min(actual.shape[1], int(xx.max()) + 13), min(actual.shape[0], int(yy.max()) + 13))
    tiles = []
    for color in (reference, actual):
        image = Image.fromarray(np.clip(np.rint(color * 255), 0, 255).astype(np.uint8)).crop(box)
        background = Image.new("RGBA", image.size, colors["panel_surface"])
        background.alpha_composite(image)
        tiles.append(background.convert("RGB"))
    result = Image.new("RGB", (tiles[0].width * 2, tiles[0].height + 25), colors["background"])
    for i, (image, label) in enumerate(zip(tiles, labels)):
        result.paste(image, (i * image.width, 25))
        ImageDraw.Draw(result).text((i * image.width + 5, 4), label, fill=colors["text"], font=font)
    result.resize((result.width * 3, result.height * 3), Image.Resampling.NEAREST).save(path)


def overview(output, names):
    from PIL import Image, ImageDraw
    colors, font = review_style()
    sheet = Image.new("RGB", (800, len(names) * 240), colors["background"])
    draw = ImageDraw.Draw(sheet)
    for row, name in enumerate(names):
        draw.text((8, row * 240 + 5), name, fill=colors["text"], font=font)
        for column, suffix in enumerate(("", "_intermediate")):
            path = output / f"{name}_d0{suffix}.png"
            if not path.is_file():
                continue
            with Image.open(path) as image:
                image.thumbnail((390, 210))
                sheet.paste(image, (column * 400 + 5, row * 240 + 26))
    sheet.save(output / "overview.png")


def check(catalog_path, capture, output, *, intermediates=False, all_pairs=False, endpoint_stride=1):
    import numpy as np
    from PIL import Image, ImageDraw, ImageColor
    from ferrial_drive.rendering.part_composition import compose_depth_layers, interpolate_depth_layer
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    provenance = json.loads((capture / "provenance.json").read_text(encoding="utf-8"))
    reference_frames = Path(provenance.get("reused_outputs", {}).get("reference", capture / "reference")) / "FinalImage"
    if output.exists():
        raise FileExistsError(output)
    output.mkdir(parents=True)
    colors, font = review_style()
    endpoint_rows, intermediate_rows, animation, durations, labels = [], [], [], [], []
    for segment in provenance["segments"]:
        name = segment["name"] + "/d" + str(segment["direction"])
        clip = catalog["clips"][name]
        fps = clip.get("fps", catalog.get("fps"))
        for local in range(segment["count"]):
            endpoint = local % endpoint_stride == 0 or local == segment["count"] - 1
            representative = local == min(2, segment["count"] - 1)
            if not endpoint and not representative and segment["direction"] != 0:
                continue
            actual = compose_frame(catalog_path, catalog, clip, local)
            reference_index = (segment["start"] + local) * provenance["reference_multiplier"]
            reference = read_color(reference_frames / f"{reference_index:04d}.png")
            if endpoint:
                endpoint_rows.append({"clip": name, "frame": local, **metrics(actual, reference)})
            if representative:
                preview(actual, reference, output / f"{segment['name']}_d{segment['direction']}.png")
            if segment["direction"] == 0 and local < segment["count"] - 1:
                image = Image.fromarray(np.clip(np.rint(actual * 255), 0, 255).astype(np.uint8))
                background = Image.new("RGBA", image.size, colors["panel_surface"])
                background.alpha_composite(image)
                animation.append(background.convert("RGB"))
                labels.append(f"{segment['name']} · 원본 표본 {fps}fps")
                durations.append((round((local + 1) * 100 / fps) - round(local * 100 / fps)) * 10)
        if intermediates:
            indices = range(segment["count"] - 1) if all_pairs else [max(0, segment["count"] // 2 - 1)]
            worst = None
            for local in indices:
                actual = compose_frame(catalog_path, catalog, clip, local, .5)
                reference_index = (segment["start"] + local) * provenance["reference_multiplier"] + provenance["reference_multiplier"] // 2
                reference = read_color(reference_frames / f"{reference_index:04d}.png")
                row = {"clip": name, "frame": local + .5, "time_seconds": (local + .5) / fps, **metrics(actual, reference)}
                intermediate_rows.append(row)
                if worst is None or row["alpha_iou"] < worst[0]:
                    worst = row["alpha_iou"], actual, reference
            preview(worst[1], worst[2], output / f"{segment['name']}_d{segment['direction']}_intermediate.png")
        print(json.dumps({"checked": name, "endpoint_samples": len(endpoint_rows), "intermediate_samples": len(intermediate_rows)}), flush=True)
    if animation:
        visible = np.logical_or.reduce([np.any(np.array(frame) != ImageColor.getrgb(colors["panel_surface"]), axis=-1) for frame in animation])
        yy, xx = np.nonzero(visible)
        box = (max(0, int(xx.min()) - 12), max(0, int(yy.min()) - 12), min(catalog["size"][0], int(xx.max()) + 13), min(catalog["size"][1], int(yy.max()) + 13))
        animation = [frame.crop(box).resize(((box[2] - box[0]) * 2, (box[3] - box[1]) * 2), Image.Resampling.NEAREST) for frame in animation]
        for index, frame in enumerate(animation):
            labeled = Image.new("RGB", (frame.width, frame.height + 26), colors["background"])
            labeled.paste(frame, (0, 26))
            ImageDraw.Draw(labeled).text((6, 5), labels[index], fill=colors["text"], font=font)
            animation[index] = labeled
        animation[0].save(output / "composed.gif", save_all=True, append_images=animation[1:], duration=durations, loop=0)
    report = {"source_frames": len(endpoint_rows), "endpoint_stride": endpoint_stride, "intermediate_frames": len(intermediate_rows),
              "minimum_endpoint_alpha_iou": min(row["alpha_iou"] for row in endpoint_rows),
              "maximum_endpoint_mean_rgba_error": max(row["rgba_mean"] for row in endpoint_rows),
              "minimum_intermediate_alpha_iou": min((row["alpha_iou"] for row in intermediate_rows), default=None),
              "endpoint_rows": endpoint_rows, "intermediate_rows": intermediate_rows,
              "animation": "d0 source samples; authored duration; 2x nearest preview; no intermediate interpolation",
              "note": "동일 상·하체 방향의 수치 비교와 후보 이미지다. 혼합 방향·게임 연결·실제 게임 성능의 완료를 뜻하지 않는다."}
    (output / "verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    overview(output, list(dict.fromkeys(segment["name"] for segment in provenance["segments"])))
    print(json.dumps({k: v for k, v in report.items() if not k.endswith("_rows")}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--intermediates", action="store_true")
    parser.add_argument("--all-pairs", action="store_true")
    parser.add_argument("--endpoint-stride", type=int, default=1)
    args = parser.parse_args()
    if args.endpoint_stride < 1:
        parser.error("원본 표본 간격은 양수여야 한다.")
    check(args.catalog.resolve(), args.capture.resolve(), args.output.resolve(), intermediates=args.intermediates,
          all_pairs=args.all_pairs, endpoint_stride=args.endpoint_stride)
