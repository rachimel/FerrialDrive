"""Small Enemy 3D Bench · 소형 적 아틀라스/3D 비교
현행 군집 아틀라스 인스턴스 제출과 소형 적 블록아웃 r28의 3D 인스턴스 메시 후보를 같은 입력·해상도로 그린다.
적 렌더만 떼어 내 프레임 시간·CPU 제출·GPU 시간·메모리를 기록한다. 본편 경로에는 연결하지 않는다.
매니페스트가 없으면 공개 도형 시연 형상을 쓴다. 아틀라스 경로는 로컬 군집 아틀라스가 필요하다.
"""

import argparse
import ctypes as ct
import json
import os
from pathlib import Path
import subprocess
import sys
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]
UNIT_TEST_ENTRYPOINT = "standalone"
UNIT_TEST_PRESETS = (
    {"id": "mesh_180", "label": "3D 후보 · 180기", "args": ["--path", "mesh", "--count", "180", "--frames", "0"]},
    {"id": "atlas_180", "label": "현행 아틀라스 · 180기", "args": ["--path", "atlas", "--count", "180", "--frames", "0"]},
    {"id": "mesh_1000", "label": "3D 후보 · 1,000기", "args": ["--path", "mesh", "--count", "1000", "--frames", "0"]},
    {"id": "atlas_1000", "label": "현행 아틀라스 · 1,000기", "args": ["--path", "atlas", "--count", "1000", "--frames", "0"]},
    {"id": "sweep", "label": "전체 비교 측정(별도 프로세스)", "args": ["--sweep"], "cli_only": True},
)

MANIFEST = ROOT / "Tools/blender_pipeline/workspace/enemy_small_blockout/manifest.json"
CROWD_ATLAS = ROOT / "data/runtime/part_motion/enemy_combined_r03/crowd_atlas.json"
SPRITE_SCALE = 1.25  # samples/combat_test_v1_5의 rendering.sprite_scale
SHADOW_OPACITY = .45
GROUND = (58, 62, 56)
FIXED_DT = 1 / 60
WALK_CYCLE_SECONDS = 1.0
ROLE_SHARE = (.6, .2, .1, .1)
SCREEN_DIRECTIONS = ("e", "se", "s", "sw", "w", "nw", "n", "ne")
PATHS = ("empty", "atlas", "mesh")


# ---------------------------------------------------------------------------
# 같은 입력


class Crowd:
    """고정 시드·고정 dt의 무리. 화면 안에서 감싸 돌아 기체 수가 유지된다.

    motion="walk"는 모두 걷는다. motion="mixed"는 기체마다 걷기 → 근접(준비·공격·회수)·사격·피격·Break·사망을
    무작위로 오가며, 전환 때 이전 클립의 멈춘 자세에서 새 클립으로 80ms 동안 섞는다(본편 인간형과 같은 길이).
    """

    TRANSITION_SECONDS = .08
    HIT_SECONDS = .3

    def __init__(self, count, width, height, seed=20261205, *, lineup=None, motion="walk"):
        import numpy as np

        from ferrial_drive.rendering.small_enemy_mesh import CLIPS

        self.np = np
        self.motion = motion
        self.durations = np.array([seconds for _, seconds, _ in CLIPS])
        self.loops = np.array([loop for _, _, loop in CLIPS])
        rng = np.random.default_rng(seed)
        self.rng = np.random.default_rng(seed + 1)
        self.width, self.height = width, height
        self.margin = 60.
        if lineup:
            # walk: 역할 4행 × 걷기 위상 6열. clips: 클립 8행 × 진행률 6열(돌격). 모두 정지.
            rows = 4 if lineup == "walk" else len(CLIPS)
            columns = 6
            grid = np.array([(c, r) for r in range(rows) for c in range(columns)], dtype=float)
            n = len(grid)
            self.position = np.column_stack((width * (grid[:, 0] + .5) / columns,
                                             height * (grid[:, 1] + .7) / (rows + .4)))
            self.heading = np.full(n, np.pi / 6)
            self.turn = np.zeros(n)
            self.speed_px = np.zeros(n)
            if lineup == "walk":
                self.clip = np.zeros(n, dtype=int)
                self.seconds = grid[:, 0] / columns * self.durations[0]
                self.role = grid[:, 1].astype(np.float32)
            else:
                self.clip = grid[:, 1].astype(int)
                self.seconds = grid[:, 0] / (columns - 1) * self.durations[self.clip] * .999
                self.role = np.zeros(n, dtype=np.float32)
            self._reset_blend(n)
            self.motion = "frozen"
            return
        self.position = np.column_stack((rng.uniform(0, width, count), rng.uniform(0, height, count)))
        self.heading = rng.uniform(-np.pi, np.pi, count)
        self.turn = rng.uniform(-.6, .6, count)
        self.speed_px = rng.uniform(.6, 1.4, count) * 4 * 25.6  # 4m/s 안팎
        self.clip = np.zeros(count, dtype=int)
        self.seconds = rng.uniform(0, 1, count) * self.durations[0]
        bounds = np.cumsum(ROLE_SHARE)
        self.role = np.searchsorted(bounds, (np.arange(count) + .5) / max(count, 1)).astype(np.float32)
        rng.shuffle(self.role)
        self._reset_blend(count)

    def _reset_blend(self, count):
        np = self.np
        self.previous_clip = self.clip.copy()
        self.previous_seconds = self.seconds.copy()
        self.since = np.full(count, 1.)
        self.hit_angle = np.zeros(count)
        self.hit_amount = np.zeros(count)

    @property
    def weight(self):
        x = self.np.clip(self.since / self.TRANSITION_SECONDS, 0, 1)
        return x * x * (3 - 2 * x)

    def _switch(self, mask, clip):
        if not mask.any():
            return
        self.previous_clip[mask] = self.clip[mask]
        self.previous_seconds[mask] = self.np.minimum(self.seconds[mask], self.durations[self.clip[mask]])
        self.clip[mask] = clip if self.np.isscalar(clip) else clip[mask]
        self.seconds[mask] = 0
        self.since[mask] = 0

    def update(self, dt):
        np = self.np
        if self.motion == "frozen":
            return
        walking = self.clip == 0
        self.heading += self.turn * dt
        direction = np.column_stack((np.cos(self.heading), np.sin(self.heading)))
        self.position += direction * (self.speed_px * walking * dt)[:, None]
        low, high = -self.margin, np.array((self.width, self.height)) + self.margin
        span = high - low
        self.position = (self.position - low) % span + low
        stride = np.where(walking, self.speed_px / (4 * 25.6), 1.)
        self.seconds += dt * stride
        self.since += dt
        self.hit_amount = np.maximum(0, self.hit_amount - dt / self.HIT_SECONDS)
        if self.motion != "mixed":
            self.seconds = np.where(walking, self.seconds % self.durations[0], self.seconds)
            return
        self.seconds = np.where(walking, self.seconds % self.durations[0], self.seconds)
        # 단발 클립이 끝나면 다음 단계 또는 걷기로 돌아간다.
        ended = ~self.loops[self.clip] & (self.seconds >= self.durations[self.clip])
        following = np.array([0, 2, 3, 0, 0, 0, 0, 0])  # windup→attack→recovery, 나머지→walk
        self._switch(ended, following[self.clip])
        # 걷는 기체의 행동 시작(기체·프레임마다 같은 난수열 → 두 경로 입력이 같다).
        u = self.rng.random(len(self.clip))
        walking = self.clip == 0
        assault, ranged = self.role == 0, self.role == 1
        self._switch(walking & assault & (u < .004), 1)
        self._switch(walking & ranged & (u < .008), 4)
        hit = walking & (u >= .02) & (u < .023)
        self._switch(hit, 5)
        self.hit_amount[hit] = 1
        self.hit_angle[hit] = self.rng.uniform(-np.pi, np.pi, hit.sum())
        self._switch(walking & (u >= .03) & (u < .0306), 6)
        self._switch(walking & (u >= .04) & (u < .0406), 7)

    def visible(self, pad):
        x, y = self.position[:, 0], self.position[:, 1]
        return (x > -pad) & (x < self.width + pad) & (y > -pad) & (y < self.height + pad)

    def histogram(self):
        return self.np.bincount(self.clip, minlength=len(self.durations))


