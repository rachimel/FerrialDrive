"""ADV 씬 점프의 요약 데이터와 진행 상태를 검사한다."""

import json
import tempfile
import unittest
from pathlib import Path

from ferrial_drive.adv_campaign import AdvCampaign
from ferrial_drive.adv_scene import AdvPlayback, AdvScene
from ferrial_drive.ui.adv_application import AdvApplication
from ferrial_drive.ui.adv_jump_panel import CANCEL_BUTTON, CONFIRM_BUTTON, PANEL


CAMPAIGN = Path(__file__).resolve().parents[2] / "docs" / "tutorial" / "campaign.json"


def jump_app(campaign):
    scene = campaign.routes["scene_01"].scene
    app = AdvApplication("ko", mute=True, scene=scene, scenes=campaign.scenes)
    app.playback = AdvPlayback(scene, "ko", position=2)
    app._refresh_dialogue_lines = lambda: None
    return app


class AdvJumpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.campaign = AdvCampaign(CAMPAIGN)

    def test_every_campaign_scene_has_summaries(self):
        for scene_id, scene in self.campaign.scenes.items():
            self.assertEqual(set(scene.summaries or {}), set(scene.scripts), scene_id)

    def test_cancel_keeps_position(self):
        app = jump_app(self.campaign)
        app._activate("jump")
        self.assertEqual([button.action for button in app._buttons()], ["close", "jump_confirm"])
        app._activate("close")
        self.assertEqual((app.overlay, app.playback.position, app.finished), ("", 2, False))

    def test_confirm_finishes_scene_without_saving_read_position(self):
        app = jump_app(self.campaign)
        saved = []
        app.storage.save_read_count = lambda *args: saved.append(args)
        app.mode = "auto"
        app._activate("jump")
        app._activate("jump_confirm")
        self.assertIsNone(app.playback.current)
        self.assertEqual((app.overlay, app.mode, app.finished, saved), ("", "", True, []))

    def test_finished_scene_cannot_open_jump(self):
        app = jump_app(self.campaign)
        app.playback.position = len(app.playback.beats)
        app._activate("jump")
        self.assertEqual(app.overlay, "")

    def test_buttons_stay_inside_panel(self):
        for rect in (CANCEL_BUTTON, CONFIRM_BUTTON):
            self.assertTrue(PANEL.contains(rect.x, rect.y))
            self.assertTrue(PANEL.contains(rect.x + rect.width - 1, rect.y + rect.height - 1))

    def test_summary_languages_must_match_scripts(self):
        beats = [{"kind": "narration", "text": "본문"}]
        document = {"id": "probe", "revision": 1, "scripts": {"ko": beats, "en": beats},
                    "summary": {"ko": {"title": "제목", "text": "요약"}}}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "scene.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaises(ValueError):
                AdvScene.load(path)


if __name__ == "__main__":
    unittest.main()
