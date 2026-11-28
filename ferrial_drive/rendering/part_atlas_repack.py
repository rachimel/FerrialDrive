"""파츠 픽셀을 보존하며 RG8 아틀라스의 여백과 중복 타일을 줄인다."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from hashlib import sha256
from itertools import combinations
import json
from math import ceil, isqrt
from pathlib import Path
from tempfile import TemporaryDirectory
import zlib

from .motion_atlas import align_four
from .part_vector_quantization import relative_to
from .texture_codecs import texture_payload_size, unpack_payload


@dataclass
class SourcePage:
    path: Path
    spec: dict
    kind: str
    qualities: set = field(default_factory=set)
    tiles: dict = field(default_factory=dict)

    def pixels(self):
        import numpy as np

        packed = self.path.read_bytes()
        if sha256(packed).hexdigest() != self.spec["sha256"]:
            raise ValueError(f"파츠 페이지 해시 불일치: {self.path}")
        width, height = self.spec["width"], self.spec["height"]
        raw, compressed = unpack_payload(self.spec["codec"], packed, width, height)
        if compressed:
            raise ValueError("블록 압축 파츠 페이지는 별도 패킹이 필요하다.")
        return np.frombuffer(raw, np.uint8).reshape(height, width, -1)


def _layout(tile_ids, max_side, *, block_aligned=False):
    """타일 둘레에 1px를 예약하고 블록 압축용 타일은 4픽셀에 정렬한다."""
    ordered = sorted(tile_ids, key=lambda tile: (-tile[1], -tile[0], tile[2]))
    padded = [(align_four(w + 2), align_four(h + 2)) if block_aligned else (w + 2, h + 2)
              for w, h, _ in ordered]
    area = sum(w * h for w, h in padded)
    nominal = align_four(isqrt(area - 1) + 1)
    widest = align_four(max(w for w, _ in padded))
    candidates = (.68, .78, .86, .94, 1, 1.06, 1.13, 1.24, 1.38, 1.55)
    best = None
    for limit in sorted({min(max_side, max(widest, align_four(ceil(nominal * scale)))) for scale in candidates}):
        if limit < widest:
            continue
        placements = {}
        x = y = row_height = used_width = 0
        for tile, (width, height) in zip(ordered, padded):
            if x + width > limit:
                y += row_height
                x = row_height = 0
            placements[tile] = (x + 1, y + 1, tile[0], tile[1])
            x += width
            row_height = max(row_height, height)
            used_width = max(used_width, x)
        width, height = align_four(used_width), align_four(y + row_height)
        if height <= max_side and (best is None or width * height < best[0] * best[1]):
            best = width, height, placements
    return best


def _groups(pages, layouts, max_side):
    cohorts = defaultdict(lambda: defaultdict(list))
    for index, page in enumerate(pages):
        cohort = page.kind, page.spec["codec"], frozenset(page.qualities)
        for tile in layouts[index][2]:
            cohorts[cohort][tile].append(index)
    overlap = Counter()
    for tiles in cohorts.values():
        for (width, height, _), owners in tiles.items():
            for pair in combinations(owners, 2):
                overlap[pair] += (width + 2) * (height + 2)
    areas = [w * h for w, h, _ in layouts]
    padded = [sum((w + 2) * (h + 2) for w, h, _ in positions) for _, _, positions in layouts]
    used = set()
    for (a, b), shared in overlap.most_common():
        if a in used or b in used:
            continue
        # 한 캐시 미스에서 읽는 페이지가 크게 늘지 않는 쌍만 묶는다.
        limit = min(max(areas[a], areas[b]) * 1.10, min(areas[a], areas[b]) * 1.25, (areas[a] + areas[b]) * .95)
        if padded[a] + padded[b] - shared > limit:
            continue
        layout = _layout(layouts[a][2].keys() | layouts[b][2].keys(), max_side)
        if layout is not None and layout[0] * layout[1] <= limit:
            used.update((a, b))
            yield (a, b), layout
    for index, layout in enumerate(layouts):
        if index not in used:
            yield (index,), layout


def _collect(sources):
    catalogs, manifests, pages = {}, {}, []
    page_ids = {}
    for source in sources:
        source = Path(source).resolve()
        catalog = json.loads(source.read_text(encoding="utf-8"))
        quality = catalog.get("quality")
        if catalog.get("type") != "part_motion_gpu" or catalog.get("version") != 1 or quality in catalogs:
            raise ValueError("품질이 서로 다른 파츠 GPU 카탈로그 v1이 필요하다.")
        catalogs[quality] = source, catalog
        for relative in dict.fromkeys(rel for dirs in catalog["motions"].values() for rel in dirs.values()):
            path = (source.parent / relative).resolve()
            atlas = json.loads(path.read_text(encoding="utf-8"))
            fields = {}
            for kind, entries in atlas["pages"].items():
                spec, = entries
                original = (path.parent / spec["file"]).resolve()
                key = kind, original, spec["sha256"], spec["width"], spec["height"], spec["codec"]
                if key not in page_ids:
                    page_ids[key] = len(pages)
                    pages.append(SourcePage(original, spec, kind))
                index = fields[kind] = page_ids[key]
                pages[index].qualities.add(quality)
                for frame in atlas["frames"][kind]:
                    x, y, w, h = rect = tuple(frame["rect"])
                    if frame["page"] != 0 or min(x, y) < 0 or min(w, h) < 1 or x + w > spec["width"] or y + h > spec["height"]:
                        raise ValueError(f"파츠 타일 범위 오류: {path}")
                    pages[index].tiles[rect] = None
            manifests[quality, relative] = path, fields
    return catalogs, manifests, pages


def repack_catalogs(sources, destination, *, max_side=4096):
    """필드·품질별 동일 타일을 공유하고 기존 프레임 참조와 변위 스케일을 보존한다."""
    import numpy as np

    destination = Path(destination).resolve()
    if destination.exists():
        raise FileExistsError(destination)
    if not sources or max_side < 4 or max_side % 4:
        raise ValueError("파츠 카탈로그와 4픽셀에 정렬된 페이지 제한이 필요하다.")
    catalogs, manifests, pages = _collect(sources)
    layouts = []
    for page in pages:
        pixels = page.pixels()
        for x, y, w, h in page.tiles:
            page.tiles[x, y, w, h] = w, h, sha256(pixels[y:y+h, x:x+w].tobytes()).digest()
        layout = _layout(set(page.tiles.values()), max_side)
        if layout is None:
            raise ValueError(f"파츠 아틀라스 한 페이지 제한 초과: {page.path}")
        layouts.append(layout)
    stats = {q: dict(before_bytes=0, after_bytes=0, pages_before=0, pages_after=0,
                     tiles_before=0, tiles_after=0, merged_pages=0) for q in catalogs}
    for page in pages:
        for quality in page.qualities:
            row = stats[quality]
            row["before_bytes"] += texture_payload_size(page.spec["codec"], page.spec["width"], page.spec["height"])
            row["pages_before"] += 1
            row["tiles_before"] += len(page.tiles)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="part-repack-", dir=destination.parent) as temporary:
        stage = Path(temporary) / destination.name
        (stage / "pages").mkdir(parents=True)
        packed_pages = {}
        for group_number, (indices, layout) in enumerate(_groups(pages, layouts, max_side)):
            width, height, rects = layout
            first = pages[indices[0]]
            codec = first.spec["codec"]
            size = texture_payload_size(codec, width, height)
            canvas = np.zeros((height, width, size // (width * height)), np.uint8)
            written = set()
            for index in indices:
                page = pages[index]
                pixels = page.pixels()
                for (x, y, w, h), tile in page.tiles.items():
                    if tile in written:
                        continue
                    nx, ny, _, _ = rects[tile]
                    canvas[ny-1:ny+h+1, nx-1:nx+w+1] = np.pad(pixels[y:y+h, x:x+w], ((1, 1), (1, 1), (0, 0)), mode="edge")
                    written.add(tile)
            file = f"pages/{group_number:04d}.bin"
            packed = zlib.compress(canvas.tobytes())
            (stage / file).write_bytes(packed)
            spec = dict(file=f"../../{file}", width=width, height=height, codec=codec, sha256=sha256(packed).hexdigest())
            for index in indices:
                packed_pages[index] = spec, rects
            for quality in first.qualities:
                row = stats[quality]
                row["after_bytes"] += size
                row["pages_after"] += 1
                row["tiles_after"] += len(rects)
                row["merged_pages"] += len(indices) - 1
        for quality, (source, catalog) in catalogs.items():
            final = destination / quality
            output = stage / quality
            (output / "atlases").mkdir(parents=True)
            paths = {}
            for relative in dict.fromkeys(rel for dirs in catalog["motions"].values() for rel in dirs.values()):
                path, fields = manifests[quality, relative]
                atlas = json.loads(path.read_text(encoding="utf-8"))
                name = paths[relative] = f"atlases/{len(paths):04d}.json"
                for kind, index in fields.items():
                    spec, rects = packed_pages[index]
                    atlas["pages"][kind] = [spec]
                    for frame in atlas["frames"][kind]:
                        frame["rect"] = rects[pages[index].tiles[tuple(frame["rect"])]]
                (output / name).write_text(json.dumps(atlas, separators=(",", ":")), encoding="utf-8")
            catalog["motions"] = {motion: {direction: paths[rel] for direction, rel in dirs.items()}
                                  for motion, dirs in catalog["motions"].items()}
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
