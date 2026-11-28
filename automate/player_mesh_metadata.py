"""기존 전투 시간·부착점 데이터에서 이미지와 독립된 플레이어 런타임을 만든다."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ferrial_drive.assets.catalog import AssetCatalog, read_document
from ferrial_drive.rendering.part_motion_catalog import PartMotionCatalog


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def clips(catalog_path, retired):
    result = {}
    for definition in AssetCatalog.load(catalog_path).definitions.values():
        for name, clip in read_document(definition).mech.clips.items():
            if name.split("/")[0] not in retired:
                if name in result:
                    raise ValueError(f"클립 중복 {name}")
                result[name] = asdict(clip)
    return result


def export(config_path, atlas_path, output, asset_base=None):
    config = read(config_path)
    split = config["upper_lower"]
    retired = set(split.get("retired_motions", ()))
    base_dir = asset_base or config_path.parent
    resolve = lambda name: (base_dir / name).resolve()
    base = PartMotionCatalog(atlas_path)
    data = base.data
    projection = {name: data[name] for name in ("surface_camera", "size", "pixel_scale", "pivot_top_left")}
    motion_rows = {}
    for group in data["combat_groups"]:
        source = PartMotionCatalog((atlas_path.parent / group["catalog"]).resolve())
        for name in source.data["motions"]:
            if name in ("back_deploy", "missile"):
                continue
            px, py = source.data["pivot_top_left"]
            scale = source.data["pixel_scale"]
            bounds = []
            for index in range(8):
                _, direction = source.direction(name, str(index))
                clip = direction["clip"]
                crops = [part["crop"] for part in clip["parts"].values()]
                left, top = min(c[0] for c in crops), min(c[1] for c in crops)
                right, bottom = max(c[0] + c[2] for c in crops), max(c[1] + c[3] for c in crops)
                bounds.append([(left - px) * scale, (top - py) * scale, (right - left) * scale, (bottom - top) * scale])
            motion_rows[name] = {"duration_seconds": clip["duration_seconds"], "bounds": bounds,
                                 "reuse_lower": group.get("reuse_lower", False),
                                 "reuse_lower_while_moving": group.get("reuse_lower_while_moving", False)}
    data = {
        "version": 1, "projection": projection, "combat_motions": motion_rows,
        "movement": clips(resolve(config["presentation"]["asset"]), retired),
        "attacks": clips(resolve(config["combat"]["asset"]), retired),
    }
    pose = read(resolve(split["catalog"]))
    pose = {name: pose[name] for name in ("version", "type", "directions", "fps", "camera", "pixel_scale", "motions", "attachments")
            if name in pose}
    pose["motions"] = {name: {k: row[k] for k in ("loop", "frames", "source_frame_count")}
                       for name, row in pose["motions"].items()}
    lighting = resolve(split["pbr_lighting"])
    env = read(lighting)["environment"]["file"]
    paths = {
        "blade.json": resolve(config["sword_effects"]["trajectory"]),
        "sword_swap.json": resolve(config["swap_actions"]["sword_swap_trajectory"]),
        "ground.json": resolve(config["ground_effects"]["anchors"]),
        "muzzle.json": resolve(config["weapons"]["muzzle_tracks"]),
        "akimbo_muzzle.json": (atlas_path.parent / base.data["akimbo_muzzle_tracks"]).resolve(),
        "lighting.json": lighting,
        env: lighting.parent / env,
    }
    if any(not path.is_file() for path in paths.values()):
        raise FileNotFoundError([str(path) for path in paths.values() if not path.is_file()])
    output.mkdir(parents=True)
    for name, source in paths.items():
        shutil.copyfile(source, output / name)
    for name, content in (("metadata.json", data), ("attachments.json", pose)):
        (output / name).write_text(json.dumps(content, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(len(data["movement"]), len(data["attacks"]), len(motion_rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("atlas", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--asset-base", type=Path, help="백업 설정의 상대 경로 기준 디렉터리")
    args = parser.parse_args()
    export(args.config.resolve(), args.atlas.resolve(), args.output.resolve(), args.asset_base)


if __name__ == "__main__":
    main()
