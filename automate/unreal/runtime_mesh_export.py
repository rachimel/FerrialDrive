"""저장된 Unreal 메시와 동작을 런타임 비교용 glTF로 출력한다."""

import json
import os
from pathlib import Path
import traceback

import unreal


ROOT = Path(__file__).resolve().parents[2]


def export_assets(request):
    output = (ROOT / request["output"]).resolve()
    if not output.is_relative_to(ROOT / "output") or output.exists():
        raise ValueError("output 아래 새 메시 출력 경로가 필요하다.")
    assets = request["assets"]
    if not assets or any(not name.isascii() or not name.replace("_", "").isalnum() for name in assets):
        raise ValueError("각 출력 에셋에 영문·숫자·밑줄로 식별자를 지정해야 한다.")
    output.mkdir(parents=True)
    summary = {}
    for name, asset_path in assets.items():
        asset = unreal.load_asset(asset_path)
        animation = isinstance(asset, unreal.AnimSequence)
        if not animation and not isinstance(asset, unreal.SkeletalMesh):
            raise ValueError(f"SkeletalMesh 또는 AnimSequence가 필요하다. {asset_path}")
        options = unreal.GLTFExportOptions()
        options.export_vertex_skin_weights = True
        options.export_animation_sequences = animation
        options.export_preview_mesh = False
        options.use_mesh_quantization = False
        options.export_uniform_scale = 0.01
        if not request.get("bake_materials", True):
            options.bake_material_inputs = unreal.GLTFMaterialBakeMode.DISABLED
        target = output / (name + ".gltf")
        messages = unreal.GLTFExporter.export_to_gltf(asset, str(target), options, set())
        if not target.is_file():
            raise RuntimeError(f"glTF 출력에 실패했다. {asset_path} {messages}")
        data = json.loads(target.read_text(encoding="utf-8"))
        primitives = [primitive for mesh in data.get("meshes", ()) for primitive in mesh["primitives"]]
        summary[name] = {
            "source": asset.get_path_name(),
            "gltf": target.name,
            "primitives": len(primitives),
            "triangles": sum(data["accessors"][p["indices"]]["count"] // 3 for p in primitives),
            "materials": len(data.get("materials", ())),
            "images": len(data.get("images", ())),
            "skins": len(data.get("skins", ())),
            "animations": [len(clip["channels"]) for clip in data.get("animations", ())],
        }
        if animation and not summary[name]["animations"]:
            raise ValueError(f"동작 채널이 없는 출력이다. {asset_path}")
        unreal.log(f"[FDrive] 메시·동작 출력 완료 {name}")
    return {"output": request["output"], "assets": summary,
            "output_bytes": sum(path.stat().st_size for path in output.rglob("*") if path.is_file())}


if __name__ == "__main__":
    request = json.loads(Path(os.environ["FD_UNITS_REQUEST"]).read_text(encoding="utf-8-sig"))
    report = ROOT / request["report"]
    try:
        report.write_text(json.dumps(export_assets(request), indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        report.with_suffix(".error.txt").write_text(traceback.format_exc(), encoding="utf-8")
    unreal.SystemLibrary.quit_editor()
