"""전투 수치 커널이 OpenBLAS의 시작 설정과 외부 재정의를 존중하는지 확인한다."""

import os
from pathlib import Path
import subprocess
import sys
from unittest import TestCase
from unittest.mock import patch

from ferrial_drive.combat import numeric_runtime


class CombatBlasTests(TestCase):
    def test_default_is_set_before_numpy_starts(self):
        options = {}
        with patch.object(numeric_runtime, "environ", options), patch.object(numeric_runtime, "modules", {}):
            numeric_runtime.configure_combat_blas()
        self.assertEqual(options, {"OPENBLAS_NUM_THREADS": "1"})

    def test_explicit_thread_settings_take_priority(self):
        for name in numeric_runtime.OPENBLAS_THREAD_SETTINGS:
            with self.subTest(name=name):
                options = {name: "4"}
                with patch.object(numeric_runtime, "environ", options), patch.object(numeric_runtime, "modules", {}):
                    numeric_runtime.configure_combat_blas()
                self.assertEqual(options, {name: "4"})

    def test_embedded_numpy_does_not_change_the_environment(self):
        options = {}
        with patch.object(numeric_runtime, "environ", options), patch.object(numeric_runtime, "modules", {"numpy": object()}):
            numeric_runtime.configure_combat_blas()
        self.assertEqual(options, {})

    def test_game_entry_modules_configure_before_first_numpy_import(self):
        # 설정은 NumPy를 불러오기 전에만 걸린다. 값이 남아 있으면 순서가 지켜진 것이다.
        root = Path(__file__).resolve().parents[2]
        environment = {name: value for name, value in os.environ.items()
                       if name not in numeric_runtime.OPENBLAS_THREAD_SETTINGS}
        for module in ("game.application", "ferrial_drive.combat.enemy_encounter",
                       "ferrial_drive.combat.movement_application"):
            with self.subTest(module=module):
                code = (f"import os, sys, {module}; assert 'numpy' in sys.modules; "
                        "print(os.environ.get('OPENBLAS_NUM_THREADS'))")
                result = subprocess.run([sys.executable, "-c", code], cwd=root, env=environment,
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), "1")
