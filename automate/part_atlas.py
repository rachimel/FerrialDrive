"""독립 파츠 하나를 기존 패킹·색상 규격과 GPU 깊이 합성 입력으로 준비한다."""

import argparse
import json
from pathlib import Path
import sys
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def make_demo(destination):
    import numpy as np
    from PIL import Image
    from ferrial_drive.rendering.motion_vectors import encode_vector
    data = json.loads((ROOT / "samples/unreal_pipeline/independent_parts/rectangles.json").read_text())
    width, height = data["size"]
    catalog = {"version": 1, "type": "independent_part_motion", "size": data["size"], "pivot": [width / 2, height / 2],
               "pixel_scale": 1, "parts": ["body", "lower_body"], "clips": {}}
    clip = {"direction": 0, "fps": 2, "duration_seconds": 1, "loop": False, "source_frame_count": 2,
            "anchors": [{"waist": [0, 0, 100]} for _ in range(3)], "parts": {}}
    for name, part in zip(catalog["parts"], data["parts"]):
        folder = destination / name
        folder.mkdir(parents=True)
        names = []
        delta = [(part["to"][i] - part["from"][i]) / 2 for i in range(2)]
        for index, phase in enumerate(data["phases"]):
            rect = [round(a + (b - a) * phase) for a, b in zip(part["from"], part["to"])]
            x, y, right, bottom = rect
            color = np.zeros((height, width, 4), np.uint8)
            color[y:bottom, x:right] = np.rint(np.array(part["color"]) * 255).astype(np.uint8)
            depth = np.full((height, width), np.inf, "<f4")
            depth[y:bottom, x:right] = part["depth_cm"][0] + (part["depth_cm"][1] - part["depth_cm"][0]) * phase
            energy = np.zeros_like(color)
            energy[..., 3] = color[..., 3]
            Image.fromarray(color).save(folder / f"color_{index:03}.png")
            Image.fromarray(energy).save(folder / f"energy_{index:03}.png")
            (folder / f"depth_{index:03}.f32.zlib").write_bytes(zlib.compress(depth.tobytes()))
            for label, direction in (("forward", 1), ("backward", -1)):
                (folder / f"{label}_{index:03}.rgba").write_bytes(encode_vector(*(value * direction for value in delta)) * (width * height))
            names.append({"color": f"color_{index:03}.png", "energy": f"energy_{index:03}.png", "depth": f"depth_{index:03}.f32.zlib"})
        pairs = []
        for index in range(2):
            filename = f"pair_{index:03}.json"
            pair = {"schema_version": 1, "size_pixels": [width, height], "duration_seconds": .5,
                    "origin": "top_left", "vector_units": "pixels_per_pair", "vector_encoding": "signed16_rgba_x64",
                    "image_a": names[index]["color"], "image_b": names[index + 1]["color"],
                    "forward_a_to_b": f"forward_{index:03}.rgba", "backward_b_to_a": f"backward_{index + 1:03}.rgba"}
            (folder / filename).write_text(json.dumps(pair), encoding="utf-8")
            pairs.append(filename)
        (folder / "clip.json").write_text(json.dumps({"schema_version": 1, "pairs": pairs}), encoding="utf-8")
        clip["parts"][name] = {"clip": name + "/clip.json", "crop": [0, 0, width, height],
                               "space": "upper" if name == "body" else "lower", "frames": names}
    catalog["clips"]["demo/d0"] = clip
    path = destination / "part_catalog.json"
    path.write_text(json.dumps(catalog), encoding="utf-8")
    return path


def build_motion_profiles(catalog, destination, *, direction_capture, aliases, jobs, max_side):
    """동작별 원본을 만든 뒤 세 품질의 전체 플레이어 카탈로그를 연결한다."""
    from concurrent.futures import ThreadPoolExecutor
    from ferrial_drive.rendering.part_motion_atlas import build_motion, merge_motion_catalogs, rescale_motion

    if jobs < 1 or destination.exists():
        raise ValueError("양수 작업자 수와 새 품질 출력 폴더가 필요하다.")
    rows = json.loads(catalog.read_text(encoding="utf-8"))["clips"]
    motions = sorted({name.rsplit("/", 1)[0] for name in rows})
    if not motions:
        raise ValueError("품질을 생성할 동작이 없다.")
    qualities = ("high", "medium", "low")
    destination.mkdir(parents=True)

    def prepare(name):
        folder = destination / "motions" / name
        high = folder / "high"
        build_motion(catalog, name, high, max_side=max_side, direction_capture=direction_capture, vector_divisor=2)
        for quality in qualities[1:]:
            rescale_motion(high / "catalog.json", folder / quality, quality)

    with ThreadPoolExecutor(max_workers=jobs) as executor:
        for _ in executor.map(prepare, motions):
            pass
    for quality in qualities:
        sources = [destination / "motions" / name / quality / "catalog.json" for name in motions]
        merge_motion_catalogs(sources, destination / quality / "catalog.json", aliases=aliases)


