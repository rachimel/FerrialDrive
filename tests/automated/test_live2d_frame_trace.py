"""직접 조작 프레임 기록이 Live2D 스탠딩의 갱신·렌더·컨텍스트 전환을 나눠 재는지 검사한다."""

from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

import ferrial_drive.rendering
from ferrial_drive.diagnostics.interactive_frame_trace import InteractiveFrameTrace
from ferrial_drive.diagnostics.render_breakdown import RenderBreakdown


def fake_live2d_module():
    """실제 모듈과 같은 이름 구조만 가진 대역. Cubism·GL을 쓰지 않는다."""
    module = ModuleType("ferrial_drive.rendering.live2d_portrait")
    calls = []

    def flush_sdl_renderer(pico):
        calls.append("flush")

    class _ContextScope:
        def __enter__(self):
            calls.append("enter")
            return self

        def __exit__(self, *_):
            calls.append("exit")

    class _CompositePass:
        def composite(self, *args):
            calls.append("composite")

    class Live2DPortrait:
        def __init__(self):
            self.composite = _CompositePass()

        def update(self, delta_seconds):
            calls.append("update")

        def draw(self, layout_name, *, hologram=False):
            self._render(layout_name)
            self.composite.composite(layout_name)

        def _render(self, layout_name):
            module.flush_sdl_renderer(None)
            with _ContextScope():
                calls.append("model")

    module.flush_sdl_renderer = flush_sdl_renderer
    module._ContextScope = _ContextScope
    module._CompositePass = _CompositePass
    module.Live2DPortrait = Live2DPortrait
    return module, calls


class Live2DFrameTraceTests(unittest.TestCase):
    def test_portrait_phases_are_separate_scopes_and_restored_on_close(self):
        module, calls = fake_live2d_module()
        original_draw = module.Live2DPortrait.draw
        hud = SimpleNamespace(renderer=None, view=object())
        probe = RenderBreakdown(SimpleNamespace(hud=hud), detailed=False)
        trace = InteractiveFrameTrace(probe, SimpleNamespace())
        with patch.dict("sys.modules", {module.__name__: module}), \
                patch.object(ferrial_drive.rendering, "live2d_portrait", module, create=True):
            try:
                trace._install_live2d()
                probe.frame_trace = trace
                portrait = module.Live2DPortrait()
                trace.begin()
                with probe.scope("hud.total"):
                    portrait.update(1 / 60)
                    portrait.draw("dialogue")
                trace.stop()
                self.assertEqual(calls, ["update", "flush", "enter", "model", "exit", "composite"])
                expected = {"Live2DPortrait.update", "Live2DPortrait.draw", "Live2DPortrait._render",
                            "Live2DPortrait.flush_sdl_renderer", "Live2DPortrait.context_enter",
                            "Live2DPortrait.context_exit", "Live2DPortrait.composite"}
                self.assertLessEqual(expected, set(trace.times))
                self.assertTrue(all(trace.times[name][0] == 1 for name in expected))
            finally:
                probe.close()
        self.assertIs(module.Live2DPortrait.draw, original_draw)

    def test_missing_module_installs_nothing(self):
        hud = SimpleNamespace(renderer=None, view=object())
        probe = RenderBreakdown(SimpleNamespace(hud=hud), detailed=False)
        trace = InteractiveFrameTrace(probe, SimpleNamespace())
        # 다른 검사가 실제 모듈을 먼저 불러왔어도 패키지 속성까지 비워 없는 환경을 만든다.
        with patch.dict("sys.modules", {"ferrial_drive.rendering.live2d_portrait": None}), \
                patch.dict(ferrial_drive.rendering.__dict__):
            ferrial_drive.rendering.__dict__.pop("live2d_portrait", None)
            try:
                trace._install_live2d()
                self.assertEqual(probe.originals, [])
            finally:
                probe.close()


if __name__ == "__main__":
    unittest.main()
