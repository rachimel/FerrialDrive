"""공개 사각형 수치로 독립 파츠 보간·깊이 합성을 시연한다. Unreal 렌더는 수행하지 않는다."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def run(request, output):
    import numpy as np
    from PIL import Image
    from ferrial_drive.rendering.part_composition import compose_depth_layers, interpolate_depth_layer
    data = json.loads(request.read_text(encoding="utf-8"))
    if output.exists():
        raise FileExistsError(output)
    output.mkdir(parents=True)
    width, height = data["size"]
    layers = []
    for part in data["parts"]:
        colors, depths = [], []
        for rect, depth in zip((part["from"], part["to"]), part["depth_cm"]):
            color = np.zeros((height, width, 4), dtype=np.float32)
            distance = np.full((height, width), np.inf, dtype=np.float32)
            x, y, right, bottom = rect
            color[y:bottom, x:right] = part["color"]
            distance[y:bottom, x:right] = depth
            colors.append(color)
            depths.append(distance)
        forward = np.empty((height, width, 2), dtype=np.float32)
        forward[:] = [part["to"][0] - part["from"][0], part["to"][1] - part["from"][1]]
        layers.append((colors, depths, forward))
    for index, phase in enumerate(data["phases"]):
        surfaces = [interpolate_depth_layer(a, b, forward, -forward, da, db, phase)
                    for (a, b), (da, db), forward in layers]
        result = compose_depth_layers(surfaces)
        np.testing.assert_allclose(result[data["probe_y"], data["probe_x"]], data["expected_probe"][index])
        image = Image.fromarray(np.rint(np.clip(result, 0, 1) * 255).astype(np.uint8))
        image.resize((width * 12, height * 12), Image.Resampling.NEAREST).save(output / f"phase_{index}.png")
    report = {"phases": data["phases"], "probe_passed": True,
              "scope": "numeric rectangles through actual CPU interpolation/composition; no Unreal or game assets"}
    (output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.request.resolve(), args.output.resolve())