# ---------------------------------------------------------------------------
# 경로


class EmptyPath:
    name = "empty"

    def __init__(self, *_args):
        self.submits = 0

    def prepare(self, crowd):
        return 0

    def upload(self, crowd):
        pass

    def draw_shadows(self):
        pass

    def draw_bodies(self):
        pass

    def gpu_bytes(self):
        return {"total": 0}

    def close(self):
        pass


class AtlasPath:
    """현행 `EnemyCrowdAtlas` 텍스처·타일 표와 `CrowdInstanceFrame` 셰이더로 그림자·본체 쿼드를 제출한다."""

    name = "atlas"

    def __init__(self, pico, size, options):
        import numpy as np
        from array import array

        from ferrial_drive.rendering.crowd_instance_frame import CrowdInstanceFrame
        from ferrial_drive.rendering.enemy_crowd_atlas import EnemyCrowdAtlas

        self.np = np
        if not CROWD_ATLAS.exists():
            raise SystemExit(f"군집 아틀라스가 없다: {CROWD_ATLAS}")
        self.atlas = EnemyCrowdAtlas(pico, CROWD_ATLAS)
        atlas = self.atlas
        tiles = array("f")
        index_of = {}

        def register(source, bounds):
            index_of[id(source)] = len(tiles) // 8
            tiles.extend((source.x / atlas.width, source.y / atlas.height, (source.x + source.w) / atlas.width,
                          (source.y + source.h) / atlas.height, *bounds))

        for motions in (*atlas.profiles.values(), *atlas.shadow_clips.values()):
            for clip in motions.values():
                for rows in clip["directions"].values():
                    for source, bounds in rows:
                        register(source, bounds)
        for source, bounds in atlas.shadows.values():
            register(source, bounds)
        register(atlas.shadow_source, (-1, -.5, 2, 1))
        self.tile_bytes = len(tiles) * 4
        self.frame = CrowdInstanceFrame(pico, tiles)
        # 클립 번호(small_enemy_mesh.CLIPS 순서) → 현행 소형 아틀라스 동작. 소형 아틀라스에는 사격·사망이 없어
        # 사격은 attack, 사망은 break 타일을 쓴다. 근접 3단은 attack 3프레임을 단계별로 쓴다.
        small = atlas.profiles["small"]
        motions = ("move", "attack", "hit", "break")
        frames = max(len(small[m]["starts"]) for m in motions)
        self.body_tiles = np.zeros((len(motions), 8, frames), dtype=np.float32)
        self.frame_counts = np.array([len(small[m]["starts"]) for m in motions])
        for m, motion in enumerate(motions):
            for d, direction in enumerate(SCREEN_DIRECTIONS):
                ids = [index_of[id(source)] for source, _ in small[motion]["directions"][direction]]
                self.body_tiles[m, d, :len(ids)] = ids
                self.body_tiles[m, d, len(ids):] = ids[-1]
        self.clip_motion = np.array([0, 1, 1, 1, 1, 2, 3, 3])
        # 근접 준비·공격·회수는 attack 0·1·2번 프레임 구간, 나머지는 진행률을 프레임에 비례시킨다.
        self.clip_frame_base = np.array([0, 0, 1, 2, 0, 0, 0, 0], dtype=float)
        self.clip_frame_span = np.array([0, 1, 1, 1, 0, 0, 0, 0], dtype=float)
        fallback = index_of[id(atlas.shadow_source)]
        self.shadow_tiles = np.array([index_of[id(atlas.shadows[("small", d)][0])] if ("small", d) in atlas.shadows
                                      else fallback for d in SCREEN_DIRECTIONS], dtype=np.float32)
        self.shadow_fallback = np.array([d not in [k[1] for k in atlas.shadows if k[0] == "small"]
                                         for d in SCREEN_DIRECTIONS])
        self.scale = SPRITE_SCALE * options.atlas_scale
        self.rows = None
        self.shadow_count = self.body_count = 0
        self.scope = None

    @property
    def submits(self):
        return self.frame.submits

    def prepare(self, crowd):
        np = self.np
        mask = crowd.visible(120)
        position = crowd.position[mask]
        heading = crowd.heading[mask]
        clip = crowd.clip[mask]
        progress = np.clip(crowd.seconds[mask] / crowd.durations[clip], 0, .9999)
        direction = np.floor(heading * 4 / np.pi + .5).astype(int) % 8
        motion = self.clip_motion[clip]
        span = self.clip_frame_span[clip]
        whole = self.frame_counts[motion]
        frame = np.where(span > 0, self.clip_frame_base[clip] + progress * span, progress * whole).astype(int)
        frame = np.minimum(frame, whole - 1)
        order = np.argsort(position[:, 1], kind="stable")  # 발밑 깊이 순
        count = len(order)
        rows = np.empty((2 * count, 4), dtype=np.float32)
        shadow_scale = np.where(self.shadow_fallback[direction], 24 * .45, self.scale)
        rows[:count, 0:2] = position[order]
        rows[:count, 2] = shadow_scale[order]
        rows[:count, 3] = self.shadow_tiles[direction[order]]
        rows[count:, 0:2] = position[order]
        rows[count:, 2] = self.scale
        rows[count:, 3] = self.body_tiles[motion[order], direction[order], frame[order]]
        self.rows = rows
        self.shadow_count = self.body_count = count
        return count

    def upload(self, crowd):
        from contextlib import ExitStack

        frame = self.frame
        self.scope = ExitStack()
        self.scope.enter_context(frame.bindings())
        frame.uploads = frame.submits = 0
        frame.instances = len(self.rows)
        frame.body_cursor = self.shadow_count
        if len(self.rows):
            frame._upload(frame.buffers[1], _ArrayView(self.rows), 0x88E0)  # GL_STREAM_DRAW
            frame.uploads = 1
        frame.active = True

    def draw_shadows(self):
        self.frame.draw(self.atlas.texture, 0, self.shadow_count, round(SHADOW_OPACITY * 255))

    def draw_bodies(self):
        self.frame.draw(self.atlas.texture, self.shadow_count, self.body_count, 255)
        self.scope.close()

    def gpu_bytes(self):
        instances = self.rows.nbytes if self.rows is not None else 0
        return {"atlas_texture_bytes": self.atlas.bytes, "tile_bytes": self.tile_bytes,
                "row_bytes": instances, "total": self.atlas.bytes + self.tile_bytes + instances}

    def close(self):
        self.frame.close()
        self.atlas.close()


