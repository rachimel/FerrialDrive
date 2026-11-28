"""플레이어 메시 동작 로딩과 실패 시 자원 정리를 검사한다."""

from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from ferrial_drive.combat.movement_application import MovementApplication


class RuntimeMeshLoadingTests(unittest.TestCase):
    def setUp(self):
        self.app = MovementApplication.__new__(MovementApplication)
        self.app.pico = SimpleNamespace(fdrive_native_gl=object())
        self.app.world_smaa = None
        self.app.config = {"upper_lower": {"runtime_mesh": "catalog.json"}}
        self.app.relative_path = lambda value: Path(value)
        self.app.mesh_catalog_path = None
        self.app.mesh_texture_size = None
        self.app.mesh_data = SimpleNamespace(path=lambda name: Path(name), projection={},
                                             combat_motions={"combo_01": {}})
        self.app.required_part_motions = lambda: {"idle_loop"}
        self.app.timings = Mock()
        self.settings = SimpleNamespace(texture_quality="medium", upscale_aa="off")

    def test_complete_motion_catalog_is_returned(self):
        renderer = Mock()
        renderer.has_body_motion.return_value = True
        with patch("ferrial_drive.rendering.pico_runtime_mesh.PicoRuntimeMesh", return_value=renderer) as create:
            self.assertIs(self.app.load_player_mesh(self.settings), renderer)
        self.assertEqual({call.args[0] for call in renderer.has_body_motion.call_args_list},
                         {"idle_loop", "combo_01"})
        renderer.close.assert_not_called()
        create.assert_called_once()

    def test_missing_motion_releases_candidate_before_error(self):
        renderer = Mock()
        renderer.has_body_motion.side_effect = lambda name: name == "idle_loop"
        with patch("ferrial_drive.rendering.pico_runtime_mesh.PicoRuntimeMesh", return_value=renderer):
            with self.assertRaisesRegex(ValueError, "combo_01"):
                self.app.load_player_mesh(self.settings)
        renderer.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
