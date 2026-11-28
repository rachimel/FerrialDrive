"""현재 Python용 C++ 군집 준비·제출 후보를 빌드한다."""

from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main():
    build = ROOT / "output/build/render_batch"
    subprocess.run(["cmake", "-S", ROOT / "automate/render_batch", "-B", build,
                    f"-DPython_EXECUTABLE={sys.executable}"], check=True)
    subprocess.run(["cmake", "--build", build, "--config", "Release"], check=True)
    subprocess.run(["cmake", "--install", build, "--config", "Release", "--prefix",
                    ROOT / "automate/runtime/render_batch"], check=True)


if __name__ == "__main__":
    main()