class _ArrayView:
    """`CrowdInstanceFrame._upload`가 기대하는 array 인터페이스로 NumPy 배열을 넘긴다."""

    def __init__(self, values):
        self.values = values
        self.itemsize = values.itemsize

    def __len__(self):
        return self.values.size

    def buffer_info(self):
        return self.values.ctypes.data, self.values.size


class MeshPath:
    name = "mesh"

    def __init__(self, pico, size, options):
        import numpy as np

        from ferrial_drive.rendering.small_enemy_mesh import (TEXTURE_KINDS, BlockoutGeometry, SmallEnemyMeshBatch,
                                                              demo_operations, folder_uppers, load_blockout,
                                                              load_part_mesh)


        self.np = np
        if MANIFEST.exists() and not options.demo:
            self.geometry, self.source = load_blockout(MANIFEST), "r28_manifest"
        else:
            self.geometry, self.source = BlockoutGeometry(demo_operations()), "demo"
        if options.part_mesh:
            # 텍스처 강체 부품 하체(lower.npz + 기본색·노멀·Energy png)로 하체를 바꾸고 블록아웃은 상체만 쓴다.
            # 같은 폴더의 upper_<역할>.npz가 있으면 그 역할의 상체도 부품 상체로 바꾼다.
            folder = Path(options.part_mesh)
            self.geometry = load_part_mesh(folder / "lower.npz", self.geometry,
                                           {kind: folder / f"{kind}.png" for kind in TEXTURE_KINDS},
                                           folder_uppers(folder))
            self.source = f"part_mesh:{folder.name}"
        self.batch = SmallEnemyMeshBatch(pico, self.geometry, size, msaa=options.msaa,
                                         shadow_opacity=0 if options.no_shadow else SHADOW_OPACITY,
                                         blend_samples=options.blend_samples, shadow_proxy=options.shadow_proxy,
                                         shadow_depth=options.shadow_depth, shadow_divisor=options.shadow_divisor,
                                         indexed=options.indexed, bone_pass=options.bone_pass,
                                         detail=int(options.detail), direct_body=options.direct_body,
                                         backface_cull=options.backface_cull,
                                         lighting=Path(options.lighting) if options.lighting else None)
        self.front_to_back = options.front_to_back
        self.scale = options.mesh_scale
        self.counts = (0, 0, 0, 0)
        self.rows = None

    @property
    def submits(self):
        return self.batch.submits

    def prepare(self, crowd):
        np = self.np
        mask = crowd.visible(200 * self.scale)
        role = crowd.role[mask]
        if self.front_to_back:
            # 역할 묶음 안에서 화면 앞(발밑 y가 큰 쪽)부터 그려 깊이 조기 기각을 늘린다.
            order = np.lexsort((-crowd.position[mask][:, 1], role))
        else:
            order = np.argsort(role, kind="stable")
        count = len(order)
        rows = np.zeros((count, 16), dtype=np.float32)
        index = np.flatnonzero(mask)[order]
        rows[:, 0:2] = crowd.position[index]
        rows[:, 2] = -crowd.heading[index]  # 화면 y는 아래, 모델 북쪽은 위
        rows[:, 3] = self.scale
        rows[:, 4] = crowd.previous_clip[index]
        rows[:, 5] = crowd.previous_seconds[index]
        rows[:, 6] = crowd.clip[index]
        rows[:, 7] = crowd.seconds[index]
        rows[:, 8] = crowd.weight[index]
        rows[:, 9] = role[order]
        rows[:, 10] = -crowd.hit_angle[index]
        rows[:, 11] = crowd.hit_amount[index]
        self.counts = tuple(int(value) for value in np.bincount(role.astype(int), minlength=4)[:4])
        self.rows = rows
        return count

    def upload(self, crowd):
        self.batch.upload_rows(self.rows)

    def draw_shadows(self):
        self.batch.draw_shadows(self.counts)

    def draw_bodies(self):
        self.batch.draw_bodies(self.counts)

    def gpu_bytes(self):
        return self.batch.gpu_bytes()

    def close(self):
        self.batch.close()


