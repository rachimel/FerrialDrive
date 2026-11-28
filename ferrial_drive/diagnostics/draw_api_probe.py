"""Draw의 GL API 경과와 준비/미분리 시간을 구분하는 선택 진단."""

from collections import Counter, defaultdict
from contextlib import contextmanager
from time import perf_counter_ns, thread_time_ns


ACTIVE_PROBE = None


def category(name):
    if name.startswith(("glDraw", "glMultiDraw", "glDispatch")) or name in ("glBegin", "glEnd"):
        return "draw_dispatch"
    if name in ("glFinish", "glFlush", "glClientWaitSync", "glWaitSync", "glFenceSync", "glMemoryBarrier"):
        return "sync_flush_barrier"
    if name.startswith(("glGet", "glIs", "glRead")) or name in ("glCheckFramebufferStatus",):
        return "query_readback"
    if any(part in name for part in ("BufferData", "BufferSubData", "TexImage", "TexSubImage", "TexStorage",
                                     "BufferStorage", "MapBuffer", "UnmapBuffer")):
        return "upload_storage_map"
    if name.startswith(("glClear", "glBlit", "glCopy")):
        return "clear_copy"
    if name.startswith(("glGen", "glCreate", "glDelete", "glCompile", "glLink", "glShaderSource")):
        return "resource_lifetime"
    return "state_setup"


