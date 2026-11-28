"""인접 GPU 단계의 합계, 비동기 회수와 CPU 전용 경로를 검사한다."""

from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ferrial_drive.diagnostics.gpu_stage_probe import GpuStageProbe, StageClock
from tests.automated.test_enemy_render_probe import FakeQueries


class StageProbeTests(unittest.TestCase):
    def owner(self):
        return SimpleNamespace(owner=SimpleNamespace(frames=4, instrumentation_ns=0,
                               app=SimpleNamespace(pico=None)), gpu=None)

    def test_adjacent_gpu_steps_telescope_and_unready_queries_are_not_read(self):
        fake = FakeQueries()
        with patch('ferrial_drive.diagnostics.enemy_render_probe.raw_bind_gl', fake.bind):
            probe = GpuStageProbe(self.owner(), 'normal')
        clock = StageClock(probe, 'compute', {'bytes': 128})
        clock.mark('upload')
        clock.mark('dispatch')
        clock.finish()
        probe.collect()
        self.assertEqual(fake.reads, 0)
        fake.ready = True
        probe.collect()
        result = probe.results[0]
        self.assertEqual(sum(result['gpu_stage_ns']), result['gpu_total_ns'])
        self.assertEqual(result['gpu_total_ns'], 4000)
        self.assertEqual(len(fake.deleted), 32)
        self.assertEqual(probe.pending, [])
        probe.close()
        self.assertEqual(len(fake.deleted), 32)

    def test_cpu_mode_does_not_create_gpu_queries(self):
        with patch('ferrial_drive.diagnostics.enemy_render_probe.raw_bind_gl') as bind:
            probe = GpuStageProbe(self.owner(), 'cpu')
            clock = StageClock(probe, 'color', {})
            clock.mark('draw')
            clock.finish()
            probe.collect()
        bind.assert_not_called()
        self.assertNotIn('gpu_stage_ns', probe.results[0])
        self.assertGreater(probe.overhead_ns, 0)

    def test_end_flush_is_only_emitted_for_compute_and_accounted_separately(self):
        fake = FakeQueries()
        from ferrial_drive.diagnostics.enemy_render_probe import GpuTimestamps
        with patch('ferrial_drive.diagnostics.enemy_render_probe.raw_bind_gl', fake.bind):
            timer = GpuTimestamps(None)
        called = []
        timer.boundary_flush = lambda: called.append('flush')
        with timer.scope(1, 'shared.compute'):
            pass
        with timer.scope(1, 'humanoid.color_pass'):
            pass
        self.assertEqual(called, ['flush'])
        self.assertGreater(timer.boundary_flush_ns, 0)
        self.assertGreaterEqual(timer.overhead_ns, timer.boundary_flush_ns)
        self.assertEqual(len(timer.cpu_intervals), 2)
        timer.close()


if __name__ == '__main__':
    unittest.main()
