"""가림 경계를 유지하며 군집 타일·가시 인스턴스·간접 명령을 생성한다."""

from array import array
from contextlib import contextmanager
import ctypes as ct
import os
from struct import Struct

from OpenGL import GL

from ferrial_drive.diagnostics.gpu_profile import bind_gl
from .crowd_instance_frame import CrowdInstanceFrame
from .gl_program import COMPUTE_STAGE, ShaderProgram


SEED = Struct("=4d4id8x")
COMMAND_BYTES = 16
INSTANCE_BYTES = 32

VERTEX = b"""#version 430 compatibility
layout(std430, binding=6) readonly buffer Tiles { vec4 areas[]; };
layout(std430, binding=7) readonly buffer Instances { vec4 rows[]; };
uniform int firstRow;
out vec2 uv;
uniform vec4 canvasProjection;  // native_gl pixel to clip space
void main() {
    int row = (firstRow + gl_InstanceID) * 2;
    vec4 rect = rows[row];
    vec4 area = areas[int(rows[row+1].x)];
    vec2 corner = vec2(gl_VertexID < 2 ? 1 : 0, gl_VertexID & 1);
    gl_Position = vec4((rect.xy + corner * rect.zw) * canvasProjection.xy + canvasProjection.zw, 0, 1);
    uv = mix(area.xy, area.zw, corner);
}
"""

COMPUTE = b"""#version 430
layout(local_size_x=64) in;
struct Seed { dvec4 data; ivec4 pose; double shadowScale; };
layout(std430, binding=0) readonly buffer Seeds { Seed seeds[]; };
layout(std430, binding=1) readonly buffer Atlas { double table[]; };
layout(std430, binding=2) readonly buffer Runs { uvec2 runs[]; };
layout(std430, binding=3) writeonly buffer Instances { vec4 rows[]; };
layout(std430, binding=4) writeonly buffer Commands { uvec4 commands[]; };
uniform dvec4 screenBounds;
uniform int shadowCount;
shared uint offsets[64];
shared uint written;

int selectTile(ivec3 pose, double seconds) {
    int lo = 1, hi = pose.y;
    while (lo < hi) {
        int mid = (lo + hi) / 2;
        if (seconds < table[pose.z + mid]) hi = mid;
        else lo = mid + 1;
    }
    return pose.x + lo - 1;
}

void main() {
    uint lane = gl_LocalInvocationID.x;
    uint run = gl_WorkGroupID.x;
    uvec2 span = runs[run];
    bool shadow = run == 0u && shadowCount > 0;
    if (lane == 0u) written = 0u;
    barrier();
    for (uint block = 0u; block < span.y; block += 64u) {
        uint index = block + lane;
        bool visible = false;
        Seed seed;
        if (index < span.y) {
            uint inputRow = shadow ? runs[gl_NumWorkGroups.x + index].x
                                   : span.x + index - uint(shadowCount);
            seed = seeds[inputRow];
            visible = all(greaterThanEqual(seed.data.xy, screenBounds.xy))
                   && all(lessThanEqual(seed.data.xy, screenBounds.zw));
        }
        offsets[lane] = uint(visible);
        barrier();
        if (lane == 0u) {
            uint next = written;
            for (uint i = 0u; i < 64u; ++i) {
                uint kept = offsets[i];
                offsets[i] = next;
                next += kept;
            }
            written = next;
        }
        barrier();
        if (visible) {
            int stream = abs(seed.pose.w);
            ivec3 pose = shadow ? ivec3(table[stream], table[stream+1], table[stream+2]) : seed.pose.xyz;
            double scale = shadow ? seed.shadowScale : seed.data.z;
            int tile = selectTile(pose, seed.data.w);
            int base = tile * 4;
            precise dvec2 origin = seed.data.xy + dvec2(table[base], table[base+1]) * scale;
            dvec2 size = dvec2(table[base+2], table[base+3]) * scale;
            uint destination = (span.x + offsets[lane]) * 2u;
            rows[destination] = vec4(roundEven(origin), max(dvec2(1), roundEven(size)));
            rows[destination+1u] = vec4(float(tile), 0, 0, 0);
        }
        barrier();
    }
    if (lane == 0u) commands[run] = uvec4(4u, written, 0u, 0u);
}
"""


