"""검증된 Unreal 코팅 버퍼를 기존 PBR 품질별 아틀라스에 연결한다."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
import zlib

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from automate.unreal.audit_surface_capture import read_exr
from ferrial_drive.rendering.motion_atlas import UniqueFrames, pack_items
from ferrial_drive.rendering.part_pbr import COAT_CHANNELS


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def commit(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        temporary.write(payload)
        pending = Path(temporary.name)
    try:
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def write_content(folder, payload, suffix):
    digest = sha256(payload).hexdigest()
    path = folder / (digest + suffix)
    if not path.is_file():
        commit(path, payload)
    elif sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError("저장된 코팅 출력의 해시가 다르다: " + str(path))
    return path, digest


def alpha(path, crop):
    with Image.open(path) as image:
        return np.asarray(image.getchannel("A").crop(crop))


def read_tiles(native, capture, metadata, segment, high, parts):
    indices = range(segment["start"], segment["start"] + segment["count"])
    tiles = {}
    for part, record in high["clip"]["parts"].items():
        if len(record["frames"]) != segment["count"]:
            raise ValueError("원본 표본 수와 코팅 포즈가 다르다: " + part)
        if part not in parts:
            tiles[part] = [None] * len(indices)
            continue
        x, y, width, height = record["crop"]
        crop = x, y, x + width, y + height
        sampling = metadata.get("capture_sharing", {}).get(part)
        native_part = Path(metadata.get("reused_outputs", {}).get(part, native / part))
        part_tiles = []
        for local, index in enumerate(indices):
            sample = sampling["samples"][index][0] if sampling else index
            name = f"{sample:04d}"
            visible = alpha(capture / part / "FinalImage" / (name + ".png"), crop)
            if local in (0, len(indices) // 2, len(indices) - 1):
                original = alpha(native_part / "forward/FinalImage" / (name + ".png"), crop)
                if not np.array_equal(visible, original):
                    raise ValueError(f"코팅 캡처가 원본과 정렬되지 않았다: {part}/{name}")
            values = read_exr(capture / part / "FinalImageClearCoat" / (name + ".exr"))[y:y + height, x:x + width, :2]
            if not np.isfinite(values).all() or np.any(values < 0) or np.any(values > 1):
                raise ValueError(f"코팅 범위가 올바르지 않다: {part}/{name}")
            pixels = np.rint(values * visible[..., None]).astype(np.uint8)
            part_tiles.append(pixels if pixels[..., 0].any() else None)
        tiles[part] = part_tiles
    return tiles


def add_tile(pool, raster, size, zero):
    if raster is None:
        return zero
    width, height = size
    layers = [Image.fromarray(raster[..., index]) for index in (0, 1)]
    if layers[0].size != (width, height):
        layers = [layer.resize((width, height), Image.Resampling.BOX) for layer in layers]
    blank = Image.new("L", (width, height))
    return pool.add(Image.merge("RGBA", (*layers, blank, blank)).tobytes(), width, height)


def pack_direction(folder, data, tiles):
    pool = UniqueFrames()
    zero = pool.add(bytes(4), 1, 1)
    frame_refs = {}
    for part, record in data["clip"]["parts"].items():
        frame_refs[part] = []
        for frame, raster in zip(record["frames"], tiles[part], strict=True):
            size = tuple(data["frames"]["material"][frame["material"]]["rect"][2:])
            frame_refs[part].append(add_tile(pool, raster, size, zero))
    pages, frames = pack_items(pool.items, max_side=4096)
    page, = pages
    rg = np.frombuffer(page.pixels, np.uint8).reshape(page.height, page.width, 4)[..., :2]
    payload = zlib.compress(rg.tobytes())
    page_file, digest = write_content(folder / "pages", payload, ".bin")
    row = {"page": {"file": "../pages/" + page_file.name, "codec": "rg8_zlib", "sha256": digest,
                    "width": page.width, "height": page.height},
           "frames": frames, "parts": frame_refs}
    path, _ = write_content(folder / "directions", json_bytes(row), ".json")
    return path.relative_to(folder).as_posix(), page_file


def attach(native, capture, profiles, coverage, jobs):
    if not profiles.is_relative_to(ROOT / "data") and not profiles.is_relative_to(ROOT / "output"):
        raise ValueError("프로필 경로는 프로젝트의 data 또는 output 안에 있어야 한다.")
    metadata, coat = read(native / "provenance.json"), read(capture / "provenance.json")
    status = read(capture / "status.json")
    parts = {name for name, weight in coverage.items() if weight}
    if (not status["success"] or coat.get("frame_limit") or set(coverage) != set(metadata["parts"]) or
            parts != set(coat["parts"]) or metadata["source_sha256"] != coat["source_sha256"] or
            (ROOT / coat["prepared_capture"]).resolve() != native / "provenance.json"):
        raise ValueError("원본과 일치하는 전체 코팅 캡처와 파츠별 코팅 범위가 필요하다.")
    qualities = ("high", "medium", "low")
    roots = {quality: read(profiles / quality / "catalog.json") for quality in qualities}
    if any(row["material_channels"] != ["Metallic", "Roughness", "Specular"]
           or row["sample_fps"] != metadata["fps"] or row["parts"] != metadata["parts"] for row in roots.values()):
        raise ValueError("동일 표본·파츠의 PBR 아틀라스 세 가지가 필요하다.")
    members, files = {q: {} for q in qualities}, {q: set() for q in qualities}

    def pack(segment):
        paths = {q: roots[q]["motions"][segment["name"]][str(segment["direction"])] for q in qualities}
        data = {q: read(profiles / q / path) for q, path in paths.items()}
        tiles = read_tiles(native, capture, metadata, segment, data["high"], parts)
        return {
            q: (paths[q], *pack_direction(profiles / q / "coat", data[q], tiles))
            for q in qualities
        }

    with ThreadPoolExecutor(max_workers=jobs) as executor:
        for count, rows in enumerate(executor.map(pack, metadata["segments"]), 1):
            for q, (source, relative, page) in rows.items():
                members[q][source] = relative
                files[q].add(page)
            if count % 20 == 0:
                print(f"코팅 {count}/{len(metadata['segments'])}", flush=True)

    report = {}
    for quality, root in roots.items():
        expected = {path for motion in root["motions"].values() for path in motion.values()}
        if members[quality].keys() != expected:
            raise ValueError("코팅 인덱스에 없는 런타임 모션·방향이 있다: " + quality)
        index = json_bytes({"channels": COAT_CHANNELS, "members": members[quality]})
        path, _ = write_content(profiles / quality / "coat", index, ".json")
        root["coat_index"] = path.relative_to(profiles / quality).as_posix()
        report[quality] = {"directions": len(expected), "pages": len(files[quality]),
                           "page_disk_bytes": sum(path.stat().st_size for path in files[quality])}
    for quality, root in roots.items():
        commit(profiles / quality / "catalog.json", json_bytes(root))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", type=Path, required=True)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--profiles", type=Path, required=True)
    parser.add_argument("--coverage", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs는 양수다.")
    print(json.dumps(attach(args.native.resolve(), args.capture.resolve(), args.profiles.resolve(),
                            read(args.coverage), args.jobs), ensure_ascii=False))


if __name__ == "__main__":
    main()