# ---------------------------------------------------------------------------
# 계측


class GpuStamps:
    """프레임별 GL_TIMESTAMP 3개(시작·그림자 뒤·본체 뒤). 결과는 4프레임 뒤에 기다리지 않고 읽는다."""

    RING = 8

    def __init__(self, pico):
        from ferrial_drive.diagnostics.gpu_profile import bind_gl

        self.query_counter = bind_gl(pico, "glQueryCounter", None, [ct.c_uint, ct.c_uint])
        self.get_iv = bind_gl(pico, "glGetQueryObjectiv", None, [ct.c_uint, ct.c_uint, ct.c_void_p])
        self.get_u64 = bind_gl(pico, "glGetQueryObjectui64v", None, [ct.c_uint, ct.c_uint, ct.c_void_p])
        generate = bind_gl(pico, "glGenQueries", None, [ct.c_int, ct.c_void_p])
        self.delete = bind_gl(pico, "glDeleteQueries", None, [ct.c_int, ct.c_void_p])
        self.ids = (ct.c_uint * (self.RING * 3))()
        generate(self.RING * 3, self.ids)
        self.pending = {}
        self.shadow_ms, self.body_ms, self.missing = [], [], 0
        self.overhead_ns = 0
        self.value = ct.c_uint64()
        self.ready = ct.c_int()

    def mark(self, frame, slot):
        started = perf_counter_ns()
        self.query_counter(self.ids[(frame % self.RING) * 3 + slot], 0x8E28)
        if slot == 2:
            self.pending[frame] = True
        self.overhead_ns += perf_counter_ns() - started

    def collect(self, frame, measuring):
        started = perf_counter_ns()
        old = frame - 4
        if self.pending.pop(old, None):
            base = (old % self.RING) * 3
            self.get_iv(self.ids[base + 2], 0x8867, ct.byref(self.ready))
            if not self.ready.value:
                self.missing += 1
            elif measuring:
                stamps = []
                for slot in range(3):
                    self.get_u64(self.ids[base + slot], 0x8866, ct.byref(self.value))
                    stamps.append(self.value.value)
                self.shadow_ms.append((stamps[1] - stamps[0]) / 1e6)
                self.body_ms.append((stamps[2] - stamps[1]) / 1e6)
        self.overhead_ns += perf_counter_ns() - started

    def close(self):
        self.delete(self.RING * 3, self.ids)


def stats(values):
    if not values:
        return None
    import numpy as np

    array = np.asarray(values, dtype=float)
    return {"n": int(array.size), "mean": float(array.mean()), "p50": float(np.percentile(array, 50)),
            "p95": float(np.percentile(array, 95)), "p99": float(np.percentile(array, 99)), "max": float(array.max())}


def gl_strings(pico):
    from ferrial_drive.diagnostics.gpu_profile import bind_gl

    get = bind_gl(pico, "glGetString", ct.c_char_p, [ct.c_uint])
    return {name: (get(code) or b"").decode(errors="replace")
            for name, code in (("vendor", 0x1F00), ("renderer", 0x1F01), ("version", 0x1F02))}


