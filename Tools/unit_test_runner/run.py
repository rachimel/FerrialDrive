"""Zed 터미널 등에서 테스트 .py 하나를 실행하는 진입점."""

import argparse
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from unit_test_runner.gui import run_gui
from unit_test_runner.processes import run_file


def main(argv=None):
    parser = argparse.ArgumentParser(description="독립 테스트 .py를 Pico2D 창에서 실행한다.")
    parser.add_argument("test_file", type=Path, nargs="?", help="테스트 .py 경로. 생략하면 파일 탐색 GUI 실행")
    parser.add_argument("--frames", type=int, default=None, help="자동 확인용 최대 프레임 수")
    parser.add_argument("--preset", help="테스트의 실행 선택지 ID")
    parser.add_argument("--hardware-benchmark", action="store_true", help="지원하는 테스트에서 하드웨어 벤치마크로 실행")
    args = parser.parse_args(argv)
    if args.frames is not None and args.frames <= 0:
        parser.error("--frames는 양수여야 한다.")
    if args.test_file is None:
        if args.preset is not None or args.hardware_benchmark:
            parser.error("--preset·--hardware-benchmark에는 테스트 파일 경로가 필요하다.")
        run_gui(frame_limit=args.frames)
        return 0
    else:
        return run_file(args.test_file, frame_limit=args.frames, preset=args.preset,
                        hardware_benchmark=args.hardware_benchmark)


if __name__ == "__main__":
    raise SystemExit(main())
