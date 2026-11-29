"""교전 전에 만드는 렌더 객체의 조건과 셰이더 준비 진행 알림을 창 없이 검사한다."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from ferrial_drive.combat.encounter_view import EncounterView
from ferrial_drive.rendering import enemy_shader_loader


class ShaderPreparationProgressTests(unittest.TestCase):
    def test_progress_is_reported_before_each_step_and_at_the_end(self):
        events = []
        steps = [lambda name=name: events.append(name) for name in "abc"]
        with patch.object(enemy_shader_loader, "_preparation_steps", return_value=steps):
            enemy_shader_loader.prepare_enemy_batch_shaders(
                None, None, humanoid=False, crowd=False,
                progress=lambda done, total: events.append((done, total)))
        self.assertEqual(events, [(0, 3), "a", (1, 3), "b", (2, 3), "c", (3, 3)])

    def test_progress_is_optional_and_empty_plan_still_completes(self):
        with patch.object(enemy_shader_loader, "_preparation_steps", return_value=[]):
            enemy_shader_loader.prepare_enemy_batch_shaders(None, None, humanoid=False, crowd=False)
            found = []
            enemy_shader_loader.prepare_enemy_batch_shaders(
                None, None, humanoid=False, crowd=False, progress=lambda *values: found.append(values))
        self.assertEqual(found, [(0, 0)])


class CombatObjectPreparationTests(unittest.TestCase):
    def make_view(self, *, native=True, compute=True, batched=True, atlas=True, instanced=True, humanoid=True):
        view = EncounterView.__new__(EncounterView)
        view.renderer = SimpleNamespace(pico=SimpleNamespace(**({"fdrive_native_gl": object()} if native else {})))
        view.compute_crowd_frame, view.batch_crowd_atlas = compute, batched
        view.crowd_atlas = Mock() if atlas else None
        view.humanoid_mesh = Mock(use_instances=instanced) if humanoid else None
        return view

    def test_prepares_compute_frame_and_humanoid_instances(self):
        view = self.make_view()
        view.prepare_combat_objects()
        view.crowd_atlas.ensure_compute_frame.assert_called_once_with()
        view.humanoid_mesh.prepare_instances.assert_called_once_with()

    def test_skips_objects_the_draw_path_would_not_use(self):
        for options in ({"native": False}, {"compute": False}, {"batched": False}):
            with self.subTest(**options):
                view = self.make_view(**options)
                view.prepare_combat_objects()
                view.crowd_atlas.ensure_compute_frame.assert_not_called()
        view = self.make_view(instanced=False)
        view.prepare_combat_objects()
        view.humanoid_mesh.prepare_instances.assert_not_called()
        self.make_view(atlas=False, humanoid=False).prepare_combat_objects()


if __name__ == "__main__":
    unittest.main()