def read_frame(pico, width, height):
    from OpenGL import GL as gl
    from PIL import Image

    gl.glBindFramebuffer(gl.GL_READ_FRAMEBUFFER, 0)
    gl.glPixelStorei(gl.GL_PACK_ALIGNMENT, 1)
    data = gl.glReadPixels(0, 0, width, height, gl.GL_RGBA, gl.GL_UNSIGNED_BYTE)
    gl.glPixelStorei(gl.GL_PACK_ALIGNMENT, 4)
    return Image.frombytes("RGBA", (width, height), data).transpose(Image.FLIP_TOP_BOTTOM).convert("RGB")


# ---------------------------------------------------------------------------
# 한 구성 실행


def run(options):
    sys.path.insert(0, str(ROOT))
    # 본편 전투와 같이 NumPy보다 먼저 OpenBLAS 작업 스레드를 1로 둔다. 빠뜨리면 스레드별 32MiB 버퍼가
    # 커밋돼 Private Bytes가 약 750MiB 늘어난다(이 PC 24 논리 CPU). 렌더 비교와 무관한 벤치 쪽 할당이다.
    from ferrial_drive.combat.numeric_runtime import configure_combat_blas

    configure_combat_blas()
    import ferrial_drive  # noqa: F401  (GL 오류 검사 설정)
    from ferrial_drive.diagnostics.texture_metrics import ProcessGpuMemory, process_memory
    from ferrial_drive.rendering.canvas import PicoCanvas

    width, height = options.width, options.height
    interactive = options.frames == 0
    result = {"path": options.path, "count": options.count, "instrument": options.instrument,
              "msaa": options.msaa, "motion": options.motion, "blend_samples": options.blend_samples,
              "shadow": {"proxy": options.shadow_proxy, "depth": options.shadow_depth,
                         "divisor": options.shadow_divisor, "off": options.no_shadow},
              "body": {"indexed": options.indexed, "bone_pass": options.bone_pass, "detail": options.detail,
                       "front_to_back": options.front_to_back, "direct": options.direct_body,
                       "backface_cull": options.backface_cull},
              "world_target": options.world_target,
              "mesh_scale": options.mesh_scale, "atlas_scale": options.atlas_scale,
              "resolution": [width, height], "fixed_dt": FIXED_DT, "warmup_frames": options.warmup,
              "measure_frames": options.frames,
              "openblas_num_threads": os.environ.get("OPENBLAS_NUM_THREADS")}
    gpu_memory = ProcessGpuMemory()
    with PicoCanvas(width, height, f"Small Enemy 3D Bench | {options.path} {options.count}",
                    driver="native_gl", vsync=False) as canvas:
        pico = canvas.pico
        result["gl"] = gl_strings(pico)
        before = {"process": process_memory(), "gpu": gpu_memory.sample()}
        path_type = {"empty": EmptyPath, "atlas": AtlasPath, "mesh": MeshPath}[options.path]
        path = path_type(pico, (width, height), options)
        crowd = Crowd(options.count, width, height, lineup=options.lineup, motion=options.motion)
        world = None
        if options.world_target:
            # 본편처럼 월드를 타깃 텍스처에 그린 뒤 화면에 복사한다. 복사는 GPU 본체 구간 밖이다.
            world = pico.SDL_CreateTexture(pico.renderer, pico.SDL_PIXELFORMAT_RGBA8888,
                                           pico.SDL_TEXTUREACCESS_TARGET, width, height)
            if not world:
                raise RuntimeError("월드 타깃 텍스처를 만들 수 없다.")
        if isinstance(path, MeshPath):
            g = path.geometry
            result["mesh"] = {"source": path.source, "triangles": g.triangles, "shadow_triangles": g.shadow_triangles,
                              "detail_triangles": [g.triangles, g.lod_triangles, g.low_triangles],
                              "vertices": int(len(g.positions)),
                              "uploaded_vertices": int(path.batch.vertex_count),
                              "bones": int(path.batch.poses.shape[1]), "pose_frames": int(path.batch.poses.shape[0]),
                              "clip_info": path.batch.clip_info.tolist(),
                              "bounds_m": [g.bounds[0].tolist(), g.bounds[1].tolist()]}
        stamps = GpuStamps(pico) if options.instrument == "full" else None
        event = pico.SDL_Event()
        frame_ns, cpu = [], {"sim": [], "prepare": [], "upload_submit": [], "present": []}
        visible = []
        submits = []
        total = options.warmup + options.frames
        frame = 0
        last = perf_counter_ns()
        try:
            while interactive or frame < total:
                while pico.SDL_PollEvent(ct.byref(event)):
                    if event.type == pico.SDL_QUIT or (event.type == pico.SDL_KEYDOWN
                                                       and event.key.keysym.sym == pico.SDLK_ESCAPE):
                        interactive = False
                        total = frame
                if not interactive and frame >= total:
                    break
                measuring = frame >= options.warmup
                timed = options.instrument == "full"
                t0 = perf_counter_ns()
                crowd.update(FIXED_DT)
                t1 = perf_counter_ns()
                shown = path.prepare(crowd)
                t2 = perf_counter_ns()
                if world:
                    pico.SDL_SetRenderTarget(pico.renderer, world)
                pico.SDL_SetRenderDrawColor(pico.renderer, *GROUND, 255)
                pico.SDL_RenderClear(pico.renderer)
                path.upload(crowd)
                before_submits = path.submits
                if stamps:
                    pico.fdrive_native_gl.external_draw()
                    stamps.mark(frame, 0)
                path.draw_shadows()
                if stamps:
                    stamps.mark(frame, 1)
                path.draw_bodies()
                if stamps:
                    stamps.mark(frame, 2)
                if world:
                    pico.SDL_SetRenderTarget(pico.renderer, None)
                    pico.SDL_RenderCopy(pico.renderer, world, None, None)
                t3 = perf_counter_ns()
                canvas.present()
                t4 = perf_counter_ns()
                if stamps:
                    stamps.collect(frame, measuring)
                now = perf_counter_ns()
                if measuring:
                    frame_ns.append(now - last)
                    visible.append(shown)
                    clip_sum = crowd.histogram() + (clip_sum if measuring and frame > options.warmup else 0)
                    submits.append(path.submits - before_submits)
                    if timed:
                        cpu["sim"].append((t1 - t0) / 1e6)
                        cpu["prepare"].append((t2 - t1) / 1e6)
                        cpu["upload_submit"].append((t3 - t2) / 1e6)
                        cpu["present"].append((t4 - t3) / 1e6)
                if frame == options.warmup:
                    result["memory_after_warmup"] = {"process": process_memory(), "gpu": gpu_memory.sample(),
                                                     "logical_gpu": path.gpu_bytes()}
                last = now
                frame += 1
            if options.capture:
                # 측정이 끝난 뒤 기록하지 않는 프레임을 하나 더 그려 찍는다. 읽기 대기가 측정 프레임에 섞이지 않는다.
                crowd.update(FIXED_DT)
                path.prepare(crowd)
                if world:
                    pico.SDL_SetRenderTarget(pico.renderer, world)
                pico.SDL_SetRenderDrawColor(pico.renderer, *GROUND, 255)
                pico.SDL_RenderClear(pico.renderer)
                path.upload(crowd)
                path.draw_shadows()
                path.draw_bodies()
                if world:
                    pico.SDL_SetRenderTarget(pico.renderer, None)
                    pico.SDL_RenderCopy(pico.renderer, world, None, None)
                pico.fdrive_native_gl.external_draw()
                read_frame(pico, width, height).save(options.capture)
                result["capture"] = {"file": str(options.capture), "after_frames": frame}
        finally:
            result["memory_before_path"] = before
            if stamps:
                result["gpu_ms"] = {"shadow": stats(stamps.shadow_ms), "body": stats(stamps.body_ms),
                                    "total": stats([a + b for a, b in zip(stamps.shadow_ms, stamps.body_ms)]),
                                    "missing_results": stamps.missing}
                result["instrument_overhead_ms_per_frame"] = stamps.overhead_ns / 1e6 / max(1, frame)
                stamps.close()
            path.close()
            if world:
                pico.SDL_DestroyTexture(world)
    gpu_memory.close()
    frame_ms = [value / 1e6 for value in frame_ns]
    result["frame_ms"] = stats(frame_ms)
    if frame_ms:
        result["fps_mean"] = 1000 / result["frame_ms"]["mean"]
    result["visible"] = stats(visible)
    if frame_ns:
        result["clip_share"] = (clip_sum / clip_sum.sum()).round(4).tolist()
    result["submits_per_frame"] = stats(submits)
    if options.instrument == "full":
        result["cpu_ms"] = {name: stats(values) for name, values in cpu.items()}
        # perf_counter_ns 5회 호출 비용을 직접 측정해 분리한다.
        started = perf_counter_ns()
        for _ in range(10000):
            perf_counter_ns()
        result["timer_call_ns"] = (perf_counter_ns() - started) / 10000
    if options.json:
        Path(options.json).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        print(json.dumps({key: result.get(key) for key in ("path", "count", "frame_ms", "gpu_ms")},
                         ensure_ascii=False, indent=2))
    return 0


