"""기존 PBR 캡처에서 시각이 가변적인 키 포즈 아틀라스를 제작한다."""

import argparse
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import zlib

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ferrial_drive.rendering.atlas_json import read_atlas_json
from ferrial_drive.rendering.motion_atlas import UniqueFrames, pack_items
from ferrial_drive.rendering.part_motion_atlas import COMPACT_DEPTH_ENCODING, DEPTH_MAX
from ferrial_drive.rendering.part_motion_catalog import PartMotionCatalog
from ferrial_drive.rendering.part_pbr import COAT_CHANNELS
from ferrial_drive.rendering.part_vector_quantization import relative_to
from ferrial_drive.rendering.texture_codecs import OodleEncoder, texture_payload_size, unpack_payload


POSE_FPS = 60
DEFAULT_ERROR_PIXELS = 1.5
MAX_KEY_SPAN = 4
MAX_FLOW_PATH_PIXELS = 8
FRAME_FIELDS = {"color": "color", "energy": "energy", "depth": "depth", "material": "material", "coat": "coat"}


def select_keys(proxy, motion, count, fps, pixels_per_cm, error_pixels, *, max_key_span=MAX_KEY_SPAN):
    """본 위치와 회전의 화면 오차가 큰 시각은 키로 남긴다."""
    track = proxy["clips"][motion]
    samples = np.rint(np.arange(count) * track["hz"] / fps).astype(int)
    poses = np.asarray(track["poses"], dtype=np.float64)[samples]
    bounds = np.asarray(proxy["bounds"], dtype=np.float64)
    radii = np.linalg.norm(np.abs(bounds).max(axis=1), axis=1) * pixels_per_cm
    positions = poses[..., :3] * pixels_per_cm
    rotations = poses[..., 3:]
    rotations = rotations / np.linalg.norm(rotations, axis=-1, keepdims=True)
    keys = [0]
    while keys[-1] < count - 1:
        first = keys[-1]
        for last in range(min(first + max_key_span, count - 1), first, -1):
            if last == first + 1:
                break
            fraction = (np.arange(1, last - first) / (last - first))[:, None, None]
            between = slice(first + 1, last)
            expected = positions[first] + fraction * (positions[last] - positions[first])
            translation_error = np.linalg.norm(expected - positions[between], axis=-1)
            a, b = rotations[first], rotations[last]
            b = b * np.where(np.sum(a * b, axis=-1, keepdims=True) < 0, -1, 1)
            expected_rotation = a + fraction * (b - a)
            expected_rotation /= np.linalg.norm(expected_rotation, axis=-1, keepdims=True)
            dot = np.sum(expected_rotation * rotations[between], axis=-1)
            rotation_error = 2 * radii * np.sqrt(np.maximum(0, 1 - dot * dot))
            if np.all(translation_error + rotation_error <= error_pixels):
                break
        keys.append(last)
    return keys