def atlas_tables(atlas):
    areas, bounds, starts = array("f"), array("d"), array("d")
    body_streams, shadow_streams, fallback_tiles = {}, {}, {}

    def register(source, rect):
        index = len(bounds) // 4
        areas.extend(atlas.tile_uv[id(source)])
        bounds.extend(rect)
        return index

    for profiles, streams in ((atlas.profiles, body_streams), (atlas.shadow_clips, shadow_streams)):
        for kind, motions in profiles.items():
            for motion, clip in motions.items():
                first_start = len(starts)
                starts.extend(clip["starts"])
                count = len(clip["starts"])
                for direction, poses in clip["directions"].items():
                    first = len(bounds) // 4
                    for source, rect in poses:
                        register(source, rect)
                    streams[(kind, motion, direction)] = (first, count, first_start, 0)
    for key, (source, rect) in atlas.shadows.items():
        fallback_tiles[key] = (register(source, rect), 1, 0, 0)
    fallback = (register(atlas.shadow_source, (-1, -.5, 2, 1)), 1, 0, 0)
    bounds_count = len(bounds)
    for streams in (body_streams, shadow_streams):
        for key, (first, count, first_start, reserved) in streams.items():
            streams[key] = first, count, first_start + bounds_count, reserved
    bounds.extend(starts)
    shadow_offsets = {}
    for key, (first, count, start, _) in body_streams.items():
        kind, _, direction = key
        shadow = shadow_streams.get(key) or fallback_tiles.get((kind, direction))
        definition = shadow or fallback
        if definition not in shadow_offsets:
            shadow_offsets[definition] = len(bounds)
            bounds.extend(definition[:3])
        offset = shadow_offsets[definition]
        body_streams[key] = first, count, start, offset if shadow else -offset
    return areas, bounds, body_streams


def create_crowd_compute_program(pico):
    return ShaderProgram(pico, ((COMPUTE_STAGE, COMPUTE),), ("screenBounds", "shadowCount"))


