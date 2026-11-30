"""PyOpenGL 호출별 오류 검사의 전환과 로딩 확인을 창 없이 검사한다."""

import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest

from ferrial_drive.gl_error_check import (ENVIRONMENT, automated_check_run, configure,
                                          per_call_check_active, raise_if_gl_error)
from ferrial_drive.diagnostics.benchmark_report import render_report


ROOT = Path(__file__).resolve().parents[2]
PROBE = """
import ferrial_drive
from OpenGL import GL
from ferrial_drive.gl_error_check import per_call_check_active
print(per_call_check_active())
"""


class GlErrorCheckTests(unittest.TestCase):
    def active_in_new_process(self, value):
        # 설정은 OpenGL.GL의 첫 import에서만 적용되므로 값마다 새 프로세스를 쓴다.
        environment = {key: item for key, item in os.environ.items() if key != ENVIRONMENT}
        if value is not None:
            environment[ENVIRONMENT] = value
        completed = subprocess.run([sys.executable, "-c", PROBE], cwd=ROOT, env=environment,
                                   capture_output=True, text=True, check=True)
        return completed.stdout.strip().splitlines()[-1]

    def test_package_import_applies_setting_to_actual_gl_calls(self):
        try:
            import OpenGL  # noqa: F401
        except ImportError:
            self.skipTest("PyOpenGL이 없다.")
        # 검사 밖의 새 프로세스는 게임과 같은 기본값을 쓴다.
        self.assertEqual([self.active_in_new_process(value) for value in (None, "1", "0")],
                         ["False", "True", "False"])

    def test_this_automated_run_checks_gl_calls_unless_overridden(self):
        try:
            from OpenGL import GL  # noqa: F401
        except ImportError:
            self.skipTest("PyOpenGL이 없다.")
        self.assertTrue(automated_check_run())
        self.assertIs(per_call_check_active(), os.environ.get(ENVIRONMENT) != "0")

    def test_only_test_runners_and_check_files_enable_the_default(self):
        def entry(path=None, module=None):
            return SimpleNamespace(__file__=None if path is None else str(ROOT / path),
                                   __spec__=None if module is None else SimpleNamespace(name=module))

        self.assertTrue(automated_check_run(entry(module="unittest.__main__")))
        for path in ("tests/automated/test_x.py", "tests/rendering/test_y.py"):
            self.assertTrue(automated_check_run(entry(path)), path)
        for path in ("game/application.py", "tests/combat_test_v1_5.py", "tests/hardware_profile_benchmark.py",
                     "ferrial_drive/rendering/canvas.py"):
            self.assertFalse(automated_check_run(entry(path)), path)
        self.assertFalse(automated_check_run(entry(module="ferrial_drive.diagnostics.gl_error_check_ab")))
        self.assertFalse(automated_check_run(entry()))

    def test_environment_value_overrides_the_default(self):
        try:
            import OpenGL
        except ImportError:
            self.skipTest("PyOpenGL이 없다.")
        previous = OpenGL.ERROR_CHECKING
        self.addCleanup(setattr, OpenGL, "ERROR_CHECKING", previous)
        game = SimpleNamespace(__file__=str(ROOT / "game/application.py"), __spec__=None)
        self.assertEqual([configure(environ, main=game) for environ in
                          ({}, {ENVIRONMENT: ""}, {ENVIRONMENT: "1"}, {ENVIRONMENT: "0"})],
                         [False, False, True, False])

    def test_load_check_raises_only_for_reported_error(self):
        raise_if_gl_error(SimpleNamespace(glGetError=lambda: 0), "정상")
        with self.assertRaisesRegex(RuntimeError, r"타깃\): 0x0505"):
            raise_if_gl_error(SimpleNamespace(glGetError=lambda: 0x505), "타깃")

    def test_report_shows_recorded_state(self):
        for result, label in (({"pyopengl_per_call_error_check": True}, "켬"),
                              ({"pyopengl_per_call_error_check": False}, "끔"), ({}, "미확인")):
            self.assertIn(f"| PyOpenGL 호출별 오류 검사 | {label} |", render_report(result))


if __name__ == "__main__":
    unittest.main()
