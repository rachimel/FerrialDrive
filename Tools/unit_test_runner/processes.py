"""테스트 코드를 부모에 import하지 않는 실행 계획·프로세스 수명 관리."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
from uuid import uuid4

from .entrypoints import (
    RunPreset, entrypoint_from_tree, read_test_source, run_presets_from_tree,
    supports_hardware_benchmark_from_tree, supports_mute_from_tree,
)


@dataclass(frozen=True)
class LaunchPlan:
    path: Path
    command: tuple[str, ...]
    presets: tuple[RunPreset, ...] = ()
    supports_mute: bool = False
    supports_hardware_benchmark: bool = False
    environment: tuple[tuple[str, str], ...] = ()


def split_extra_options(text):
    """앞쪽의 대문자 `이름=값`은 환경 변수, 그 뒤는 명령 인자로 나눈다. 셸은 거치지 않는다."""
    lexer = shlex.shlex(text, posix=True)
    # Windows 경로의 역슬래시와 #을 글자 그대로 둔다.
    lexer.whitespace_split, lexer.escape, lexer.commenters = True, "", ""
    try:
        tokens = list(lexer)
    except ValueError:
        raise ValueError("추가 옵션의 따옴표가 닫히지 않았다.") from None
    if any("\0" in token for token in tokens):
        raise ValueError("추가 옵션에 사용할 수 없는 문자가 있다.")
    environment = {}
    position = 0
    for token in tokens:
        match = re.fullmatch(r"([A-Z_][A-Z0-9_]*)=(.*)", token)
        if not match:
            break
        environment[match[1]] = match[2]
        position += 1
    arguments = tokens[position:]
    if arguments and not arguments[0].startswith("-"):
        raise ValueError(f"추가 옵션은 대문자 이름=값 또는 -로 시작하는 인자다: {arguments[0]}")
    return tuple(environment.items()), tuple(arguments)


def prepare_test(path: Path, frame_limit=None, *, preset=None, mute=False, hardware_benchmark=False,
                 extra="") -> LaunchPlan:
    path = Path(path).resolve()
    if not path.is_file() or path.suffix.lower() != ".py":
        raise ValueError("실행할 테스트 .py 파일이 필요하다.")
    if frame_limit is not None and (not isinstance(frame_limit, int) or frame_limit <= 0):
        raise ValueError("프레임 제한은 양수 정수여야 한다.")
    tree = read_test_source(path)
    entrypoint_from_tree(tree)
    presets = run_presets_from_tree(tree)
    supports_mute = supports_mute_from_tree(tree)
    supports_hardware_benchmark = supports_hardware_benchmark_from_tree(tree)
    if mute and not supports_mute:
        raise ValueError("선택한 테스트는 무음 옵션을 지원하지 않는다.")
    if hardware_benchmark and not supports_hardware_benchmark:
        raise ValueError("선택한 테스트는 하드웨어 벤치마크 옵션을 지원하지 않는다.")
    selected = next((item for item in presets if item.preset_id == preset), None)
    if preset is not None and selected is None:
        raise ValueError("선택한 실행 옵션이 없다. 파일을 다시 확인한다.")
    # 프로세스마다 다른 캐시 경로를 쓰고 -B로 쓰기를 막아 기존 pyc도 읽지 않는다.
    cache_prefix = Path(tempfile.gettempdir()) / f"unit-test-cache-{uuid4().hex}"
    command = [sys.executable, "-B", "-X", f"pycache_prefix={cache_prefix}", str(path)]
    if selected is not None:
        command.extend(selected.arguments)
    if mute and (selected is None or "--mute" not in selected.arguments):
        command.append("--mute")
    if hardware_benchmark:
        command.append("--hardware-benchmark")
    environment, arguments = split_extra_options(extra)
    # 직접 입력한 인자는 선택지 뒤에 두어 같은 옵션을 덮어쓸 수 있게 한다.
    command.extend(arguments)
    if frame_limit is not None:
        command.extend(("--frames", str(frame_limit)))
    return LaunchPlan(path, tuple(command), tuple(item for item in presets if not item.cli_only),
                      supports_mute, supports_hardware_benchmark, environment)


def child_environment(extra=()):
    environment = os.environ.copy()
    environment.update(extra)
    environment["PYTHONUTF8"] = "1"
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    return environment


class RunningTest:
    def __init__(self, process, output):
        self.process = process
        self.output = output
        self.closed = False

    @classmethod
    def start(cls, plan: LaunchPlan):
        output = tempfile.TemporaryFile(mode="w+b")
        try:
            process = subprocess.Popen(
                list(plan.command), cwd=plan.path.parent, env=child_environment(plan.environment),
                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), shell=False)
        except BaseException:
            output.close()
            raise
        return cls(process, output)

    def poll(self):
        return self.process.poll()

    def output_tail(self):
        self.output.seek(0, os.SEEK_END)
        length = self.output.tell()
        self.output.seek(max(0, length - 8192))
        return self.output.read().decode("utf-8", errors="replace").strip()

    def close(self):
        if self.closed:
            return
        if self.process.poll() is None:
            try:
                self.process.terminate()
            except ProcessLookupError:
                pass
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=2)
        self.output.close()
        self.closed = True


def run_file(path: Path, frame_limit=None, *, preset=None, hardware_benchmark=False) -> int:
    plan = prepare_test(path, frame_limit, preset=preset, hardware_benchmark=hardware_benchmark)
    # CLI도 별도 프로세스를 사용하며 예외·중단 시 소유한 자식만 정리한다.
    with subprocess.Popen(list(plan.command), cwd=plan.path.parent,
                          env=child_environment(plan.environment), shell=False) as process:
        try:
            return process.wait()
        except BaseException:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
            raise
