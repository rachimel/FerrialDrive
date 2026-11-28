"""선택형 C++ 군집 패킹·제출 모듈. GL 자원과 컨텍스트는 기존 패스가 소유한다."""

import ctypes as ct
from functools import lru_cache
import importlib.util
from pathlib import Path
import sysconfig


@lru_cache(maxsize=1)
def load_module():
    root = Path(__file__).resolve().parents[2]
    path = root / "automate/runtime/render_batch" / ("_fdrive_render_batch" + sysconfig.get_config_var("EXT_SUFFIX"))
    if not path.is_file():
        raise RuntimeError("현재 Python용 C++ 렌더 배치가 없다. python automate/run.py render-batch로 빌드한다.")
    spec = importlib.util.spec_from_file_location("_fdrive_render_batch", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class NativeCrowdBatch:
    def __init__(self, frame):
        from ferrial_drive.diagnostics.gpu_profile import _ACTIVE
        if _ACTIVE.get() is not None:
            raise RuntimeError("C++ 후보는 Python GL 인자 가드를 지원하지 않는다. 비교에는 --gpu-profile none을 사용한다.")
        self.module = load_module()
        self.storage = self.module.create()
        native = frame.native
        self.functions = tuple(ct.cast(function, ct.c_void_p).value for function in (
            native.GetIntegerv, native.BindBuffer, frame.buffer_data,
            frame.get_indexed, frame.get_indexed_size, frame.bind_base, frame.bind_range,
            native.UseProgram, frame.screen_bounds, frame.uniform_int, frame.dispatch,
            frame.barrier, frame.flush_commands))
        source, atlas, spans, commands = frame.compute_buffers
        self.config = tuple(map(int, (source, atlas, spans, frame.buffers[1], commands,
            frame.compute.handle, frame.compute.uniforms["screenBounds"], frame.compute.uniforms["shadowCount"])))

    def prepare(self, frame, runs, zoom, shadows, bounds, sort_shadows):
        # 이전 VBO 큐를 먼저 비운다. 객체 속성은 읽지만 GL 객체의 생성·해제는 기존 소유자에게 남긴다.
        frame.native._submit_vertices()
        return self._applied(frame, self.module.prepare_submit(
            self.storage, runs, frame.body_streams, zoom, shadows, sort_shadows,
            self.functions, self.config, tuple(bounds)))

    def submit_arrays(self, frame, layout, selection, flags, zoom, shadows, bounds, sort_shadows):
        frame.native._submit_vertices()
        return self._applied(frame, layout.pack_submit(
            self.storage, selection.storage.records, selection.rows, selection.slots, selection.layers,
            selection.xs, selection.foots, selection.motions, selection.directions, selection.seconds, flags,
            zoom, shadows, sort_shadows, self.functions, self.config, tuple(bounds)))

    @staticmethod
    def _applied(frame, result):
        shadow_count, body_count, slots, upload_bytes = result
        frame.uploads = 2 if slots else 0
        frame.dispatches = int(bool(slots))
        frame.submits = 0
        frame.instances = body_count + shadow_count
        frame.body_cursor = shadow_count
        frame.command_slots = slots
        frame.upload_bytes = upload_bytes
        frame.active = True
        return shadow_count
