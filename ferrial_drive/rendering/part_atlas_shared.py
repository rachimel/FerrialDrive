"""파츠가 페이지를 소유하고 모션이 타일을 참조하는 아틀라스를 생성한다."""

from collections import defaultdict
from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .motion_atlas import align_four
from .part_atlas_pages import (CHANNELS, FRAME_FIELDS, PAGE_CODECS, PAGE_SIDES, PageWriter,
                               pack_tiles, read_json, relative_to)
from .texture_page_work import TexturePageArchive, TexturePageWork


def _color_assignments(path):
    if path is None:
        return {}
    audit = read_json(path)
    thresholds = audit["levels"][0]
    if tuple(thresholds) != ("conservative", 98, 12, 98):
        raise ValueError("컬러 공유 입력에 보수 임계값이 필요하다.")
    descriptors = [(tuple(page), tuple(rect)) for page, rect in audit["descriptors"]]
    return {part: {direction: {descriptors[int(old)]: descriptors[new] for old, new in refs.items()}
                   for direction, refs in levels[0]["assignments"].items()}
            for part, _, levels, *_ in audit["parts"]}


def _collect_track(kind, part, paths, inputs, outputs):
    refs = defaultdict(list)
    pages = {}
    for i, (path, before, after) in enumerate(zip(paths, inputs, outputs, strict=True)):
        track = before["clip"]["parts"].get(part)
        if track is None:
            continue
        direction = str(before["clip"]["direction"])
        used = {}
        frames = after["frames"][kind]
        target = after["clip"]["parts"][part]["frames"]
        for old, new in zip(track["frames"], target, strict=True):
            for field in FRAME_FIELDS[kind]:
                index = old[field]
                if index not in used:
                    used[index] = len(frames)
                    tile = before["frames"][kind][index].copy()
                    frames.append(tile)
                    if tile["page"] >= 0:
                        spec = before["pages"][kind][tile["page"]]
                        filename = (path.parent / spec["file"]).resolve()
                        identity = filename, spec["offset"], spec["length"], spec["width"], spec["height"]
                        pages.setdefault(identity, (spec, path.parent))
                        refs[direction, (identity, tuple(tile["rect"]))].append((i, tile))
                new[field] = used[index]
    return refs, pages


def _alpha_origin(alpha):
    import numpy as np

    rows, columns = np.nonzero(alpha >= 128)
    if not len(rows):
        rows, columns = np.nonzero(alpha)
    return (int(columns.min()), int(rows.min())) if len(rows) else (0, 0)


def _validate_pair(a, b):
    import numpy as np

    ax, ay = _alpha_origin(a[..., 3])
    bx, by = _alpha_origin(b[..., 3])
    left, top = max(ax, bx), max(ay, by)
    shape = (top + max(a.shape[0] - ay, b.shape[0] - by),
             left + max(a.shape[1] - ax, b.shape[1] - bx), 4)
    aligned = []
    for color, x, y in ((a, left - ax, top - ay), (b, left - bx, top - by)):
        target = np.zeros(shape, np.int16)
        region = target[y:y + color.shape[0], x:x + color.shape[1]]
        np.copyto(region, color, where=color[..., 3:] > 0)
        aligned.append(target)
    first, second = aligned
    a_mask, b_mask = first[..., 3] >= 128, second[..., 3] >= 128
    if not (a_mask | b_mask).any():
        a_mask, b_mask = first[..., 3] > 0, second[..., 3] > 0
    shape_union = (a_mask | b_mask).sum()
    visible = (first[..., 3] > 0) | (second[..., 3] > 0)
    close = np.abs(first - second).max(axis=-1) <= 12
    if (a_mask & b_mask).sum() * 100 < shape_union * 98 or (visible & close).sum() * 100 < visible.sum() * 98:
        raise ValueError("대표 컬러 타일이 보수 임계값을 벗어났다.")
    return ax - bx, ay - by