class CrowdComputeFrame(CrowdInstanceFrame):
    def __init__(self, pico, atlas):
        areas, atlas_data, self.body_streams = atlas_tables(atlas)
        self.compute = None
        self.compute_buffers = ()
        self.cpp_batch = None
        super().__init__(pico, areas, vertex=VERTEX)
        try:
            self.compute = create_crowd_compute_program(pico)
            uint = ct.c_uint
            self.dispatch = bind_gl(pico, "glDispatchCompute", None, [uint, uint, uint])
            self.barrier = bind_gl(pico, "glMemoryBarrier", None, [uint])
            self.flush_commands = bind_gl(pico, "glFlush", None, [])
            self.screen_bounds = bind_gl(pico, "glUniform4d", None, [ct.c_int] + [ct.c_double] * 4)
            self.draw_indirect = bind_gl(pico, "glDrawArraysIndirect", None, [uint, ct.c_void_p])
            self.compute_buffers = tuple(GL.glGenBuffers(4))
            self._upload(self.compute_buffers[1], atlas_data, GL.GL_STATIC_DRAW)
            backend = os.environ.get("FDRIVE_CROWD_BACKEND", "python")
            if backend not in ("python", "cpp", "arrays"):
                raise ValueError("FDRIVE_CROWD_BACKEND는 python, cpp 또는 arrays다.")
            self.backend = backend
            if backend != "python":
                from .native_crowd_batch import NativeCrowdBatch
                self.cpp_batch = NativeCrowdBatch(self)
        except BaseException:
            self.close()
            raise

    def submit_arrays(self, layout, selection, flags, zoom, shadows_enabled, screen_bounds, *, sort_shadows):
        if getattr(self, "diagnostic_stage", None) is not None:
            raise RuntimeError("C++ 후보의 내부 단계는 Python GPU_STAGE_PROBE와 함께 계측할 수 없다.")
        return self.cpp_batch.submit_arrays(self, layout, selection, flags, zoom, shadows_enabled,
                                            screen_bounds, sort_shadows)

    def prepare(self, body_runs, zoom, shadows_enabled, screen_bounds, *, sort_shadows=False):
        if self.cpp_batch is not None:
            if getattr(self, "diagnostic_stage", None) is not None:
                raise RuntimeError("C++ 후보의 내부 단계는 Python GPU_STAGE_PROBE와 함께 계측할 수 없다.")
            return self.cpp_batch.prepare(self, body_runs, zoom, shadows_enabled, screen_bounds, sort_shadows)
        bodies = array("B")
        shadows = []
        body_spans = []
        body_count = 0
        pack = SEED.pack
        streams = self.body_streams
        for body_run in body_runs:
            first = body_count
            for foot, x, enemy, sprite, playback, _ in body_run:
                motion, direction, seconds = playback
                profile = enemy.profile
                stream = streams[profile.kind, motion, direction]
                scale = sprite.scale * zoom
                shadow_scale = scale
                if shadows_enabled and enemy.alive:
                    shadows.append((foot, body_count))
                    if stream[3] < 0:
                        shadow_scale = max(4, profile.hit_radius_pixels * .45 * zoom)
                bodies.frombytes(pack(x, foot, scale, seconds, *stream, shadow_scale))
                body_count += 1
            if body_count != first:
                body_spans.append((first, body_count - first))

        if sort_shadows:
            shadows.sort()
        shadow_count = len(shadows)
        spans = [(0, shadow_count)] if shadow_count else []
        spans.extend((shadow_count + start, count) for start, count in body_spans)
        self.uploads = self.submits = 0
        self.dispatches = 0
        self.instances = body_count + shadow_count
        self.body_cursor = shadow_count
        self.command_slots = {start: index for index, (start, _) in enumerate(spans)}
        self.upload_bytes = 0
        if spans:
            ranges = array("I", (value for span in spans for value in span))
            ranges.extend(value for _, index in shadows for value in (index, 0))
            self.upload_bytes = len(bodies) + len(ranges) * ranges.itemsize
            self._dispatch(bodies, ranges, len(spans), screen_bounds)
            self.uploads = 2
            self.dispatches = 1
        self.active = True
        return shadow_count

    def _dispatch(self, seeds, ranges, count, screen_bounds):
        stage = getattr(self, "diagnostic_stage", None)
        source, atlas, spans, commands = self.compute_buffers
        instances = self.buffers[1]
        target = GL.GL_COPY_WRITE_BUFFER
        old_buffer = self.native.integer(GL.GL_COPY_WRITE_BUFFER_BINDING)
        if stage:
            stage.mark("copy_binding_lookup")
        try:
            for name, data in ((source, seeds), (spans, ranges)):
                self.native.BindBuffer(target, name)
                self.buffer_data(target, len(data) * data.itemsize, data.buffer_info()[0], GL.GL_STREAM_DRAW)
                if stage:
                    stage.mark("upload_seeds" if name == source else "upload_spans")
            # 이전 프레임의 draw가 참조하는 저장소와 새 Compute 출력을 분리한다.
            for name, size in ((instances, self.instances * INSTANCE_BYTES), (commands, count * COMMAND_BYTES)):
                self.native.BindBuffer(target, name)
                self.buffer_data(target, size, None, GL.GL_STREAM_DRAW)
                if stage:
                    stage.mark("orphan_instances" if name == instances else "orphan_commands")
        finally:
            self.native.BindBuffer(target, old_buffer)
        if stage:
            stage.mark("restore_copy_binding")
        self.native._submit_vertices()
        if stage:
            stage.mark("flush_pending_vertices")
        old_program = self.native.integer(GL.GL_CURRENT_PROGRAM)
        if stage:
            stage.mark("program_lookup")
        with self._storage_bindings(0, (source, atlas, spans, instances, commands)):
            if stage:
                stage.mark("storage_bindings_enter")
            try:
                self.native.UseProgram(self.compute.handle)
                self.screen_bounds(self.compute.uniforms["screenBounds"], *screen_bounds)
                self.uniform_int(self.compute.uniforms["shadowCount"], self.body_cursor)
                if stage:
                    stage.mark("program_uniform_state")
                self.dispatch(count, 1, 1)
                if stage:
                    stage.mark("dispatch")
                self.barrier(GL.GL_SHADER_STORAGE_BARRIER_BIT | GL.GL_COMMAND_BARRIER_BIT)
                if stage:
                    stage.mark("memory_barrier")
            finally:
                self.native.UseProgram(old_program)
                if stage:
                    stage.mark("restore_program")
        if stage:
            stage.mark("storage_bindings_exit")
        # 간접 그리기와 화면 교체 전에 Compute 작업을 넘긴다. GPU 완료는 기다리지 않는다.
        self.flush_commands()
        if stage:
            stage.mark("flush_commands")

    @contextmanager
    def bindings(self):
        target = GL.GL_DRAW_INDIRECT_BUFFER
        old = self.native.integer(GL.GL_DRAW_INDIRECT_BUFFER_BINDING)
        with super().bindings():
            try:
                self.native.BindBuffer(target, self.compute_buffers[3])
                yield
            finally:
                self.native.BindBuffer(target, old)

    def _draw_range(self, first, count):
        self.draw_indirect(GL.GL_TRIANGLE_STRIP, self.command_slots[first] * COMMAND_BYTES)

    def close(self):
        self.cpp_batch = None
        if self.compute_buffers:
            GL.glDeleteBuffers(len(self.compute_buffers), self.compute_buffers)
            self.compute_buffers = ()
        if self.compute is not None:
            self.compute.close()
            self.compute = None
        super().close()
