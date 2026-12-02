"""scene.json의 패스를 차례로 실행해 레이어 PSD·미리보기·보고서를 만든다.

python Tools/adv_background/build.py --scene 경로/scene.json [--until 패스id] [--width 1920] [--threads 8] [--full-check]
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from Tools.adv_background.scene import SceneContext, load_pass_functions, load_scene  # noqa: E402


def output_paths(config, out_dir=None):
    out = Path(out_dir) if out_dir else config["_root"] / config.get("output", {}).get("dir", "out")
    template = config.get("output", {}).get("name", "{scene_id}_v{version:02d}")
    name = template.format(scene_id=config["scene_id"], version=int(config["version"]))
    return out, name


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run(scene_path, until=None, width=None, threads=None, out_dir=None, full_check=False, quiet=False):
    config = load_scene(scene_path)
    steps = load_pass_functions(config)
    ids = [step_id for step_id, _ in steps]
    if until is not None and until not in ids:
        raise SystemExit(f"--until {until}: 없는 패스다. 패스: {', '.join(ids)}")
    out, name = output_paths(config, out_dir)
    psd_path, preview_path, report_path = out / f"{name}.psd", out / f"{name}_preview.png", out / f"{name}_report.json"
    if until is None and any(path.exists() for path in (psd_path, preview_path, report_path)):
        raise SystemExit(f"{name}이 이미 있다. 이전 판은 덮어쓰지 않는다: scene.json의 version을 올린다.")

    context = SceneContext(config, width, threads)
    timings = []
    start = time.perf_counter()
    try:
        for step_id, function in steps:
            before, t0 = len(context.layers), time.perf_counter()
            function(context)
            timings.append({"id": step_id, "layers_added": len(context.layers) - before,
                            "seconds": round(time.perf_counter() - t0, 3)})
            if step_id == until:
                break
        context.stack.guides_last()
        flat = context.stack.composite()
        out.mkdir(parents=True, exist_ok=True)
        if until is not None:
            step_path = out / f"{name}_until_{until}.png"
            flat.save(step_path)
            if not quiet:
                print(json.dumps({"preview_only": str(step_path), "passes": timings}, ensure_ascii=False, indent=2))
            return 0
        from Tools.adv_background.psd_io import verify_psd, write_psd   # psd-tools는 저장할 때만 필요
        size = (context.camera.width, context.camera.height)
        flat.save(preview_path)
        groups = write_psd(psd_path, context.layers, flat, size)
        check = verify_psd(psd_path, context.layers, flat, size, context.workers, full_check)
        report = {
            "scene_id": config["scene_id"], "version": config["version"], "size_px": list(size),
            "groups": groups, "check": check, "passes": timings,
            "seconds_total": round(time.perf_counter() - start, 3),
            "sha256": {"psd": sha256(psd_path), "preview": sha256(preview_path)},
        }
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        if not quiet:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if check["ok"] else 1
    finally:
        context.workers.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scene", required=True, type=Path, help="scene.json 경로")
    parser.add_argument("--until", help="이 패스까지만 실행하고 중간 화면 PNG만 저장한다")
    parser.add_argument("--width", type=int, help="출력 가로 화소(기본: scene.json의 output_width)")
    parser.add_argument("--threads", type=int, help="합성·축소·대조 스레드 수")
    parser.add_argument("--out-dir", type=Path, help="출력 폴더(기본: scene.json의 output.dir)")
    parser.add_argument("--full-check", action="store_true", help="psd-tools 재합성까지 대조한다(느림)")
    args = parser.parse_args()
    raise SystemExit(run(args.scene, args.until, args.width, args.threads, args.out_dir, args.full_check))


if __name__ == "__main__":
    main()