# ---------------------------------------------------------------------------
# 전체 비교


SWEEP_SETS = {
    # 1차: 걷기만, 해상도·MSAA·크기 대조.
    "walk": (
        ("empty", ["--path", "empty"]),
        ("atlas", ["--path", "atlas"]),
        ("mesh", ["--path", "mesh", "--blend-samples", "2"]),
        ("mesh_msaa4", ["--path", "mesh", "--msaa", "4", "--blend-samples", "2"]),
        ("mesh_half", ["--path", "mesh", "--mesh-scale", ".5", "--blend-samples", "2"]),
    ),
    # 2차: 동작 세트. 혼합 무리(걷기·근접 3단·사격·피격·Break·사망)와 전환 블렌딩.
    "motion": (
        ("empty", ["--path", "empty"]),
        ("atlas_mix", ["--path", "atlas", "--motion", "mixed"]),
        ("atlas_mix_x2", ["--path", "atlas", "--motion", "mixed", "--atlas-scale", "2"]),
        ("mesh_walk2", ["--path", "mesh", "--blend-samples", "2"]),
        ("mesh_walk4", ["--path", "mesh", "--blend-samples", "4"]),
        ("mesh_mix4", ["--path", "mesh", "--motion", "mixed", "--blend-samples", "4"]),
        ("mesh_mix4_half", ["--path", "mesh", "--motion", "mixed", "--blend-samples", "4", "--mesh-scale", ".5"]),
    ),
    # 3차: 그림자 개선안. 모두 혼합 무리·4샘플.
    "shadow": (
        ("mesh_mix4", ["--path", "mesh", "--motion", "mixed"]),
        ("shadow_off", ["--path", "mesh", "--motion", "mixed", "--no-shadow"]),
        ("shadow_depth", ["--path", "mesh", "--motion", "mixed", "--shadow-depth"]),
        ("shadow_proxy", ["--path", "mesh", "--motion", "mixed", "--shadow-proxy"]),
        ("shadow_half", ["--path", "mesh", "--motion", "mixed", "--shadow-divisor", "2"]),
        ("shadow_all", ["--path", "mesh", "--motion", "mixed", "--shadow-proxy", "--shadow-depth",
                        "--shadow-divisor", "2"]),
    ),
    # 4차: 본체 개선안. 모두 혼합 무리·4샘플·그림자 개선 셋 다 켠 상태가 기준.
    "body": tuple((name, ["--path", "mesh", "--motion", "mixed", "--shadow-proxy", "--shadow-depth",
                          "--shadow-divisor", "2"] + extra) for name, extra in (
        ("body_base", []),
        ("body_indexed", ["--indexed"]),
        ("body_bones", ["--bone-pass"]),
        ("body_sort", ["--front-to-back"]),
        ("body_lod", ["--body-lod"]),
        ("body_all", ["--indexed", "--bone-pass", "--front-to-back"]),
        ("body_all_lod", ["--indexed", "--bone-pass", "--front-to-back", "--body-lod"]),
    )),
    # 5차: 본체 2차. 사용자가 고른 중간 폴리 수(--detail 1)에 개선을 쌓는다. 모두 월드 타깃 텍스처에 그린다.
    "body2": tuple((name, ["--path", "mesh", "--motion", "mixed", "--shadow-proxy", "--shadow-depth",
                           "--shadow-divisor", "2", "--world-target"] + extra) for name, extra in (
        ("b2_base", []),
        ("b2_detail1", ["--detail", "1"]),
        ("b2_d1_cull", ["--detail", "1", "--backface-cull"]),
        ("b2_d1_cull_direct", ["--detail", "1", "--backface-cull", "--direct-body"]),
        ("b2_d1_all", ["--detail", "1", "--backface-cull", "--direct-body", "--indexed", "--bone-pass"]),
    )),
}
CAPTURE_VARIANTS = ("atlas", "mesh", "mesh_msaa4", "atlas_mix", "atlas_mix_x2", "mesh_mix4", "shadow_depth",
                    "shadow_proxy", "shadow_half", "shadow_all", "body_base", "body_all", "body_lod",
                    "body_all_lod", "b2_base", "b2_detail1", "b2_d1_all")