def read_page(page, directory):
    path = (directory / page["file"]).resolve()
    packed = path.read_bytes()
    if sha256(packed).hexdigest() != page["sha256"]:
        raise ValueError(f"파츠 페이지 해시 불일치: {path}")
    width, height = page["width"], page["height"]
    pixels, bc7 = unpack_payload(page["codec"], packed, width, height)
    if bc7:
        return np.frombuffer(pixels, np.uint8).reshape((height + 3) // 4, (width + 3) // 4, 16)
    return np.frombuffer(pixels, np.uint8).reshape(height, width, -1)


class TilePage:
    def __init__(self, codec):
        self.codec = codec
        self.pool = UniqueFrames()
        self.items = []
        self.references = {}

    def retain(self, source, frame, index):
        if index in self.references:
            return self.references[index]
        x, y, width, height = frame["rect"]
        if self.codec == "bc7_zlib":
            # 기존 BC7의 한 블록을 RGBA 네 픽셀로 옮겨 배치한다.
            tile = source[y//4:(y+height+3)//4, x//4:(x+width+3)//4]
            rows, cols = tile.shape[:2]
            pixels = tile.reshape(rows, cols, 2, 2, 4).transpose(0, 2, 1, 3, 4)
            slot = self.pool.add(pixels.tobytes(), cols * 2, rows * 2)
            entry = (slot, (x % 4, y % 4, width, height), {})
            self.items.append(entry)
            new = len(self.items) - 1
        else:
            metadata = {"flow_step": frame["flow_step"]} if "flow_step" in frame else {}
            new = self.add(source[y:y+height, x:x+width], metadata)
        self.references[index] = new
        return new

    def add(self, pixels, metadata):
        height, width, channels = pixels.shape
        rgba = np.zeros((height, width, 4), np.uint8)
        rgba[..., :channels] = pixels
        slot = self.pool.add(rgba.tobytes(), width, height)
        self.items.append((slot, None, metadata))
        return len(self.items) - 1

    def write(self, directory, manifest, channels, *, bc7_encoder=None):
        bc7 = self.codec == "bc7_zlib"
        pages, positions = pack_items(self.pool.items, max_side=2048 if bc7 else 4096, padding=0,
                                      alignment=2 if bc7 else 4 if bc7_encoder else 1, compact=True)
        page, = pages
        width, height = page.width, page.height
        raw = np.frombuffer(page.pixels, np.uint8).reshape(height, width, 4)
        if bc7:
            raw = raw.reshape(height//2, 2, width//2, 2, 4).transpose(0, 2, 1, 3, 4)
            width, height = width * 2, height * 2
        else:
            raw = raw[..., :channels]
        codec = "bc7_zlib" if bc7_encoder else self.codec
        pixels = raw.tobytes()
        if bc7_encoder:
            pixels = bc7_encoder.bc7(pixels, width, height, rdo_lambda=0)
        payload = zlib.compress(pixels)
        digest = sha256(payload).hexdigest()
        target = directory / f"{codec}-{width}x{height}-{digest}.bin"
        if not target.is_file():
            target.write_bytes(payload)
        frames = []
        for slot, block, metadata in self.items:
            rect = positions[slot]["rect"]
            if block:
                dx, dy, w, h = block
                rect = [rect[0] * 2 + dx, rect[1] * 2 + dy, w, h]
            frames.append(dict(page=0, rect=rect, **metadata))
        spec = dict(file=relative_to(target, manifest.parent), codec=codec, sha256=digest, width=width, height=height)
        return spec, frames


def fit_flow_curve(path, end):
    """중간 변위를 끝 변위에 사영해 단조 Hermite 곡선의 양끝 기울기를 구한다."""
    squared_length = float(np.sum(end * end))
    if squared_length < 1e-6:
        return [1, 1]
    time = np.arange(1, len(path) + 1) / (len(path) + 1)
    progress = np.asarray([np.sum(value * end) / squared_length for value in path])
    basis = np.stack((time * (1 - time)**2, -time**2 * (1 - time)), axis=1)
    # 중간 표본이 하나여도 등속해에 가까운 기울기를 선택한다.
    slopes = np.linalg.lstsq(np.vstack((basis, .02 * np.eye(2))),
                            np.r_[progress - (3 - 2 * time) * time**2, .02, .02], rcond=None)[0]
    slopes = np.maximum(0, slopes)
    return (slopes / max(1, slopes.sum() / 3)).tolist()


def compact_depth(raster):
    """RGB24 깊이를 16비트로 양자화하고 유효도 채널을 유지한다."""
    high, middle, low, valid = raster.astype(np.uint32).transpose(2, 0, 1)
    depth = ((high << 16) | (middle << 8) | low).astype(np.uint64)
    depth16 = ((depth * 65535 + DEPTH_MAX // 2) // DEPTH_MAX).astype(np.uint16)
    return np.stack((depth16 >> 8, depth16 & 255, valid), axis=-1).astype(np.uint8)


def compose_flow(vectors, tiles, *, hermite=False):
    """한 파츠의 인접 RG8 변위를 따라 키 사이의 변위를 합성한다."""
    _, _, width, height = tiles[0]["rect"]
    gy, gx = np.mgrid[:height, :width].astype(np.float32)
    total = np.zeros((height, width, 2), dtype=np.float32)
    path = []
    for index, tile in enumerate(tiles):
        x, y, w, h = tile["rect"]
        if (width, height) != (w, h):
            raise ValueError("파츠 벡터 타일의 픽셀 단위가 프레임 사이에 달라졌다.")
        steps = np.asarray(tile["flow_step"], np.float32)
        field = (vectors[y:y+h, x:x+w].astype(np.float32) - 128) * steps
        px, py = np.clip(gx + total[..., 0], 0, width - 1), np.clip(gy + total[..., 1], 0, height - 1)
        x0, y0 = px.astype(np.intp), py.astype(np.intp)
        x1, y1 = np.minimum(x0 + 1, width - 1), np.minimum(y0 + 1, height - 1)
        fx, fy = (px - x0)[..., None], (py - y0)[..., None]
        top = field[y0, x0] + fx * (field[y0, x1] - field[y0, x0])
        bottom = field[y1, x0] + fx * (field[y1, x1] - field[y1, x0])
        total += top + fy * (bottom - top)
        if hermite and index + 1 < len(tiles):
            path.append(total.copy())
    steps = np.abs(total).max(axis=(0, 1)) / 127
    codes = 128 + np.rint(total / np.where(steps > 0, steps, 1))
    metadata = {"flow_step": steps.tolist()}
    if path:
        metadata["flow_curve"] = fit_flow_curve(path, total)
    return codes.astype(np.uint8), metadata


def preserve_large_transforms(catalog, directions, keys, *, max_flow_path=MAX_FLOW_PATH_PIXELS):
    """본 검사에서 놓치는 검·가동부의 화면 이동도 키 선택에 반영한다."""
    if all(last == first + 1 for first, last in zip(keys, keys[1:])):
        return keys
    retained = set(keys)
    for _, relative in directions:
        path = catalog.source.parent / relative
        atlas = read_atlas_json(path)
        rows = atlas["pages"]["vector"]
        if len(rows) != 1 or rows[0]["codec"] != "rg8_zlib":
            raise ValueError("단일 RG8 벡터 페이지가 필요하다.")
        vectors = read_page(rows[0], path.parent)
        frames = atlas["frames"]["vector"]
        distance_cache = {}

        def distance(index, crop):
            key = index, crop
            if key not in distance_cache:
                tile = frames[index]
                x, y, width, height = tile["rect"]
                scale = np.asarray(tile["flow_step"], np.float32) * np.asarray(crop) / (width, height)
                codes = vectors[y:y+height, x:x+width].astype(np.float32) - 128
                distance_cache[key] = np.percentile(np.linalg.norm(codes * scale, axis=-1), 90)
            return distance_cache[key]

        parts = tuple(atlas["clip"]["parts"].values())
        for first, last in zip(keys, keys[1:]):
            if last == first + 1:
                continue
            lengths = []
            for part in parts:
                crop = tuple(part["crop"][2:])
                lengths.append([max(distance(part["frames"][i]["forward"], crop),
                                    distance(part["frames"][i + 1]["backward"], crop))
                                for i in range(first, last)])
            path_lengths = np.asarray(lengths).T
            traveled = np.zeros(len(parts))
            for index, step in enumerate(path_lengths, first):
                if index in retained:
                    traveled.fill(0)
                traveled += step
                if (traveled > max_flow_path).any():
                    retained.add(index)
                    traveled = step.copy()
    return sorted(retained)


def sparsify_direction(atlas, source, target, coat_target, keys, page_root, sizes, *,
                       hermite=False, depth16=False, bc7_encoder=None):
    clip = atlas["clip"]
    if "keyframe_seconds" in clip:
        raise ValueError("기존 캡처 표본을 가진 아틀라스가 필요하다.")
    tables = atlas["frames"]
    pages = {kind: rows[0] for kind, rows in atlas["pages"].items()}
    if pages["vector"]["codec"] != "rg8_zlib" or any(len(rows) != 1 for rows in atlas["pages"].values()):
        raise ValueError("단일 페이지의 RG8 PBR 벡터가 필요하다.")
    rasters = {kind: read_page(page, source.parent) for kind, page in pages.items()}
    packed = {kind: TilePage(page["codec"]) for kind, page in pages.items()}
    if depth16:
        rasters["depth"] = compact_depth(rasters["depth"])
        packed["depth"] = TilePage("rgb8_zlib")
        clip["depth_encoding"] = COMPACT_DEPTH_ENCODING

    def retain(kind, index):
        return packed[kind].retain(rasters[kind], tables[kind][index], index)

    def flow(indices):
        if len(indices) == 1:
            return retain("vector", indices[0])
        return packed["vector"].add(*compose_flow(rasters["vector"], [tables["vector"][i] for i in indices],
                                                  hermite=hermite))

    for part in clip["parts"].values():
        frames = part["frames"]
        selected = []
        for index, key in enumerate(keys):
            frame = dict(frames[key])
            for field, kind in FRAME_FIELDS.items():
                if field in frame:
                    frame[field] = retain(kind, frame[field])
            next_key = keys[index + 1] if index + 1 < len(keys) else key + 1
            previous_key = keys[index - 1] if index else key - 1
            frame["forward"] = flow([frames[i]["forward"] for i in range(key, next_key)])
            frame["backward"] = flow([frames[i]["backward"] for i in range(key, previous_key, -1)])
            selected.append(frame)
        part["frames"] = selected

    clip["keyframe_seconds"] = [key / clip["fps"] for key in keys[:-1]] + [clip["duration_seconds"]]
    for kind, tile_page in packed.items():
        manifest = coat_target if kind == "coat" else target
        folder = page_root / "coat" / "pages" if kind == "coat" else page_root / "pages"
        spec, frames = tile_page.write(folder, manifest, rasters[kind].shape[-1],
                                       bc7_encoder=bc7_encoder if kind == "energy" else None)
        atlas["pages"][kind], tables[kind] = [spec], frames
        for accounting, row, path in ((sizes[0], pages[kind], source), (sizes[1], spec, manifest)):
            accounting[(path.parent / row["file"]).resolve(), row["sha256"]] = texture_payload_size(
                row["codec"], row["width"], row["height"])

    if coat_target:
        coat = {"page": atlas["pages"].pop("coat")[0], "frames": tables.pop("coat"),
                "parts": {name: [frame.pop("coat") for frame in part["frames"]]
                          for name, part in clip["parts"].items()}}
        write_json(coat_target, coat)
    write_json(target, atlas)


def write_json(path, document):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def build_sparse_atlas(source, destination, *, motion_names=None, error_pixels=DEFAULT_ERROR_PIXELS,
                       max_key_span=MAX_KEY_SPAN, max_flow_path=MAX_FLOW_PATH_PIXELS, hermite=False,
                       depth16=False, bc7_library=None, preserve_motions=()):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if destination.exists():
        raise FileExistsError(destination)
    catalog = PartMotionCatalog(source)
    if (catalog.paged or not catalog.pbr or not isfinite(error_pixels) or error_pixels <= 0
            or max_key_span < 1 or not isfinite(max_flow_path) or max_flow_path <= 0):
        raise ValueError("방향별 PBR 아틀라스와 양수 화면 오차가 필요하다.")
    bc7_encoder = OodleEncoder(bc7_library) if bc7_library else None
    root = catalog.data
    source_motions = root["motions"]
    if motion_names and not set(motion_names) <= source_motions.keys():
        raise ValueError("원본에 없는 모션을 지정했다.")
    preserve_motions = set(preserve_motions)
    if preserve_motions - source_motions.keys():
        raise ValueError("원본에 없는 모션의 기존 키 선택을 요청했다.")
    groups = {}
    for motion, directions in source_motions.items():
        groups.setdefault(tuple(sorted(directions.items())), []).append(motion)
    scale = root["size"][0] / root["surface_camera"]["width_cm"]
    destination.parent.mkdir(parents=True, exist_ok=True)
    motions, coat_members, statistics = {}, {}, {}
    sizes = {}, {}
    with TemporaryDirectory(prefix="part-sparse-", dir=destination.parent) as temporary:
        stage = Path(temporary).resolve() / destination.name
        (stage / "pages").mkdir(parents=True)
        if catalog.coat_members:
            (stage / "coat/pages").mkdir(parents=True)
        for directions, aliases in groups.items():
            if motion_names and not set(aliases).intersection(motion_names):
                continue
            motion = aliases[0]
            reference = read_atlas_json(source.parent / directions[0][1])["clip"]
            count = len(reference["anchors"])
            preserve = bool(preserve_motions.intersection(aliases))
            keys = select_keys(root["shadow_proxy"], motion, count, reference["fps"], scale,
                               DEFAULT_ERROR_PIXELS if preserve else error_pixels,
                               max_key_span=MAX_KEY_SPAN if preserve else max_key_span)
            keys = preserve_large_transforms(catalog, directions, keys,
                                             max_flow_path=MAX_FLOW_PATH_PIXELS if preserve else max_flow_path)
            result = {}
            for direction_index, (direction, relative) in enumerate(directions):
                path = source.parent / relative
                atlas = catalog._read_direction(relative, path)
                if len(atlas["clip"]["anchors"]) != count or atlas["clip"]["fps"] != reference["fps"]:
                    raise ValueError(f"방향마다 원본 표본이 다르다: {motion}/{direction}")
                target = stage / "atlases" / f"{len(statistics):03d}-{direction_index}.json"
                coat_target = stage / "coat" / "directions" / target.name if catalog.coat_members else None
                sparsify_direction(atlas, path, target, coat_target, keys, stage, sizes, hermite=hermite and not preserve,
                                   depth16=depth16, bc7_encoder=bc7_encoder)
                name = result[direction] = target.relative_to(stage).as_posix()
                if coat_target:
                    coat_members[name] = coat_target.relative_to(stage / "coat").as_posix()
            for alias in aliases:
                motions[alias] = result
            statistics[motion] = {"source_frames": count, "keys": keys, "directions": len(result)}
        root["motions"] = motions
        root["shared_pose_fps"] = POSE_FPS
        if depth16:
            root["depth_encoding"] = COMPACT_DEPTH_ENCODING
        if hermite:
            root["hermite_flow"] = True
        root["shadow_proxy"]["clips"] = {key: root["shadow_proxy"]["clips"][key] for key in motions}
        for field in ("part_spaces", "direction_correspondence_by_motion"):
            if field in root:
                root[field] = {key: row for key, row in root[field].items() if key in motions}
        for field in ("statistics", "source", "members", "shadow_sources"):
            root.pop(field, None)
        if coat_members:
            root["coat_index"] = "coat/index.json"
            write_json(stage / root["coat_index"], {"channels": COAT_CHANNELS, "members": coat_members})
        report = {"source_sha256": sha256(source.read_bytes()).hexdigest(), "error_pixels": error_pixels,
                  "max_key_span": max_key_span, "max_flow_path": max_flow_path, "hermite": hermite,
                  "depth16": depth16, "surface_bc7": bc7_encoder is not None,
                  "preserve_motions": sorted(preserve_motions),
                  "source_texture_bytes": sum(sizes[0].values()), "sparse_texture_bytes": sum(sizes[1].values()),
                  "motions": statistics}
        write_json(stage / "catalog.json", root)
        write_json(stage / "statistics.json", report)
        stage.rename(destination)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--motion", action="append", help="대조할 모션 이름. 생략하면 전체를 변환한다.")
    parser.add_argument("--error-pixels", type=float, default=DEFAULT_ERROR_PIXELS)
    parser.add_argument("--max-key-span", type=int, default=MAX_KEY_SPAN)
    parser.add_argument("--max-flow-path", type=float, default=MAX_FLOW_PATH_PIXELS)
    parser.add_argument("--hermite", action="store_true", help="키 사이의 벡터 위상에 Hermite 기울기를 저장한다.")
    parser.add_argument("--preserve-motion", action="append", default=[],
                        help="지정한 모션은 기존 키 선택 기준과 선형 벡터 위상을 유지한다.")
    parser.add_argument("--depth16", action="store_true", help="깊이 16비트와 유효도 8비트를 저장한다.")
    parser.add_argument("--surface-bc7-library", type=Path, help="노멀·발광 페이지를 인코딩할 로컬 Oodle DLL.")
    args = parser.parse_args()
    print(json.dumps(build_sparse_atlas(args.catalog, args.output, motion_names=args.motion,
                                        error_pixels=args.error_pixels, max_key_span=args.max_key_span,
                                        max_flow_path=args.max_flow_path, hermite=args.hermite, depth16=args.depth16,
                                        bc7_library=args.surface_bc7_library, preserve_motions=args.preserve_motion)))


if __name__ == "__main__":
    main()
