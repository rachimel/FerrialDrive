"""선택 실행에서 적 준비 단계와 중첩 GPU timestamp를 기록한다."""

from collections import defaultdict
from contextlib import contextmanager
import ctypes as ct
import os
from time import perf_counter_ns

from .frame_benchmark import distribution
from .gpu_profile import raw_bind_gl


class GpuTimestamps:
    """GPU 완료를 강제 대기하지 않는 중첩 질의. CPU 제출 공백은 포함될 수 있다."""

    def __init__(self, pico):
        for name, result, args in (
            ("glGenQueries", None, [ct.c_int, ct.c_void_p]),
            ("glQueryCounter", None, [ct.c_uint, ct.c_uint]),
            ("glGetQueryObjectiv", None, [ct.c_uint, ct.c_uint, ct.c_void_p]),
            ("glGetQueryObjectui64v", None, [ct.c_uint, ct.c_uint, ct.c_void_p]),
            ("glDeleteQueries", None, [ct.c_int, ct.c_void_p]),
        ):
            setattr(self, name, raw_bind_gl(pico, name, result, args))
        self.pending = []
        self.samples = []
        self.timeline = []
        self.cpu_intervals = []
        self.overhead_ns = 0
        self.boundary_flush = None
        self.boundary_flush_ns = 0

    @contextmanager
    def scope(self, frame, label):
        started = perf_counter_ns()
        queries = (ct.c_uint * 2)()
        self.glGenQueries(2, queries)
        self.glQueryCounter(queries[0], 0x8E28)
        self.overhead_ns += perf_counter_ns() - started
        body_started = perf_counter_ns()
        try:
            yield
        finally:
            started = perf_counter_ns()
            self.cpu_intervals.append((frame, label, started-body_started))
            self.glQueryCounter(queries[1], 0x8E28)
            if self.boundary_flush is not None and label == "shared.compute":
                flush_started = perf_counter_ns()
                self.boundary_flush()
                self.boundary_flush_ns += perf_counter_ns() - flush_started
            self.pending.append((frame, label, queries))
            self.overhead_ns += perf_counter_ns() - started

    def collect(self):
        started = perf_counter_ns()
        remaining = []
        for frame, label, queries in self.pending:
            ready = ct.c_int()
            self.glGetQueryObjectiv(queries[1], 0x8867, ct.byref(ready))
            if not ready.value:
                remaining.append((frame, label, queries))
                continue
            first, last = ct.c_uint64(), ct.c_uint64()
            self.glGetQueryObjectui64v(queries[0], 0x8866, ct.byref(first))
            self.glGetQueryObjectui64v(queries[1], 0x8866, ct.byref(last))
            self.samples.append((frame, label, (last.value - first.value) / 1e6))
            self.timeline.append((frame, label, first.value, last.value))
            self.glDeleteQueries(2, queries)
        self.pending = remaining
        self.overhead_ns += perf_counter_ns() - started

    def close(self):
        for _, _, queries in self.pending:
            self.glDeleteQueries(2, queries)
        self.pending.clear()