def _pack_track(kind, part, paths, inputs, outputs, writer, archive, assignments):
    import numpy as np
    from PIL import Image

    refs, pages = _collect_track(kind, part, paths, inputs, outputs)
    block = 4 if kind == "color" else 1

    @lru_cache(maxsize=48)
    def read_page(identity):
        spec, directory = pages[identity]
        if spec["codec"] != PAGE_CODECS[kind]:
            raise ValueError(f"입력 페이지 코덱 오류: {spec['codec']}")
        work = TexturePageWork(spec, directory, archive=archive)
        work.run()
        return work.take_result().pixels

    @lru_cache(maxsize=40)
    def color_page(identity):
        width, height = identity[-2:]
        return np.asarray(Image.frombytes("RGBA", (width, height), read_page(identity), "bcn", (7, "BC7")))

    def rgba(tile):
        page, (x, y, w, h) = tile
        return color_page(page)[y:y+h, x:x+w]

    audited = {(direction, (identity[1:], rect)): (identity, rect) for direction, (identity, rect) in refs}
    if any((direction, old) not in audited or (direction, new) not in audited
           for direction, replacements in assignments.items() for old, new in replacements.items()):
        raise ValueError(f"컬러 공유 입력이 파츠·방향의 원본 페이지와 일치하지 않는다: {part}")

    tiles, tile_keys, replacements = {}, {}, {}
    changed = 0
    # 같은 방향에서 이어 쓰는 타일이 가까운 페이지에 저장되도록 첫 참조 순서를 지킨다.
    ordered = sorted(refs.items(), key=lambda item: int(item[0][0]))
    for (direction, original), frame_refs in ordered:
        identity, rect = original
        representative = assignments.get(direction, {}).get((identity[1:], rect))
        selected = original if representative is None else audited[direction, representative]
        if selected != original:
            dx, dy = _validate_pair(rgba(original), rgba(selected))
            for _, tile in frame_refs:
                left, top, width, height = tile["frame_crop"]
                tile["frame_crop"] = [left + dx, top + dy, width, height]
            changed += len(frame_refs)
        if selected not in tile_keys:
            page, (x, y, width, height) = selected
            pixels = np.frombuffer(read_page(page), np.uint8).reshape(page[-1] // block, page[-2] // block, CHANNELS[kind])
            if block == 4:
                if (x - 1) % 4 or (y - 1) % 4:
                    raise ValueError("BC7 타일이 4×4 블록 경계에 맞지 않는다.")
                x, y = (x - 1) // 4, (y - 1) // 4
                stored_w, stored_h = align_four(width + 2) // 4, align_four(height + 2) // 4
            else:
                stored_w, stored_h = width, height
            block_pixels = pixels[y:y + stored_h, x:x + stored_w]
            if min(x, y) < 0 or block_pixels.shape[:2] != (stored_h, stored_w):
                raise ValueError("원본 타일이 페이지 범위를 벗어났다.")
            key = width, height, sha256(block_pixels.tobytes()).digest()
            tile_keys[selected] = key
            if key not in tiles:
                tiles[key] = block_pixels.copy()
        replacements[direction, original] = tile_keys[selected]

    locations = {}
    for page in pack_tiles(tiles, PAGE_SIDES[kind], block == 4, access_order=True):
        spec = writer.write(kind, page, tiles, part=part)
        locations.update({key: (spec, rect) for key, rect in page.placements.items()})
    indices = [{} for _ in outputs]
    for original, frame_refs in refs.items():
        spec, rect = locations[replacements[original]]
        for index, tile in frame_refs:
            target = outputs[index]["pages"][kind]
            page_key = spec["file"], spec["offset"]
            if page_key not in indices[index]:
                indices[index][page_key] = len(target)
                target.append(spec)
            tile.update(page=indices[index][page_key], rect=rect)
    read_page.cache_clear()
    color_page.cache_clear()
    return {"source_tiles": len({tile for _, tile in refs}), "tiles": len(tiles), "reassigned_frames": changed}


def repack_by_part(source, destination, *, color_sharing=None, progress=None):
    """프레임 단위 crop을 사용한 카탈로그를 파츠별 페이지 묶음으로 다시 조립한다."""
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if destination.exists():
        raise FileExistsError(destination)
    catalog = read_json(source)
    layout = catalog.get("part_pages", {})
    if (catalog.get("type") != "part_motion_gpu" or catalog.get("version") != 1 or
            layout.get("version") != 1 or layout.get("geometry_crop") != "frame"):
        raise ValueError("프레임 단위 crop이 적용된 파츠 페이지 카탈로그가 필요하다.")
    parts = catalog["parts"]
    if any(not part or any(not (char.isascii() and (char.isalnum() or char == "_")) for char in part) for part in parts):
        raise ValueError("파츠 ID는 ASCII 영숫자와 밑줄만 허용한다.")
    sharing = _color_assignments(color_sharing)
    relatives = dict.fromkeys(relative for directions in catalog["motions"].values() for relative in directions.values())
    paths = [(source.parent / relative).resolve() for relative in relatives]
    inputs = [read_json(path) for path in paths]
    outputs = [dict(atlas, clip=deepcopy(atlas["clip"]), pages={kind: [] for kind in PAGE_SIDES},
                    frames={kind: [] for kind in PAGE_SIDES}) for atlas in inputs]
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="part-atlas-", dir=destination.parent) as temporary:
        stage = Path(temporary) / destination.name
        (stage / "atlases").mkdir(parents=True)
        writer = PageWriter(stage)
        archive = TexturePageArchive()
        stats = {}
        try:
            for part in parts:
                stats[part] = {kind: _pack_track(kind, part, paths, inputs, outputs, writer, archive,
                                                 sharing.get(part, {}) if kind == "color" else {})
                               for kind in PAGE_SIDES}
                if progress:
                    progress(part, len(stats))
        finally:
            archive.close()
        for i, (relative, atlas) in enumerate(zip(relatives, outputs, strict=True)):
            name = relatives[relative] = f"atlases/{i:04d}.json"
            (stage / name).write_text(json.dumps(atlas, separators=(",", ":")), encoding="utf-8")
        catalog["motions"] = {name: {direction: relatives[relative] for direction, relative in dirs.items()}
                              for name, dirs in catalog["motions"].items()}
        for key in ("shadow_sources", "members"):
            if key in catalog:
                catalog[key] = {name: relative_to(source.parent / rel, destination) for name, rel in catalog[key].items()}
        if "source" in catalog:
            catalog["source"] = relative_to(source.parent / catalog["source"], destination)
        catalog["part_pages"] = dict(layout, layout="part_shared", packing_order="direction_access",
                                     color_sharing="conservative" if color_sharing else "exact")
        catalog["statistics"] = dict(writer.stats)
        (stage / "catalog.json").write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")
        (stage / "packing_statistics.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
        stage.rename(destination)
    return dict(writer.stats)