def sweep(options):
    stamp = options.output or str(ROOT / "output/enemy_mesh_feasibility" / "sweep")
    out = Path(stamp)
    out.mkdir(parents=True, exist_ok=True)
    runs = []
    base = [sys.executable, str(Path(__file__).resolve()), "--width", str(options.width),
            "--height", str(options.height), "--warmup", str(options.warmup), "--frames", str(options.frames)]
    counts = [int(value) for value in options.counts.split(",")]
    for variant, args in SWEEP_SETS[options.set]:
        for count in ([0] if variant == "empty" else counts):
            for mode, repeat in (("none", options.repeats), ("full", 1)):
                for index in range(repeat):
                    name = f"{variant}_{count}_{mode}_{index}"
                    command = base + args + ["--count", str(count), "--instrument", mode,
                                             "--json", str(out / f"{name}.json")]
                    if mode == "none" and index == 0 and variant in CAPTURE_VARIANTS:
                        # 측정 600프레임 뒤 기록하지 않는 프레임에서 찍는다(측정값에 영향 없음).
                        command += ["--capture", str(out / f"capture_{variant}_{count}.png")]
                    print(name, flush=True)
                    subprocess.run(command, check=True)
                    runs.append(name)
    (out / "index.json").write_text(json.dumps(runs, indent=2), encoding="utf-8")
    return 0


