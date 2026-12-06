"""선택 진단의 CPU/GPU 인접 경계와 변경 부하 실험을 기록한다."""

import ctypes as ct
import os
from time import perf_counter_ns

from .enemy_render_probe import GpuTimestamps
from .gpu_profile import raw_bind_gl


class StageClock:
    def __init__(self, probe, kind, metadata):
        self.probe, self.kind = probe, kind
        self.frame = probe.owner.owner.frames
        self.metadata, self.rows = metadata, []
        self.queries = (ct.c_uint * 32)() if probe.gpu else None
        started = perf_counter_ns()
        if self.queries is not None:
            probe.gpu.glGenQueries(32, self.queries)
            probe.gpu.glQueryCounter(self.queries[0], 0x8E28)
        self.last_nested = probe.nested_overhead()
        self.last = perf_counter_ns()
        probe.overhead_ns += self.last - started
        self.mark("probe_empty")

    def mark(self, label):
        now = perf_counter_ns()
        nested = self.probe.nested_overhead()
        wall = now - self.last - (nested - self.last_nested)
        index = len(self.rows) + 1
        if index >= 32:
            raise RuntimeError("GPU 단계 질의 용량 초과")
        if self.queries is not None:
            self.probe.gpu.glQueryCounter(self.queries[index], 0x8E28)
        self.rows.append([label, wall])
        self.last_nested = self.probe.nested_overhead()
        self.last = perf_counter_ns()
        self.probe.overhead_ns += self.last - now

    def finish(self):
        self.mark("wrapper_tail")
        started = perf_counter_ns()
        result = {"frame": self.frame, "kind": self.kind, "metadata": self.metadata,
                  "cpu_stage_columns": ["stage", "wall_ns"], "cpu_stages": self.rows}
        self.probe.results.append(result)
        if self.queries is not None:
            self.probe.pending.append((result, self.queries))
        self.probe.overhead_ns += perf_counter_ns() - started