class EnemyRenderProbe:
    def __init__(self, owner, view):
        self.owner, self.view = owner, view
        self.gpu = GpuTimestamps(owner.app.pico) if owner.gpu_passes else None
        self.phases = []
        self.counts = []
        self.mark_overhead_ns = 0
        self.last = self.last_nested = 0
        self.kind = "shared"
        self.domain = "enemy"
        self.collecting = False
        self.stage_probe = None

    def mark(self, label):
        if not self.collecting or not self.owner.detailed:
            return
        now = perf_counter_ns()
        nested = self.owner.instrumentation_ns
        self.phases.append((self.owner.frames, label, now - self.last,
                            nested - self.last_nested))
        self.last_nested = nested
        self.last = perf_counter_ns()
        self.mark_overhead_ns += self.last - now

    @contextmanager
    def gpu_scope(self, label):
        if self.collecting and self.gpu is not None:
            with self.gpu.scope(self.owner.frames, label):
                yield
        else:
            yield

    def install(self):
        p, view = self.owner, self.view
        p.replace(view, "render_probe", lambda old: self)

        def draw(original):
            def wrapped(*args, **kwargs):
                self.collecting = p.active
                self.last_nested = p.instrumentation_ns
                self.last = perf_counter_ns()
                try:
                    with self.gpu_scope("enemy.total"):
                        return original(*args, **kwargs)
                finally:
                    self.mark("tail")
                    if self.collecting:
                        stats = view.primitives.stats
                        self.counts.append({"frame": p.frames,
                            "placed": stats.get("placed_enemies", 0),
                            "humanoid": stats.get("humanoid_mesh_draws", 0),
                            "motions": dict(stats.get("enemy_motions", {}))})
                        if self.gpu:
                            self.gpu.collect()
                        if self.stage_probe:
                            self.stage_probe.collect()
                    self.collecting = False
            return wrapped
        p.replace(view, "_draw", draw)

        def bodies(original):
            def wrapped(rows, *args, **kwargs):
                previous = self.domain
                self.domain = f"{self.kind}.body"
                try:
                    with self.gpu_scope(self.domain):
                        return original(rows, *args, **kwargs)
                finally:
                    self.domain = previous
            return wrapped
        p.replace(view, "_draw_bodies", bodies)
        self.wrap_domain(view, "_draw_attack_effects", lambda *a, **k: f"{self.kind}.effects")
        humanoid = view.humanoid_mesh
        if humanoid is not None:
            self.wrap_domain(humanoid, "draw_shadows", lambda *a, **k: "humanoid.shadow")
        if p.detailed:
            from ferrial_drive.combat import encounter_view
            from ferrial_drive.combat.enemy_sprites import EnemySprite
            p.method(EnemySprite, "playback", "enemy.prepare.playback")
            p.method(encounter_view, "use_shared_frame", "enemy.prepare.shared_policy")
            if view.crowd_atlas:
                p.method(view.crowd_atlas, "supports", "enemy.prepare.atlas_lookup")
            # 전체 호출 추적에서 찾은 HUD 하위 비용을 선택 계측으로 재확인한다.
            hud = p.app.hud
            for target, names, prefix in (
                (hud, ("_world_contacts", "prepare_draw_panels"), "hud.detail"),
                (hud.view, ("_resource_contents", "lock_marker", "shared_swap_slot",
                            "swap_slot_face"), "hud.detail"),
                (type(hud.renderer), ("radar_geometry", "colored_rects"), "hud.detail"),
                (hud.renderer.batch_queue, ("solid_rectangles", "colored_mesh"), "hud.detail"),
                (hud.renderer, ("rich_text", "flush_batch"), "hud.detail"),
            ):
                for name in names:
                    if callable(getattr(target, name, None)):
                        p.method(target, name, prefix + "." + name.lstrip("_"))
        mode = os.environ.get("FDRIVE_GPU_STAGE_PROBE")
        if mode:
            from .gpu_stage_probe import GpuStageProbe
            self.stage_probe = GpuStageProbe(self, mode)
            self.stage_probe.install()
        if self.gpu is not None:
            from ferrial_drive.rendering.crowd_compute_frame import CrowdComputeFrame
            from ferrial_drive.rendering.runtime_mesh_instances import RuntimeMeshInstances
            from ferrial_drive.rendering.instanced_quads import InstancedQuads
            self.wrap_domain(CrowdComputeFrame, "_dispatch", lambda *a, **k: "shared.compute")
            self.wrap_leaf(CrowdComputeFrame, "_dispatch", "dispatch", "submit.compute")
            self.wrap_domain(CrowdComputeFrame, "_draw_range",
                             lambda obj, first, count: "submit.shared.shadow" if first == 0
                             else f"submit.{self.kind}.crowd_body")
            self.wrap_domain(RuntimeMeshInstances, "_render", lambda *a, **k:
                             "humanoid.depth_pass" if k.get("shadow") else "humanoid.color_pass")
            # 실제 draw에 가까운 호출이다. 상위 패스와 중복되므로 합산하지 않는다.
            self.wrap_leaf(RuntimeMeshInstances, "_render", "submit_elements", "submit.mesh")
            self.wrap_leaf(InstancedQuads, "_submit_rects", "draw_instanced", "submit.quads")

    def wrap_domain(self, target, method, label):
        def wrap(original):
            def wrapped(*args, **kwargs):
                previous = self.domain
                self.domain = label(*args, **kwargs)
                try:
                    with self.gpu_scope(self.domain):
                        return original(*args, **kwargs)
                finally:
                    self.domain = previous
            return wrapped
        self.owner.replace(target, method, wrap)

    def wrap_leaf(self, cls, method, attribute, prefix):
        probe = self
        hooked = set()
        def wrap(original):
            def wrapped(obj, *args, **kwargs):
                if id(obj) not in hooked:
                    hooked.add(id(obj))
                    def leaf(call):
                        def invoke(*a, **k):
                            with probe.gpu_scope(f"{prefix}.{probe.domain}"):
                                return call(*a, **k)
                        return invoke
                    probe.owner.replace(obj, attribute, leaf)
                return original(obj, *args, **kwargs)
            return wrapped
        self.owner.replace(cls, method, wrap)

    def report(self):
        if self.gpu:
            self.gpu.collect()
        frame_count = self.owner.frames
        samples = self.gpu.samples if self.gpu else []
        by_label = defaultdict(lambda: defaultdict(float))
        for frame, label, ms in samples:
            by_label[label][frame] += ms
        return {"cpu_phase_columns": ["frame", "phase", "wall_ns", "nested_probe_ns"],
                "stage_probe": self.stage_probe.report() if self.stage_probe else None,
                "cpu_phases": self.phases, "counts": self.counts,
                "gpu_columns": ["frame", "label", "elapsed_ms"], "gpu_samples": samples,
                "gpu_timeline_columns": ["frame", "label", "start_ns", "end_ns"],
                "gpu_timeline": self.gpu.timeline if self.gpu else [],
                "gpu_scope_cpu_columns": ["frame", "label", "body_wall_ns"],
                "gpu_scope_cpu": self.gpu.cpu_intervals if self.gpu else [],
                "gpu_per_frame_ms": {label: distribution([rows.get(i, 0.) for i in range(1, frame_count + 1)])
                                     for label, rows in by_label.items()},
                "gpu_pending": len(self.gpu.pending) if self.gpu else 0,
                "mark_overhead_ns": self.mark_overhead_ns,
                "gpu_query_cpu_overhead_ns": self.gpu.overhead_ns if self.gpu else 0,
                "boundary_flush_cpu_ns": self.gpu.boundary_flush_ns if self.gpu else 0,
                "semantics": "단계 wall은 nested_probe_ns를 포함한다. GPU는 중첩 timestamp 경과이며 부모/자식 합산 금지. "
                             "submit은 실제 draw 근처의 좁은 구간이며 공급자 GPU busy 카운터가 아니다. 군집 그림자·compute는 공유 비용이다."}

    def close(self):
        if self.stage_probe:
            self.stage_probe.close()
        if self.gpu:
            self.gpu.close()
