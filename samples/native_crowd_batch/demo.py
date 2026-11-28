"""공개 수치 데이터로 C++ 군집 패킹의 동일성과 CPU 비용을 확인한다."""

import argparse
from pathlib import Path
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ferrial_drive.diagnostics.timing import TimingRecorder
from ferrial_drive.rendering.crowd_compute_frame import CrowdComputeFrame
from ferrial_drive.rendering.native_crowd_batch import load_module


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "output/performance/native_crowd_demo.json")
    args = parser.parse_args()
    module = load_module()
    storage = module.create()
    streams = {("sample", "move", "s"): (0, 8, 32, -80)}
    runs = [[] for _ in range(4)]
    for i in range(1000):
        enemy = SimpleNamespace(profile=SimpleNamespace(kind="sample", hit_radius_pixels=18.), alive=i % 7 != 0)
        runs[i // 250].append((float(i % 43), float(i % 71), enemy, SimpleNamespace(scale=.75), ("move", "s", i / 60), None))
    frame = CrowdComputeFrame.__new__(CrowdComputeFrame)
    frame.cpp_batch = None
    frame.body_streams = streams
    captured = []
    def capture(seeds, spans, count, bounds):
        captured[:] = seeds.tobytes(), spans.tobytes()
    frame._dispatch = capture
    frame.prepare(runs, 1.25, True, (0., 0., 1920., 1080.), sort_shadows=True)
    module.prepare_submit(storage, runs, streams, 1.25, True, True, None, None, None)
    if module.snapshot(storage) != tuple(captured):
        raise AssertionError("입력 패킹 불일치")
    frame._dispatch = lambda *args: None
    recorder = TimingRecorder(enabled=True, session="native-crowd-packing-only")
    # 교차 순서. GPU 제출·실제 EnemyView 속성 접근·전체 프레임 비용과 구분한다.
    functions = {
        "python": lambda: frame.prepare(runs, 1.25, True, (0., 0., 1920., 1080.), sort_shadows=True),
        "cpp": lambda: module.prepare_submit(storage, runs, streams, 1.25, True, True, None, None, None),
    }
    for index, name in enumerate(("python", "cpp", "cpp", "python")):
        result = recorder.benchmark(f"{index}_{name}", functions[name], iterations=200, repeat=3, warmup=20)
        print(name, round(result["median_batch_mean_ns"] / 1e6, 4), "ms/call")
    recorder.write_json(args.output)


if __name__ == "__main__":
    main()
