"""파츠 색상 페이지를 BC7 블록 단위로 재배치하고 인코딩한다."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import zlib

from .motion_atlas import align_four
from .part_atlas_repack import _collect, _layout
from .part_vector_quantization import relative_to
from .texture_codecs import KtxDecoder, OodleEncoder, bc7_size, encode_ktx, texture_payload_size


def _aligned_color_page(page, max_side):
    import numpy as np

    if page.spec["codec"] != "rgba_zlib":
        raise ValueError(f"RGBA 원본 색상 페이지가 필요하다. {page.path}")
    pixels = page.pixels()
    tiles = {}
    for x, y, w, h in page.tiles:
        tiles[x, y, w, h] = w, h, sha256(pixels[y:y+h, x:x+w].tobytes()).digest()
    layout = _layout(set(tiles.values()), max_side, block_aligned=True)
    if layout is None:
        raise ValueError(f"블록 정렬 후 색상 페이지 크기 제한 초과. {page.path}")
    width, height, positions = layout
    canvas = np.zeros((height, width, 4), np.uint8)
    written = set()
    for (x, y, w, h), tile in tiles.items():
        if tile in written:
            continue
        nx, ny, _, _ = positions[tile]
        padded_width, padded_height = align_four(w + 2), align_four(h + 2)
        canvas[ny-1:ny-1+padded_height, nx-1:nx-1+padded_width] = np.pad(
            pixels[y:y+h, x:x+w], ((1, padded_height - h - 1), (1, padded_width - w - 1), (0, 0)),
            mode="edge")
        written.add(tile)
    return canvas, {rect: positions[tile] for rect, tile in tiles.items()}


def compress_color_catalogs(sources, destination, *, codec, encoder_path, max_side=4096, jobs=4, progress=None,
                            self_contained=False):
    """같은 물리 페이지는 한 번만 인코딩한다."""
    destination = Path(destination).resolve()
    if destination.exists():
        raise FileExistsError(destination)
    if codec not in {"oodle", "ktx"} or not sources or jobs < 1 or max_side < 4 or max_side % 4:
        raise ValueError("코덱, 카탈로그, 작업자 수와 4픽셀 정렬 페이지 제한을 확인해야 한다.")
    encoder_path = Path(encoder_path).resolve(strict=True)
    oodle = OodleEncoder(encoder_path) if codec == "oodle" else None
    ktx = KtxDecoder(encoder_path.with_name("ktx.dll")) if codec == "ktx" else None
    color_codec = "bc7_zlib" if oodle else "ktx2_uastc"
    catalogs, manifests, pages = _collect(sources)
    if self_contained and any(data.get("shadow_sources") for _, data in catalogs.values()):
        raise ValueError("독립 배포는 외부 베이크 그림자를 참조하지 않는 카탈로그가 필요하다.")
    colors = [(index, page) for index, page in enumerate(pages) if page.kind == "color"]
    if not colors:
        raise ValueError("색상 페이지가 필요하다.")
    stats = {q: dict(color_pages=0, color_gpu_before_bytes=0, color_gpu_after_bytes=0,
                     color_disk_before_bytes=0, color_disk_after_bytes=0,
                     other_gpu_bytes=0, other_disk_bytes=0) for q in catalogs}
    for page in pages:
        w, h = page.spec["width"], page.spec["height"]
        prefix = "color" if page.kind == "color" else "other"
        suffix = "_before_bytes" if prefix == "color" else "_bytes"
        disk_bytes = page.path.stat().st_size
        for quality in page.qualities:
            stats[quality][prefix + "_gpu" + suffix] += texture_payload_size(page.spec["codec"], w, h)
            stats[quality][prefix + "_disk" + suffix] += disk_bytes

    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="part-color-", dir=destination.parent) as temporary:
        stage = Path(temporary) / destination.name
        (stage / "colors").mkdir(parents=True)

        def encode(entry):
            index, page = entry
            canvas, rects = _aligned_color_page(page, max_side)
            height, width = canvas.shape[:2]
            file = f"colors/{index:04d}." + ("bin" if oodle else "ktx2")
            output = stage / file
            try:
                if oodle:
                    packed = zlib.compress(oodle.bc7(canvas.tobytes(), width, height))
                    output.write_bytes(packed)
                else:
                    raw_path = output.with_suffix(".rgba")
                    raw_path.write_bytes(canvas.tobytes())
                    encode_ktx(encoder_path, raw_path, output, width, height)
                    raw_path.unlink()
                    packed = output.read_bytes()
                    ktx.bc7(packed, width, height)
            except Exception as error:
                raise RuntimeError(f"색상 페이지 인코딩 실패. {page.path}") from error
            spec = dict(file=f"../../{file}", width=width, height=height, codec=color_codec,
                        sha256=sha256(packed).hexdigest())
            return index, spec, rects, len(packed)

        converted = {}
        with ThreadPoolExecutor(max_workers=jobs) as executor:
            for index, spec, rects, disk_bytes in executor.map(encode, colors):
                converted[index] = spec, rects
                for quality in pages[index].qualities:
                    row = stats[quality]
                    row["color_pages"] += 1
                    row["color_gpu_after_bytes"] += bc7_size(spec["width"], spec["height"])
                    row["color_disk_after_bytes"] += disk_bytes
                if progress:
                    progress(len(converted), len(colors))

        if self_contained:
            (stage / "pages").mkdir()
            for index, page in enumerate(pages):
                if page.kind == "color":
                    continue
                payload = page.path.read_bytes()
                if sha256(payload).hexdigest() != page.spec["sha256"]:
                    raise ValueError(f"파츠 페이지 해시 불일치: {page.path}")
                (stage / "pages" / f"{index:04d}.bin").write_bytes(payload)

        for quality, (source, catalog) in catalogs.items():
            final, output = destination / quality, stage / quality
            (output / "atlases").mkdir(parents=True)
            paths = {}
            for relative in dict.fromkeys(rel for dirs in catalog["motions"].values() for rel in dirs.values()):
                old, fields = manifests[quality, relative]
                atlas = json.loads(old.read_text(encoding="utf-8"))
                name = paths[relative] = f"atlases/{len(paths):04d}.json"
                new_dir = (final / name).parent
                for kind, index in fields.items():
                    if kind == "color":
                        spec, rects = converted[index]
                        atlas["pages"][kind] = [spec]
                        for frame in atlas["frames"][kind]:
                            frame["rect"] = rects[tuple(frame["rect"])]
                    elif self_contained:
                        atlas["pages"][kind][0]["file"] = f"../../pages/{index:04d}.bin"
                    else:
                        atlas["pages"][kind][0]["file"] = relative_to(pages[index].path, new_dir)
                (output / name).write_text(json.dumps(atlas, separators=(",", ":")), encoding="utf-8")
            catalog.update(color_codec=color_codec, motions={
                motion: {direction: paths[rel] for direction, rel in dirs.items()}
                for motion, dirs in catalog["motions"].items()})
            if self_contained:
                for key in ("shadow_sources", "members", "source"):
                    catalog.pop(key, None)
            else:
                for key in ("shadow_sources", "members"):
                    if key in catalog:
                        catalog[key] = {motion: relative_to(source.parent / rel, final) for motion, rel in catalog[key].items()}
                if "source" in catalog:
                    catalog["source"] = relative_to(source.parent / catalog["source"], final)
            catalog.pop("statistics", None)
            (output / "catalog.json").write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")
        (stage / "statistics.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
        stage.rename(destination)
    return stats
