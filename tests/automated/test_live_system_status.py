"""Combat Test 상태 표시가 필요할 때만 DXGI를 조회하는지 창 없이 검사한다."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from ferrial_drive.diagnostics import live_system_status
from ferrial_drive.diagnostics.dxgi_memory import sample_if_pdh_missing
from ferrial_drive.diagnostics.live_system_status import LiveSystemStatus


class LiveSystemStatusTests(unittest.TestCase):
    def refresh(self, vram, dxgi=None):
        status = object.__new__(LiveSystemStatus)
        status.pico = SimpleNamespace(window=None, SDL_SetWindowTitle=Mock())
        status.title, status.cpu, status.gpu, status.fps = "제목", "CPU", "GPU", None
        status.gpu_memory = SimpleNamespace(sample=Mock(return_value=vram))
        status.dxgi_memory = SimpleNamespace(sample=Mock(return_value=dxgi or {}))
        with patch.object(live_system_status, "process_memory", return_value={"working_set_bytes": 2**20}):
            status.refresh()
        return status

    def test_pdh_values_skip_dxgi(self):
        for vram in ({"dedicated_bytes": 2 * 2**20, "shared_bytes": 3 * 2**20},
                     {"dedicated_bytes": 0, "shared_bytes": None},
                     {"shared_bytes": 2**20}):
            with self.subTest(vram=vram):
                status = self.refresh(vram)
                status.dxgi_memory.sample.assert_not_called()
                self.assertGreater(len(status.labels), 1)
                self.assertNotIn("GPU 메모리 미측정", status.labels)

    def test_missing_pdh_values_use_dxgi(self):
        status = self.refresh({"available": False}, {"local_bytes": 5 * 2**20})
        status.dxgi_memory.sample.assert_called_once_with()
        self.assertEqual(status.labels, ["RAM 1 MiB", "GPU 로컬 5 MiB"])

    def test_outside_frame_samples_always_query_dxgi(self):
        dxgi = SimpleNamespace(sample=Mock(return_value={"local_bytes": 1}))
        vram = {"dedicated_bytes": 2**20, "shared_bytes": 0}
        self.assertEqual(sample_if_pdh_missing(dxgi, vram), {})
        dxgi.sample.assert_not_called()
        self.assertEqual(sample_if_pdh_missing(dxgi, vram, always=True), {"local_bytes": 1})
        dxgi.sample.assert_called_once_with()

    def test_both_missing_reports_unmeasured(self):
        status = self.refresh({"available": False})
        self.assertEqual(status.labels, ["RAM 1 MiB", "GPU 메모리 미측정"])


if __name__ == "__main__":
    unittest.main()
