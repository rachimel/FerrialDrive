"""군집 렌더 경로의 기본값·대체 조건·직접 지정을 확인한다."""

import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ferrial_drive.diagnostics.gpu_profile import _ACTIVE
from ferrial_drive.rendering import crowd_backend
from ferrial_drive.rendering.crowd_backend import REQUIRED_FUNCTIONS, resolve_crowd_backend


COMPLETE = SimpleNamespace(**{name: None for name in REQUIRED_FUNCTIONS})
VARIABLES = ("FDRIVE_CROWD_BACKEND", "FDRIVE_GPU_STAGE_PROBE", "FDRIVE_DRAW_API_PROBE")


class CrowdBackendTests(unittest.TestCase):
    def resolve(self, environment=None, module=COMPLETE, error=None):
        loader = patch.object(crowd_backend, "load_module", return_value=module, side_effect=error)
        with patch.dict(os.environ), loader, patch.object(crowd_backend, "_announce") as announce:
            for name in VARIABLES:
                os.environ.pop(name, None)
            os.environ.update(environment or {})
            return resolve_crowd_backend(), announce

    def assert_fallback(self, text, **options):
        (backend, reason), announce = self.resolve(**options)
        self.assertEqual(backend, "python")
        self.assertIn(text, reason)
        announce.assert_called_once_with(reason)

    def test_default_is_arrays(self):
        result, announce = self.resolve()
        self.assertEqual(result, ("arrays", None))
        announce.assert_not_called()

    def test_missing_or_stale_extension_falls_back(self):
        self.assert_fallback("불러올 수 없다", error=RuntimeError("확장 없음"))
        stale = SimpleNamespace(**{name: None for name in REQUIRED_FUNCTIONS if name != "pack_submit"})
        self.assert_fallback("pack_submit", module=stale)

    def test_python_probes_fall_back(self):
        self.assert_fallback("STAGE_PROBE", environment={"FDRIVE_GPU_STAGE_PROBE": "cpu"})
        self.assert_fallback("DRAW_API_PROBE", environment={"FDRIVE_DRAW_API_PROBE": "1"})
        token = _ACTIVE.set(object())
        try:
            self.assert_fallback("GL 인자 가드")
        finally:
            _ACTIVE.reset(token)

    def test_explicit_choice_is_never_replaced(self):
        for value in ("python", "cpp", "arrays"):
            result, announce = self.resolve({"FDRIVE_CROWD_BACKEND": value}, error=RuntimeError("확장 없음"))
            self.assertEqual(result, (value, None))
            announce.assert_not_called()
        with self.assertRaises(ValueError):
            self.resolve({"FDRIVE_CROWD_BACKEND": "gpu"})


if __name__ == "__main__":
    unittest.main()
