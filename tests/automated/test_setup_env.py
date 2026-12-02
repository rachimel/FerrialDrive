"""의존성 목록이 본편의 외부 import를 모두 담는지와 설치 스크립트의 안전 조건을 검사한다."""

import ast
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from automate import setup_env

# import 이름 → 배포 패키지 이름
DISTRIBUTIONS = {"pico2d": "pico2d", "sdl2": "pysdl2", "OpenGL": "pyopengl", "PIL": "pillow", "numpy": "numpy",
                 "numba": "numba", "llvmlite": "llvmlite", "orjson": "orjson",
                 "live2d": "live2d-py"}
# RenderDoc 안에서만 실행하는 진단 모듈
HOST_PROVIDED = {"renderdoc"}
# 저장소 안의 최상위 폴더
LOCAL_PACKAGES = {"ferrial_drive", "game", "automate", "Tools", "tests"}
# import하지 않고 다른 패키지가 쓰는 바이너리 배포
BINARY_ONLY = {"pysdl2-dll"}


def pinned_packages(path):
    rows = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.fullmatch(r"([A-Za-z0-9._-]+)==([A-Za-z0-9.]+)", line.strip())
        if match:
            rows[match[1].lower()] = match[2]
    return rows


def external_imports():
    files = [ROOT / "main.py", *(ROOT / "ferrial_drive").rglob("*.py"), *(ROOT / "game").rglob("*.py")]
    found = {}
    for path in files:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                names = [node.module]
            else:
                continue
            for name in names:
                root = name.split(".")[0]
                if root not in sys.stdlib_module_names and root not in LOCAL_PACKAGES:
                    found.setdefault(root, path.relative_to(ROOT))
    return found


class SetupEnvironmentTests(unittest.TestCase):
    def test_every_game_import_is_pinned_in_requirements(self):
        pinned = pinned_packages(ROOT / "requirements.txt")
        for module, example in external_imports().items():
            if module in HOST_PROVIDED:
                continue
            with self.subTest(module=module, file=str(example)):
                self.assertIn(module, DISTRIBUTIONS)
                self.assertIn(DISTRIBUTIONS[module], pinned)
        self.assertEqual({DISTRIBUTIONS[name] for name in setup_env.REQUIRED_MODULES}, set(pinned) - BINARY_ONLY)

    def test_older_requirement_entry_points_to_the_same_list(self):
        rows = [line for line in (ROOT / "requirements-ui.txt").read_text(encoding="utf-8").splitlines()
                if line and not line.startswith("#")]
        self.assertEqual(rows, ["-r requirements.txt"])
        for line in (ROOT / "requirements-tools.txt").read_text(encoding="utf-8").splitlines():
            if line.startswith("-r "):
                self.assertTrue((ROOT / line.removeprefix("-r ")).is_file(), line)

    def test_check_mode_never_installs_or_builds(self):
        with patch.object(setup_env, "install_packages") as install, \
                patch.object(setup_env, "build_extension") as build, \
                patch.object(setup_env, "report", return_value=True), patch.object(setup_env, "say"):
            self.assertEqual(setup_env.main(["--check"]), 0)
        install.assert_not_called()
        build.assert_not_called()

    def test_install_is_refused_outside_a_virtual_environment_or_on_another_python(self):
        for version, virtual in (((3, 13, 0), False), ((3, 14, 0), True)):
            with self.subTest(version=version, virtual=virtual), \
                    patch.object(setup_env.sys, "version_info", version), \
                    patch.object(setup_env, "in_virtual_environment", return_value=virtual), \
                    patch.object(setup_env, "install_packages") as install, patch.object(setup_env, "say"):
                self.assertEqual(setup_env.main([]), 1)
                install.assert_not_called()

    def test_native_build_runs_only_for_missing_extensions_and_survives_failure(self):
        present, absent = ROOT / "requirements.txt", ROOT / "output/does-not-exist.bin"
        extensions = (("a", "첫째", present, ""), ("b", "둘째", absent, ""))
        with patch.object(setup_env, "NATIVE_EXTENSIONS", extensions), patch.object(setup_env, "say"), \
                patch.object(setup_env.shutil, "which", return_value="cmake"), \
                patch.object(setup_env, "build_extension", return_value=False) as build:
            setup_env.prepare_native(rebuild=False)
            build.assert_called_once_with("b")
            build.reset_mock()
            setup_env.prepare_native(rebuild=True)
            self.assertEqual([call.args[0] for call in build.call_args_list], ["a", "b"])
        with patch.object(setup_env, "NATIVE_EXTENSIONS", extensions), patch.object(setup_env, "say"), \
                patch.object(setup_env.shutil, "which", return_value=None), \
                patch.object(setup_env, "build_extension") as build:
            setup_env.prepare_native(rebuild=True)
            build.assert_not_called()


if __name__ == "__main__":
    unittest.main()
