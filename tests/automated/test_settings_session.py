"""설정 세션의 교체기 순서·실패 정리·품질 변경 판정·음량 곡선을 창 없이 검사한다."""

from contextlib import contextmanager
from dataclasses import replace
import unittest

from ferrial_drive.combat.settings_session import SettingsSession
from ferrial_drive.settings import GameSettings


class MemoryStore:
    def __init__(self, settings):
        self.settings = settings

    def load(self):
        return self.settings


def recording_reloader(name, events):
    @contextmanager
    def reloader(settings, quality_changed):
        events.append(("prepare", name, quality_changed))
        try:
            yield lambda: events.append(("commit", name))
        finally:
            events.append(("close", name))
    return reloader


class SettingsSessionTests(unittest.TestCase):
    def setUp(self):
        self.session = SettingsSession(MemoryStore(GameSettings("low")), {"volume": .4, "volume_at_25_percent": .2})
        self.events = []
        for name in ("volume", "player", "enemies"):
            self.session.add_reloader(recording_reloader(name, self.events))

    def test_commit_runs_in_order_then_updates_current_and_cleanup_is_reversed(self):
        target = GameSettings("high")
        with self.session.prepare(target) as commit:
            self.assertIs(self.session.current.texture_quality, "low")
            commit()
        self.assertEqual(self.events, [
            ("prepare", "volume", True), ("prepare", "player", True), ("prepare", "enemies", True),
            ("commit", "volume"), ("commit", "player"), ("commit", "enemies"),
            ("close", "enemies"), ("close", "player"), ("close", "volume")])
        self.assertIs(self.session.current, target)

    def test_failed_save_skips_commit_and_keeps_current(self):
        current = self.session.current
        with self.assertRaises(OSError):
            with self.session.prepare(GameSettings("high")):
                raise OSError("저장 실패")
        self.assertNotIn(("commit", "player"), self.events)
        self.assertEqual([event for event in self.events if event[0] == "close"],
                         [("close", "enemies"), ("close", "player"), ("close", "volume")])
        self.assertIs(self.session.current, current)

    def test_preparation_failure_closes_only_prepared_reloaders(self):
        @contextmanager
        def broken(settings, quality_changed):
            raise RuntimeError("후보 생성 실패")
            yield

        self.session.reloaders.insert(1, broken)
        with self.assertRaises(RuntimeError):
            with self.session.prepare(GameSettings("high")):
                self.fail("준비 실패 뒤에는 저장 단계에 들어가지 않는다.")
        self.assertEqual(self.events, [("prepare", "volume", True), ("close", "volume")])

    def test_quality_change_uses_world_asset_rule(self):
        self.session.world_assets = lambda settings: replace(settings, upscale_aa="off")
        with self.session.prepare(replace(self.session.current, upscale_aa="smaa")) as commit:
            commit()
        self.assertEqual(self.events[0], ("prepare", "volume", False))

    def test_effects_volume_passes_through_the_quarter_gain(self):
        for percent, gain in ((0, 0), (10, .08), (25, .2), (70, .32), (100, .4)):
            self.assertAlmostEqual(self.session.effects_volume(GameSettings(effects_volume_percent=percent)), gain)


if __name__ == "__main__":
    unittest.main()
