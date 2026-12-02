"""가상환경에 Python 의존성을 설치하고 네이티브 확장을 빌드한 뒤 실행 가능 상태를 확인한다.

저장소 루트의 `setup.bat`이 가상환경을 만든 뒤 그 Python으로 실행한다.
"""

from argparse import ArgumentParser
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig

ROOT = Path(__file__).resolve().parents[1]
SUPPORTED_PYTHON = (3, 13)
# 설치 뒤 불러와 확인할 모듈
REQUIRED_MODULES = ("pico2d", "sdl2", "OpenGL", "PIL", "numpy", "numba", "llvmlite", "orjson", "live2d")
AUDIO_LIBRARY = {"win32": "fdrive_audio.dll", "darwin": "libfdrive_audio.dylib"}.get(
    sys.platform, "libfdrive_audio.so")
# (자동화 경로, 설명, 산출물, 없을 때의 영향)
NATIVE_EXTENSIONS = (
    ("audio-engine", "오디오 엔진", ROOT / "automate/runtime/audio" / AUDIO_LIBRARY,
     "게임은 실행되지만 효과음과 타이틀 음악이 나오지 않는다."),
    ("render-batch", "C++ 군집 렌더 확장",
     ROOT / "automate/runtime/render_batch" / f"_fdrive_render_batch{sysconfig.get_config_var('EXT_SUFFIX')}",
     "게임은 Python 경로로 대신 실행하며 교전 CPU 시간이 늘 수 있다."),
)


def say(message=""):
    print(message, flush=True)


def in_virtual_environment():
    return sys.prefix != sys.base_prefix


def install_packages(requirements):
    say(f"\n[Python 의존성] {requirements.name} 설치")
    command = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-r", str(requirements)]
    return subprocess.run(command, cwd=ROOT).returncode == 0


def build_extension(route):
    return subprocess.run([sys.executable, str(ROOT / "automate/run.py"), route], cwd=ROOT).returncode == 0


def prepare_native(rebuild):
    """없는 확장만 빌드한다. 빌드에 실패해도 나머지 설치는 계속한다."""
    for route, title, artifact, _ in NATIVE_EXTENSIONS:
        say(f"\n[네이티브 확장] {title}")
        if artifact.is_file() and not rebuild:
            say(f"  이미 있다: {artifact.relative_to(ROOT)}  (다시 빌드: --rebuild-native)")
            continue
        if shutil.which("cmake") is None:
            say("  CMake가 PATH에 없어 건너뛴다. CMake 3.20 이상과 Visual Studio의 "
                "'C++를 사용한 데스크톱 개발'을 설치한 뒤 다시 실행한다.")
            continue
        if not build_extension(route):
            say("  빌드에 실패했다. 위 출력과 C/C++ 빌드 도구 설치를 확인한다.")


def missing_modules(modules=REQUIRED_MODULES):
    """별도 프로세스에서 불러오지 못한 모듈 이름을 돌려준다."""
    code = ("import importlib,sys\n"
            "failed=[]\n"
            "for name in sys.argv[1:]:\n"
            "    try: importlib.import_module(name)\n"
            "    except Exception: failed.append(name)\n"
            "print('MISSING:'+','.join(failed))")
    result = subprocess.run([sys.executable, "-c", code, *modules], capture_output=True, text=True,
                            errors="replace", cwd=ROOT)
    line = next((row for row in result.stdout.splitlines() if row.startswith("MISSING:")), None)
    if line is None:
        return list(modules)
    return [name for name in line.removeprefix("MISSING:").split(",") if name]


def report():
    """확인 결과를 출력하고 필수 의존성이 모두 있으면 True를 돌려준다."""
    say("\n[확인 결과]")
    version = ".".join(map(str, sys.version_info[:3]))
    say(f"  Python {version}: {sys.executable}")
    missing = missing_modules()
    for name in REQUIRED_MODULES:
        say(f"  {'없음' if name in missing else '확인'}  {name}")
    for _, title, artifact, effect in NATIVE_EXTENSIONS:
        if artifact.is_file():
            say(f"  확인  {title} (파일 존재)")
        else:
            say(f"  없음  {title} — {effect}")
    if not (ROOT / "data/source").is_dir():
        say("\n  게임 에셋(data/)은 저장소에 없다. 에셋 없이 실행할 때는 --demo를 사용한다.")
    return not missing


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="설치·빌드 없이 현재 상태만 확인한다.")
    parser.add_argument("--tools", action="store_true", help="제작 도구 의존성까지 설치한다.")
    parser.add_argument("--skip-native", action="store_true", help="네이티브 확장 빌드를 건너뛴다.")
    parser.add_argument("--rebuild-native", action="store_true", help="이미 있는 네이티브 확장도 다시 빌드한다.")
    args = parser.parse_args(argv)

    if sys.version_info[:2] != SUPPORTED_PYTHON:
        say(f"확인한 환경은 Python {'.'.join(map(str, SUPPORTED_PYTHON))}이다. 현재 버전에서는 설치하지 않는다.")
        if not args.check:
            return 1
    if not args.check:
        if not in_virtual_environment():
            say("시스템 Python에는 설치하지 않는다. setup.bat 또는 가상환경의 Python으로 실행한다.")
            return 1
        requirements = ROOT / ("requirements-tools.txt" if args.tools else "requirements.txt")
        if not install_packages(requirements):
            say("\nPython 의존성 설치에 실패했다. 위 pip 출력을 확인한다.")
            return 1
        if not args.skip_native:
            prepare_native(args.rebuild_native)
    ready = report()
    if ready:
        python = Path(sys.executable)
        shown = python.relative_to(ROOT) if python.is_relative_to(ROOT) else python
        say(f"\n실행: {shown} main.py")
    else:
        say("\n필수 의존성이 빠져 있다.")
    return 0 if ready else 1


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    raise SystemExit(main())
