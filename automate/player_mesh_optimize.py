"""Unreal 스킨 메시의 표면·가동부를 보존한 런타임 후보를 만든다."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.parse import unquote

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ferrial_drive.rendering.runtime_mesh import GltfAsset


def raw_array(asset, index):
    return asset.array(index, normalize=False)


def optimize_geometry(assets, module, ratio, error):
    data = bytearray()

    def append(array):
        array = np.ascontiguousarray(array)
        offset = len(data)
        data.extend(array.tobytes())
        return offset, array.nbytes

    inputs = []
    for asset in assets:
        for part in asset.data["meshes"][0]["primitives"]:
            attr = part["attributes"]
            normal = asset.array(attr["NORMAL"])
            uv = asset.array(attr["TEXCOORD_0"])
            joints = raw_array(asset, attr["JOINTS_0"])
            weights = asset.array(attr["WEIGHTS_0"])
            dominant = joints[np.arange(len(joints)), weights.argmax(axis=1)]
            inputs.append({
                "indices": append(raw_array(asset, part["indices"]).astype("<u4")),
                "positions": append(asset.array(attr["POSITION"]).astype("<f4")),
                "attributes": append(np.column_stack((normal, uv, weights)).astype("<f4")),
                "joints": append(dominant.astype("<u4")),
            })
    request = {"parts": inputs, "ratio": ratio, "error": error,
               "weights": [.008, .008, .008, .035, .035, .06, .06, .06, .06]}
    with TemporaryDirectory(prefix="fdrive-mesh-") as directory:
        directory = Path(directory)
        source, result, binary = (directory / name for name in ("request.json", "result.json", "input.bin"))
        source.write_text(json.dumps(request), encoding="utf-8")
        binary.write_bytes(data)
        subprocess.run(["node", str(Path(__file__).with_suffix(".mjs")), str(module), str(source), str(result),
                        str(binary)], check=True)
        return json.loads(result.read_text(encoding="utf-8")), result.with_suffix(".json.bin").read_bytes()


def write_mesh(asset, destination, results, payload, image_size):
    gltf = asset.data
    original_accessors = gltf["accessors"]
    buffer = bytearray()
    views = []
    accessors = []
    rows = []

    def store(array, source, target=None):
        buffer.extend(bytes((-len(buffer)) % 4))
        view = {"buffer": 0, "byteOffset": len(buffer), "byteLength": array.nbytes}
        if target:
            view["target"] = target
        entry = {"bufferView": len(views), "componentType": source["componentType"],
                 "type": source["type"], "count": len(array)}
        if source.get("normalized"):
            entry["normalized"] = True
        if "min" in source:
            entry["min"] = array.min(axis=0).tolist()
            entry["max"] = array.max(axis=0).tolist()
        buffer.extend(array.tobytes())
        accessors.append(entry)
        views.append(view)
        return len(accessors) - 1

    for part in gltf["meshes"][0]["primitives"]:
        reduction = next(results)
        offset = reduction["offset"]
        indices = np.frombuffer(payload, dtype="<u4", offset=offset, count=reduction["bytes"] // 4)
        unique, remap = np.unique(indices, return_inverse=True)
        old_indices = original_accessors[part["indices"]]["count"]
        part["indices"] = store(remap.astype("<u4")[:, None], {"componentType": 5125, "type": "SCALAR"}, 34963)
        for name, index in part["attributes"].items():
            part["attributes"][name] = store(raw_array(asset, index)[unique], original_accessors[index], 34962)
        rows.append({"material": gltf["materials"][part["material"]].get("name"),
                     "original": old_indices // 3, "candidate": len(indices) // 3,
                     "islands": reduction["islands"], "max_weighted_error": reduction["max_error"]})
    for skin in gltf["skins"]:
        index = skin["inverseBindMatrices"]
        skin["inverseBindMatrices"] = store(raw_array(asset, index), original_accessors[index])
    gltf["accessors"] = accessors
    gltf["bufferViews"] = views
    gltf["buffers"] = [{"byteLength": len(buffer), "uri": destination.with_suffix(".bin").name}]
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.with_suffix(".bin").write_bytes(buffer)
    for item in gltf.get("images", ()):
        original = asset.local_path(item["uri"])
        target = destination.parent / unquote(item["uri"])
        if target.exists():
            continue
        with Image.open(original) as image:
            if image.size != (image_size, image_size):
                image = image.resize((image_size, image_size), Image.Resampling.LANCZOS)
            image.save(target)
    destination.write_text(json.dumps(gltf, ensure_ascii=False), encoding="utf-8")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--module", type=Path, default=ROOT / "automate/workspace/runtime_mesh_tool/node_modules/meshoptimizer/meshopt_simplifier.js")
    parser.add_argument("--ratio", type=float, default=.14)
    parser.add_argument("--error-m", type=float, default=.012)
    parser.add_argument("--texture-size", type=int, choices=(256, 512), default=512)
    args = parser.parse_args()
    root, output = args.source.resolve(), args.output.resolve()
    if output.exists() or not 0 < args.ratio <= 1 or not 0 <= args.error_m <= .1:
        parser.error("새 출력 경로, 0~1의 비율, 0~0.1m의 오차가 필요하다.")
    catalog_path = root / "catalog.json"
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    meshes = dict.fromkeys(relative for group in catalog["meshes"].values() for relative in group)
    assets = [GltfAsset(root / relative) for relative in meshes]
    results, payload = optimize_geometry(assets, args.module.resolve(), args.ratio, args.error_m)
    rows = iter(results)
    output.mkdir(parents=True)
    report = {}
    for relative, asset in zip(meshes, assets, strict=True):
        report[relative] = write_mesh(asset, output / relative, rows, payload, args.texture_size)
    for relative in set(catalog["motions"].values()):
        source = root / relative
        target = output / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        asset = GltfAsset(source)
        for buffer in asset.data["buffers"]:
            shutil.copyfile(asset.local_path(buffer["uri"]), target.parent / unquote(buffer["uri"]))
    (output / "catalog.json").write_text(json.dumps(catalog, indent=2), encoding="utf-8")
    (output / "reduction.json").write_text(json.dumps({
        "source_catalog_sha256": hashlib.sha256(catalog_path.read_bytes()).hexdigest(),
        "source_mesh_sha256": {a.source.relative_to(root).as_posix(): hashlib.sha256(a.source.read_bytes()).hexdigest()
                               for a in assets},
        "target_ratio": args.ratio, "target_weighted_error": args.error_m, "texture_size": args.texture_size,
        "meshes": report}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(sum(row["original"] for group in report.values() for row in group), "->",
          sum(row["candidate"] for group in report.values() for row in group))


if __name__ == "__main__":
    main()