class GpuStageProbe:
    def __init__(self, owner, mode):
        if mode not in ("normal", "cpu", "drain", "discard", "half", "end_flush"):
            raise ValueError("지원하지 않는 GPU 단계 진단 모드")
        self.owner, self.mode = owner, mode
        self.gpu = GpuTimestamps(owner.owner.app.pico) if mode != "cpu" else None
        self.results, self.pending, self.experiments = [], [], []
        self.overhead_ns = 0
        self.active_mesh = None
        self.shader_probe = None
        self.finish_gpu = raw_bind_gl(owner.owner.app.pico, "glFinish", None, []) if mode == "drain" else None
        if mode == "end_flush":
            if owner.gpu is None:
                raise ValueError("종료 질의 flush 진단에는 --gpu-passes가 필요하다.")
            owner.gpu.boundary_flush = raw_bind_gl(owner.owner.app.pico, "glFlush", None, [])

    def nested_overhead(self):
        return (self.owner.owner.instrumentation_ns + (self.owner.gpu.overhead_ns if self.owner.gpu else 0)
                + (self.shader_probe.runtime_overhead_ns if self.shader_probe else 0))

    def install(self):
        from ferrial_drive.rendering.crowd_compute_frame import CrowdComputeFrame
        from ferrial_drive.rendering.runtime_mesh_instances import RuntimeMeshInstances
        from OpenGL import GL
        p = self.owner.owner

        def compute(original):
            def wrapped(obj, seeds, ranges, count, bounds):
                if not self.owner.collecting:
                    return original(obj, seeds, ranges, count, bounds)
                if self.finish_gpu:
                    started = perf_counter_ns()
                    self.finish_gpu()
                    self.experiments.append((p.frames, "drain_prior_gpu_wall_ns", perf_counter_ns()-started))
                clock = StageClock(self, "compute", {"seed_bytes": len(seeds)*seeds.itemsize,
                    "span_bytes": len(ranges)*ranges.itemsize, "groups": count, "instances": obj.instances})
                obj.diagnostic_stage = clock
                try:
                    return original(obj, seeds, ranges, count, bounds)
                finally:
                    obj.diagnostic_stage = None
                    clock.finish()
            return wrapped
        p.replace(CrowdComputeFrame, "_dispatch", compute)

        def render(original):
            def wrapped(obj, rows, **kwargs):
                if not self.owner.collecting:
                    return original(obj, rows, **kwargs)
                kind = "depth" if kwargs.get("shadow") else "color"
                metadata = {"instances": len(rows), "triangles_per_instance": obj.mesh.geometry.triangles['enemy'],
                    "bones": obj.mesh.geometry.bones, "color_cell": obj.mesh.size, "depth_cell": obj.shadow_cell,
                    "capacity": obj.capacity, "palette_cached": bool(obj.frame_palettes is not None and
                        tuple(id(row[0]) for row in rows) in obj.frame_palettes)}
                clock = StageClock(self, kind, metadata)
                obj.diagnostic_stage = clock
                self.active_mesh = obj.mesh
                try:
                    return original(obj, rows, **kwargs)
                finally:
                    self.active_mesh = None
                    obj.diagnostic_stage = None
                    clock.finish()
            return wrapped
        p.replace(RuntimeMeshInstances, "_render", render)

        if self.mode == "half":
            from ferrial_drive.rendering.pico_runtime_mesh import PicoRuntimeMesh
            def target(original):
                def wrapped(mesh, fbo, size, **kwargs):
                    if mesh is self.active_mesh:
                        size = tuple(max(1, value//2) for value in size)
                    return original(mesh, fbo, size, **kwargs)
                return wrapped
            p.replace(PicoRuntimeMesh, "_begin_target", target)
        if self.mode == "discard":
            # 색/깊이 메시 draw만 래스터화를 끈다. 결과 화면은 정상 검증에서 제외한다.
            hooked = set()
            def prepare(original):
                def wrapped(obj, *args, **kwargs):
                    if id(obj) not in hooked:
                        hooked.add(id(obj))
                        def draw(call):
                            def invoke(*a):
                                if not self.owner.collecting:
                                    return call(*a)
                                old = bool(GL.glIsEnabled(GL.GL_RASTERIZER_DISCARD))
                                GL.glEnable(GL.GL_RASTERIZER_DISCARD)
                                try:
                                    return call(*a)
                                finally:
                                    if not old:
                                        GL.glDisable(GL.GL_RASTERIZER_DISCARD)
                            return invoke
                        p.replace(obj, "submit_elements", draw)
                    return original(obj, *args, **kwargs)
                return wrapped
            p.replace(RuntimeMeshInstances, "_render", prepare)
        variant = os.environ.get('FDRIVE_SHADER_PROBE')
        if variant:
            from .humanoid_shader_probe import HumanoidShaderProbe
            self.shader_probe = HumanoidShaderProbe(self, variant)
            self.shader_probe.install()

    def collect(self):
        if not self.gpu:
            return
        started = perf_counter_ns()
        remaining = []
        for result, queries in self.pending:
            count = len(result["cpu_stages"])
            ready = ct.c_int()
            self.gpu.glGetQueryObjectiv(queries[count], 0x8867, ct.byref(ready))
            if not ready.value:
                remaining.append((result, queries))
                continue
            values = []
            for index in range(count+1):
                value = ct.c_uint64()
                self.gpu.glGetQueryObjectui64v(queries[index], 0x8866, ct.byref(value))
                values.append(value.value)
            result["gpu_stage_ns"] = [b-a for a,b in zip(values,values[1:])]
            result["gpu_total_ns"] = values[-1]-values[0]
            result["gpu_start_ns"], result["gpu_end_ns"] = values[0], values[-1]
            self.gpu.glDeleteQueries(32, queries)
        self.pending = remaining
        self.overhead_ns += perf_counter_ns()-started

    def report(self):
        self.collect()
        return {"schema_version": 2, "mode": self.mode, "results": self.results, "pending": len(self.pending),
                "shader_probe": self.shader_probe.report() if self.shader_probe else None,
                "direct_cpu_overhead_ns": self.overhead_ns, "experiments": self.experiments,
                "semantics": "CPU 단계는 기록 비용과 알려진 중첩 계측을 제외한다. GPU 인접 timestamp는 "
                "기록 중 공급 공백과 질의 장치 비용도 포함한다. probe_empty는 관측 바닥이며 일괄 차감하지 않는다. "
                "drain은 이전 GPU 완료를 강제 기다리는 변경 조건이며 대기 원인의 정상 실행 귀속값이 아니다."}

    def close(self):
        if self.shader_probe:self.shader_probe.close()
        for _, queries in self.pending:
            self.gpu.glDeleteQueries(32, queries)
        self.pending.clear()