def parse(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--path", choices=PATHS, default="mesh")
    parser.add_argument("--count", type=int, default=180)
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--warmup", type=int, default=120)
    parser.add_argument("--frames", type=int, default=600, help="0이면 창을 닫을 때까지 직접 확인한다.")
    parser.add_argument("--instrument", choices=("none", "full"), default="none")
    parser.add_argument("--msaa", type=int, default=0)
    parser.add_argument("--mesh-scale", type=float, default=1.)
    parser.add_argument("--atlas-scale", type=float, default=1.)
    parser.add_argument("--demo", action="store_true", help="r28 매니페스트 대신 공개 도형을 쓴다.")
    parser.add_argument("--capture")
    parser.add_argument("--lineup", choices=("walk", "clips"), help="정지 정렬 배치: 역할×걷기 위상 또는 클립×진행률.")
    parser.add_argument("--motion", choices=("walk", "mixed"), default="walk")
    parser.add_argument("--blend-samples", type=int, choices=(2, 4), default=4)
    parser.add_argument("--shadow-proxy", action="store_true", help="그림자에 저폴리 대리 형상을 쓴다.")
    parser.add_argument("--shadow-depth", action="store_true", help="그림자 마스크에 깊이를 붙여 겹침을 조기 기각한다.")
    parser.add_argument("--shadow-divisor", type=int, choices=(1, 2, 4), default=1)
    parser.add_argument("--no-shadow", action="store_true", help="그림자를 그리지 않는다(바닥값 측정용).")
    parser.add_argument("--indexed", action="store_true", help="같은 정점을 합쳐 인덱스로 그린다.")
    parser.add_argument("--bone-pass", action="store_true", help="컴퓨트로 기체×본 행렬을 먼저 만든다.")
    parser.add_argument("--detail", choices=("0", "1", "2"), default="0",
                        help="본체 고정 폴리 수 후보(0 원본, 1 중간, 2 낮음).")
    parser.add_argument("--body-lod", dest="detail", action="store_const", const="1",
                        help="--detail 1과 같다(이전 기록 재현).")
    parser.add_argument("--backface-cull", action="store_true", help="본체 패스에서 뒷면을 버린다.")
    parser.add_argument("--lighting", help="플레이어 조명 파일(lighting.json). 주면 플레이어와 같은 PBR로 그린다.")
    parser.add_argument("--part-mesh", help="텍스처 강체 부품 하체 폴더(lower.npz·basecolor/normal/energy.png).")
    parser.add_argument("--direct-body", action="store_true", help="본체를 월드 타깃에 직접 그린다(합성 제거).")
    parser.add_argument("--world-target", action="store_true", help="월드를 타깃 텍스처에 그린 뒤 화면에 복사한다.")
    parser.add_argument("--front-to-back", action="store_true", help="역할 묶음 안에서 앞쪽 기체부터 그린다.")
    parser.add_argument("--json")
    parser.add_argument("--sweep", action="store_true")
    parser.add_argument("--set", choices=tuple(SWEEP_SETS), default="motion")
    parser.add_argument("--counts", default="30,180,1000")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--output")
    return parser.parse_args(argv)


def summarize(folder):
    """sweep 결과를 변형·기체 수별로 묶어 summary.json과 표를 만든다."""
    from statistics import median

    folder = Path(folder)
    groups = {}
    for file in sorted(folder.glob("*_none_*.json")) + sorted(folder.glob("*_full_*.json")):
        data = json.loads(file.read_text(encoding="utf-8"))
        variant, count, mode, _ = file.stem.rsplit("_", 3)
        groups.setdefault((variant, int(count)), {}).setdefault(mode, []).append(data)
    rows = []
    for (variant, count), modes in sorted(groups.items(), key=lambda item: (item[0][1], item[0][0])):
        plain = modes.get("none", [])
        full = (modes.get("full") or [None])[0]
        row = {"variant": variant, "count": count, "repeats": len(plain),
               "frame_mean_ms": median(run["frame_ms"]["mean"] for run in plain),
               "frame_p99_ms": median(run["frame_ms"]["p99"] for run in plain),
               "frame_mean_ms_runs": [run["frame_ms"]["mean"] for run in plain],
               "visible": plain[0]["visible"]["mean"] if plain and plain[0]["visible"] else 0,
               "submits": plain[0]["submits_per_frame"]["mean"] if plain and plain[0]["submits_per_frame"] else 0,
               "logical_gpu_bytes": plain[0]["memory_after_warmup"]["logical_gpu"]["total"] if plain else None,
               "clip_share": plain[0].get("clip_share") if plain else None,
               "openblas_num_threads": plain[0].get("openblas_num_threads") if plain else None}
        if plain:
            memory = plain[0]["memory_after_warmup"]
            before = plain[0]["memory_before_path"]
            row["private_bytes"] = memory["process"].get("private_bytes")
            row["private_delta_bytes"] = (memory["process"].get("private_bytes", 0)
                                          - before["process"].get("private_bytes", 0))
            gpu = memory["gpu"]
            row["wddm_dedicated_bytes"] = gpu.get("dedicated_bytes")
            row["wddm_shared_bytes"] = gpu.get("shared_bytes")
            row["wddm_dedicated_delta_bytes"] = ((gpu.get("dedicated_bytes") or 0)
                                                 - (before["gpu"].get("dedicated_bytes") or 0))
        if full:
            row["frame_mean_ms_instrumented"] = full["frame_ms"]["mean"]
            row["gpu_shadow_ms"] = full["gpu_ms"]["shadow"]["mean"] if full["gpu_ms"]["shadow"] else None
            row["gpu_body_ms"] = full["gpu_ms"]["body"]["mean"] if full["gpu_ms"]["body"] else None
            row["gpu_total_p99_ms"] = full["gpu_ms"]["total"]["p99"] if full["gpu_ms"]["total"] else None
            row["gpu_missing"] = full["gpu_ms"]["missing_results"]
            row["cpu_ms"] = {name: value["mean"] for name, value in full["cpu_ms"].items() if value}
            row["cpu_p99_ms"] = {name: value["p99"] for name, value in full["cpu_ms"].items() if value}
            row["instrument_overhead_ms"] = full["instrument_overhead_ms_per_frame"]
            row["timer_call_ns"] = full["timer_call_ns"]
            row["gl"] = full["gl"]["renderer"]
            if "mesh" in full:
                row["mesh"] = full["mesh"]
        rows.append(row)
    (folder / "summary.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    header = "| 변형 | 기체 | 프레임 평균/p99 ms(무계측) | GPU 그림자/본체 ms | CPU 준비/제출 ms | 논리 GPU MiB | 제출/프레임 |"
    lines = [header, "|" + "---|" * 7]
    for row in rows:
        cpu = row.get("cpu_ms", {})
        lines.append(f"| {row['variant']} | {row['count']} | {row['frame_mean_ms']:.3f} / {row['frame_p99_ms']:.3f} | "
                     f"{row.get('gpu_shadow_ms') or 0:.3f} / {row.get('gpu_body_ms') or 0:.3f} | "
                     f"{cpu.get('prepare', 0):.3f} / {cpu.get('upload_submit', 0):.3f} | "
                     f"{(row['logical_gpu_bytes'] or 0) / 2**20:.2f} | {row['submits']:.0f} |")
    table = "\n".join(lines)
    (folder / "summary.md").write_text(table + "\n", encoding="utf-8")
    print(table)
    return 0


def main(argv=None):
    if argv is None and len(sys.argv) == 3 and sys.argv[1] == "--summarize":
        return summarize(sys.argv[2])
    options = parse(argv)
    os.chdir(ROOT)
    return sweep(options) if options.sweep else run(options)


if __name__ == "__main__":
    raise SystemExit(main())