class DrawApiProbe:
    """메인 스레드 Draw만 수집한다. 중첩 API 래퍼는 바깥 호출에 한 번만 포함한다."""

    def __init__(self):
        self.owner = None
        self.current = None
        self.depth = 0
        self.frames = []
        self.functions = defaultdict(dict)
        self.originals = []
        self.bound_names = set()
        self.api_overhead_by_path = Counter()

    def __enter__(self):
        global ACTIVE_PROBE
        if ACTIVE_PROBE is not None:
            raise RuntimeError("Draw API 계측 중복 설치")
        from OpenGL import GL
        ACTIVE_PROBE = self
        for name in dir(GL):
            if name.startswith("gl") and len(name) > 2 and name[2].isupper():
                original = getattr(GL, name)
                if callable(original):
                    self.originals.append((GL, name, original))
                    setattr(GL, name, self.wrap(name, original, "PyOpenGL"))
        return self

    def __exit__(self, *exc):
        global ACTIVE_PROBE
        ACTIVE_PROBE = None
        self.current = None
        for target, name, original in reversed(self.originals):
            setattr(target, name, original)
        self.originals.clear()

    def wrap(self, name, function, binding="ctypes"):
        self.bound_names.add((binding, name))
        kind = category(name)

        def measured(*args, **kwargs):
            if self.current is None or self.depth:
                return function(*args, **kwargs)
            entered = perf_counter_ns()
            self.depth += 1
            path = tuple(self.owner.stack[-1][3]) if self.owner and self.owner.stack else ()
            key = (path, binding, name, kind)
            cpu_started = thread_time_ns()
            started = perf_counter_ns()
            try:
                return function(*args, **kwargs)
            finally:
                ended = perf_counter_ns()
                cpu_ended = thread_time_ns()
                values = self.current["calls"].setdefault(key, [0, 0, 0])
                values[0] += 1
                values[1] += ended - started
                values[2] += cpu_ended - cpu_started
                self.depth -= 1
                overhead = started - entered + perf_counter_ns() - ended
                self.current["api_probe_ns"] += overhead
                self.api_overhead_by_path[path] += overhead
        return measured

    def install_scopes(self, owner):
        """버퍼 준비·상태 설정의 Python 경계를 기존 중첩 타이머에 연결한다."""
        self.owner = owner
        from ferrial_drive.rendering.crowd_compute_frame import CrowdComputeFrame
        from ferrial_drive.rendering.runtime_mesh_instances import RuntimeMeshInstances
        native = getattr(owner.app.pico, "fdrive_native_gl", None)
        queue = owner.app.hud.renderer.batch_queue
        for target, prefix, names in (
            (native, "native", ("_prepare_draw", "_draw_material", "_end_draw", "_vertices")),
            (queue, "hud.buffer", ("_geometry_buffer", "texture_quad", "texture_rect", "polygon",
                                  "colored_mesh", "solid_rectangles")),
            (CrowdComputeFrame, "crowd", ("prepare", "_dispatch")),
            (RuntimeMeshInstances, "mesh", ("_bind_palettes", "_render", "_composite")),
        ):
            for name in names:
                if callable(getattr(target, name, None)):
                    owner.method(target, name, prefix + "." + name.lstrip("_"))

    def auxiliary_overhead(self):
        enemy = self.owner.enemy_probe if self.owner else None
        if enemy is None:
            return 0
        return (enemy.mark_overhead_ns + (enemy.gpu.overhead_ns if enemy.gpu else 0)
                + (enemy.stage_probe.overhead_ns if enemy.stage_probe else 0))

    @contextmanager
    def frame(self, number):
        row = {"frame": number, "calls": {}, "api_probe_ns": 0}
        overhead = self.owner.instrumentation_ns if self.owner else 0
        auxiliary = self.auxiliary_overhead()
        cpu_started = thread_time_ns()
        started = perf_counter_ns()
        self.current = row
        try:
            yield
        finally:
            self.current = None
            row["wall_ns"] = perf_counter_ns() - started
            row["thread_cpu_ns"] = thread_time_ns() - cpu_started
            row["scope_probe_ns"] = (self.owner.instrumentation_ns if self.owner else 0) - overhead
            row["auxiliary_probe_ns"] = self.auxiliary_overhead() - auxiliary
            groups = defaultdict(lambda: [0, 0, 0])
            for key, values in row.pop("calls").items():
                self.functions[key][len(self.frames)] = values
                group = groups[key[3]]
                for index, value in enumerate(values):
                    group[index] += value
            row["api_categories"] = dict(groups)
            row["api_wall_ns"] = sum(v[1] for v in groups.values())
            row["outside_api_ns"] = (row["wall_ns"] - row["api_wall_ns"] - row["api_probe_ns"]
                                     - row["scope_probe_ns"] - row["auxiliary_probe_ns"])
            self.frames.append(row)

    def report(self):
        from .frame_benchmark import distribution
        count = len(self.frames)
        functions = []
        api_by_path = Counter()
        for (path, binding, name, kind), samples in self.functions.items():
            wall = [samples.get(i, (0, 0, 0))[1] / 1e6 for i in range(count)]
            calls = sum(v[0] for v in samples.values())
            api_by_path[path] += sum(v[1] for v in samples.values())
            functions.append(dict(scope=list(path), binding=binding, function=name, category=kind,
                                  calls=calls, calls_per_frame=calls / max(1, count), wall_ms=distribution(wall),
                                  thread_cpu_ms_per_frame=sum(v[2] for v in samples.values()) / max(1, count) / 1e6))
        categories = {}
        for kind in sorted({k for row in self.frames for k in row["api_categories"]}):
            samples = [row["api_categories"].get(kind, (0, 0, 0)) for row in self.frames]
            categories[kind] = dict(calls_per_frame=sum(v[0] for v in samples) / max(1, count),
                wall_ms=distribution([v[1] / 1e6 for v in samples]),
                thread_cpu_ms_per_frame=sum(v[2] for v in samples) / max(1, count) / 1e6)
        own_scopes = []
        if self.owner and hasattr(self.owner, "stack_self_ns"):
            for path, own in self.owner.stack_self_ns.items():
                if not path or path[0] != "render.total":
                    continue
                api = api_by_path[path]
                overhead = self.api_overhead_by_path[path]
                own_scopes.append(dict(scope=list(path), scope_self_ms_per_frame=own / max(1, count) / 1e6,
                    api_ms_per_frame=api / max(1, count) / 1e6,
                    outside_api_ms_per_frame=(own - api - overhead) / max(1, count) / 1e6))
        return {"frames": self.frames, "api_category_columns": ["calls", "wall_ns", "thread_cpu_ns"],
                "categories": categories, "functions": functions,
                "scope_self_breakdown": own_scopes,
                "totals_ms": {key: distribution([row[key] / 1e6 for row in self.frames]) for key in
                    ("wall_ns", "thread_cpu_ns", "api_wall_ns", "outside_api_ns", "api_probe_ns", "scope_probe_ns",
                     "auxiliary_probe_ns")},
                "semantics": "program.draw 및 flush_sdl_renderer의 메인 스레드 경과. 외곽 GPU 질의·화면 캡처·Present 제외. "
                    "API 경과는 ctypes/PyOpenGL 인자 변환·드라이버 실행·대기를 포함하며 GPU 실행 시간이 아니다. "
                    "outside_api는 준비·패킹·Python 실행·미관측 native/SDL 호출·잔여 계측 비용을 포함한다. "
                    "api_probe는 직접 측정한 래퍼 비용이며 래퍼 진입/복귀·캐시/대기 변화는 미분리다. "
                    "scope_probe는 기존 RenderBreakdown, auxiliary_probe는 적/단계 계측 기록 비용이다. "
                    "Windows thread CPU는 짧은 호출에서 "
                    "양자화되므로 여러 프레임의 보조 지표이며 wall 차이를 드라이버 대기로 단정하지 않는다. "
                    "등록 경로의 호출만 관측한다. C++ 직접 포인터·SDL 내부·다른 스레드는 미관측이다. "
                    "scope_self_breakdown은 자식을 뺀 기존 구간에서 API와 직접 래퍼 비용을 제외한 값이며 "
                    "구간 내부의 적/단계 계측 비용과 미등록 호출은 남는다. categories/functions/구간별 집계는 "
                    "같은 표본의 다른 집계이므로 서로 합산하지 않는다."}