def attach_motion_groups(base, registry, destination):
    """기존 아틀라스와 추가 파츠 페이지를 같은 품질 인덱스에서 조회한다."""
    base, destination = base.resolve(), destination.resolve()
    if destination.parent != base.parent or destination.exists():
        raise ValueError("기존 아틀라스 옆의 새 인덱스 경로가 필요하다.")
    data = json.loads(base.read_text(encoding="utf-8-sig"))
    groups = json.loads(registry.read_text(encoding="utf-8-sig"))
    seen = set()
    for group in groups:
        path = (base.parent / group["catalog"]).resolve()
        if not path.is_relative_to(base.parent.parent):
            raise ValueError("추가 동작 페이지는 기존 아틀라스 폴더 내부에 있어야 한다.")
        member = json.loads(path.read_text(encoding="utf-8-sig"))
        names = set(member["motions"])
        if member["quality"] != data["quality"] or names & seen:
            raise ValueError("추가 동작의 품질을 맞추고 중복 동작을 제거해야 한다.")
        if group.get("reuse_base_motion") and not names <= data["motions"].keys():
            raise ValueError("공유할 원본 동작이 기존 아틀라스에 없다.")
        seen.update(names)
    data["combat_groups"] = groups
    destination.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path)
    parser.add_argument("--merge", nargs="+", type=Path, help="동작별 GPU 카탈로그를 단일 재생 카탈로그 파일로 연결")
    parser.add_argument("--attach-groups", type=Path, help="기존 아틀라스에 연결할 파츠 그룹 JSON")
    parser.add_argument("--aliases", type=Path, help="병합 카탈로그에서 같은 동작으로 해석할 이름")
    parser.add_argument("--part-spaces", type=Path, help="병합 카탈로그의 동작별 상하체 파츠 귀속")
    parser.add_argument("--motion", default="combo_02")
    parser.add_argument("--all-motion-profiles", action="store_true", help="전체 동작의 100·75·50% 카탈로그 제작")
    parser.add_argument("--rescale", choices=("medium", "low"))
    parser.add_argument("--quantize-vectors", type=Path, nargs="+", help="기존 품질별 GPU 벡터를 RG8로 변환")
    parser.add_argument("--repack", type=Path, nargs="+", help="기존 파츠 아틀라스를 1px 여백과 동일 타일 공유로 재패킹")
    parser.add_argument("--compress-colors", type=Path, nargs="+", help="파츠 아틀라스 색상 페이지 블록 압축")
    parser.add_argument("--self-contained", action="store_true", help="배포 아틀라스에 압축 외의 페이지도 함께 포함")
    parser.add_argument("--color-codec", choices=("oodle", "ktx"), help="Oodle BC7 또는 KTX2 UASTC")
    parser.add_argument("--codec-config", type=Path, default=ROOT / "automate/texture_compare.local.json")
    parser.add_argument("--jobs", type=int, default=4, help="색상 인코딩 작업자 수")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--part-pages", type=Path, help="기존 BC7 파츠 카탈로그를 파츠별 페이지로 재패킹한다.")
    parser.add_argument("--part-page-order", choices=("motion", "direction", "part"), default="motion")
    parser.add_argument("--color-sharing", type=Path, help="파츠 페이지에 적용할 보수적 컬러 타일 공유 분석 JSON")
    parser.add_argument("--legacy-catalog", type=Path)
    parser.add_argument("--direction-capture", type=Path, help="인접 방향 대응에 사용할 원래 Unreal 출력 정보")
    parser.add_argument("--vector-divisor", type=int, choices=(1, 2), default=1, help="벡터 해상도의 축별 축소 배수")
    parser.add_argument("--compact-energy", action="store_true", help="채널 편차가 2/255 이내인 마스크를 단일 채널로 저장")
    parser.add_argument("--max-side", type=int, default=4096)
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args()
    if args.attach_groups:
        if not args.catalog:
            parser.error("--attach-groups에는 기존 --catalog가 필요하다.")
        attach_motion_groups(args.catalog, args.attach_groups, args.output)
        raise SystemExit(0)
    if args.self_contained and not args.compress_colors:
        parser.error("--self-contained는 --compress-colors와 함께 사용한다.")
    if args.all_motion_profiles:
        if (not args.catalog or not args.direction_capture or args.merge or args.rescale or args.demo or args.repack
                or args.quantize_vectors or args.compress_colors or args.part_pages or args.legacy_catalog):
            parser.error("--all-motion-profiles에는 파츠 카탈로그와 방향 캡처 원본을 지정한다.")
        aliases = json.loads(args.aliases.read_text(encoding="utf-8-sig")) if args.aliases else None
        build_motion_profiles(args.catalog, args.output, direction_capture=args.direction_capture,
                              aliases=aliases, jobs=args.jobs, max_side=args.max_side)
        raise SystemExit(0)
    if args.color_sharing and not (args.part_pages and args.part_page_order == "part"):
        parser.error("--color-sharing은 --part-pages 및 --part-page-order part와 함께 사용한다.")
    if args.part_pages is not None:
        if args.catalog or args.merge or args.demo or args.rescale or args.repack or args.quantize_vectors or args.compress_colors:
            parser.error("--part-pages는 다른 제작 모드와 함께 사용할 수 없다.")
        def progress(name, count):
            print(f"{count:3} {name}", flush=True)

        if args.part_page_order == "part":
            from ferrial_drive.rendering.part_atlas_shared import repack_by_part
            stats = repack_by_part(args.part_pages, args.output, color_sharing=args.color_sharing, progress=progress)
        else:
            from ferrial_drive.rendering.part_atlas_pages import repack_catalog
            stats = repack_catalog(args.part_pages, args.output, order=args.part_page_order, progress=progress)
        print(json.dumps(stats))
        raise SystemExit(0)
    if args.color_codec and not args.compress_colors:
        parser.error("--color-codec는 --compress-colors와 함께 사용한다.")
    if args.compress_colors:
        other_modes = (args.catalog, args.merge, args.demo, args.rescale, args.repack, args.quantize_vectors)
        if not args.color_codec or any(other_modes):
            parser.error("--compress-colors는 --color-codec와 함께 독립 실행한다.")
        from ferrial_drive.rendering.part_atlas_compression import compress_color_catalogs
        config = json.loads(args.codec_config.read_text(encoding="utf-8-sig"))
        key = "oodle_library" if args.color_codec == "oodle" else "ktx_executable"

        def progress(done, total):
            if done == 1 or done % 40 == 0 or done == total:
                print(f"{args.color_codec} {done}/{total}", file=sys.stderr, flush=True)

        result = compress_color_catalogs(args.compress_colors, args.output, codec=args.color_codec,
                                         encoder_path=config[key], max_side=args.max_side,
                                         jobs=args.jobs, progress=progress, self_contained=args.self_contained)
        print(json.dumps(result))
        raise SystemExit(0)
    if args.repack:
        if args.catalog or args.merge or args.demo or args.rescale or args.quantize_vectors:
            parser.error("--repack은 단독 변환 모드다.")
        from ferrial_drive.rendering.part_atlas_repack import repack_catalogs
        print(json.dumps(repack_catalogs(args.repack, args.output, max_side=args.max_side)))
        raise SystemExit(0)
    if args.quantize_vectors:
        if args.catalog or args.merge or args.demo or args.rescale:
            parser.error("--quantize-vectors는 단독 변환 모드다.")
        from ferrial_drive.rendering.part_vector_quantization import quantize_catalogs
        print(json.dumps(quantize_catalogs(args.quantize_vectors, args.output)))
        raise SystemExit(0)
    from ferrial_drive.rendering.part_motion_atlas import build_motion, merge_motion_catalogs, rescale_motion
    if args.rescale:
        if not args.catalog or args.merge or args.demo:
            parser.error("--rescale은 --catalog와 함께 사용한다.")
        rescale_motion(args.catalog, args.output, args.rescale)
        raise SystemExit(0)
    if args.merge:
        if args.catalog or args.demo:
            parser.error("--merge는 --catalog 또는 --demo와 같이 쓸 수 없다.")
        aliases = json.loads(args.aliases.read_text(encoding="utf-8")) if args.aliases else None
        spaces = json.loads(args.part_spaces.read_text(encoding="utf-8")) if args.part_spaces else None
        result = merge_motion_catalogs(args.merge, args.output, aliases=aliases, part_spaces=spaces)
        print(json.dumps({"motions": list(result["motions"])}))
        raise SystemExit(0)
    if args.demo:
        if args.output.exists():
            raise FileExistsError(args.output)
        source = make_demo(args.output / "source")
        output, motion = args.output / "gpu", "demo"
    elif args.catalog is not None:
        source, output, motion = args.catalog, args.output, args.motion
    else:
        parser.error("--catalog, --merge 또는 --demo가 필요하다.")
    data = build_motion(source, motion, output, max_side=args.max_side, legacy_catalog=args.legacy_catalog,
                        direction_capture=args.direction_capture, vector_divisor=args.vector_divisor,
                        compact_energy=args.compact_energy)
    print(json.dumps(data["statistics"]))
