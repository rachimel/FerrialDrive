"""고정 버전 miniaudio 재생 라이브러리를 빌드하고 런타임에 설치한다."""
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def main():
    build = ROOT / "output/build/audio_engine"
    subprocess.run(["cmake", "-S", ROOT / "automate/audio_engine", "-B", build,
                    "-DCMAKE_BUILD_TYPE=Release"], check=True)
    subprocess.run(["cmake", "--build", build, "--config", "Release"], check=True)
    subprocess.run(["cmake", "--install", build, "--config", "Release", "--prefix",
                    ROOT / "automate/runtime/audio"], check=True)


if __name__ == "__main__":
    main()
