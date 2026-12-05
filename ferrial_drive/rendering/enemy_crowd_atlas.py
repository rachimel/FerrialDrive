"""원거리 적이 공유하는 고정 크기 포즈 시트."""

from bisect import bisect_right
from array import array
import ctypes as ct
import json
from struct import Struct
import zlib

from .canvas import renderer_name


CROWD_ATLAS_SIZE = 1024
CROWD_CELL_SIZE = 64
MAX_QUADS = 512
QUAD = Struct("=" + "ff4sff" * 4)


class EnemyCrowdAtlas:
    def __init__(self, pico, source):
        self.pico = pico
        document = json.loads(source.read_bytes())
        version, size = document.get("version"), document.get("size")
        if version in (1, 2) and size == CROWD_ATLAS_SIZE:
            width = height = size
        elif (version == 3 and isinstance(size, list) and len(size) == 2
              and size[0] == CROWD_ATLAS_SIZE and type(size[1]) is int
              and size[1] >= CROWD_ATLAS_SIZE and size[1] % CROWD_CELL_SIZE == 0):
            width, height = size
        else:
            raise ValueError("지원하지 않는 군집 아틀라스 형식이다.")
        self.width, self.height = width, height
        self.profiles = document["profiles"]
        self.shadow_clips = document.get("shadow_clips", {})
        self.bytes = width * height * 4
        data = zlib.decompress(source.with_suffix(".rgba.zlib").read_bytes())
        if len(data) != self.bytes:
            raise ValueError("군집 아틀라스의 픽셀 크기가 맞지 않는다.")
        p = self.pico
        for motions in (*self.profiles.values(), *self.shadow_clips.values()):
            for motion in motions.values():
                for direction, rows in motion["directions"].items():
                    motion["directions"][direction] = tuple((p.SDL_Rect(*row[:4]), row[4:]) for row in rows)
        self.shadows = {(kind, direction): (p.SDL_Rect(*row[:4]), row[4:])
                        for kind, directions in document.get("shadows", {}).items()
                        for direction, row in directions.items()}
        self.destination = p.SDL_Rect()
        self.vertices = self.indices = None
        self.quad_count = 0
        self.frame = None
        self.compute_frame = None
        self.flash = None
        self.shadow_source = p.SDL_Rect(width - CROWD_CELL_SIZE + 1, height - CROWD_CELL_SIZE + 1,
                                        CROWD_CELL_SIZE - 2, CROWD_CELL_SIZE - 2)

        def tile_uv(source):
            return source.x / width, source.y / height, (source.x + source.w) / width, (source.y + source.h) / height

        self.tile_uv = {id(source): tile_uv(source)
                        for motions in (*self.profiles.values(), *self.shadow_clips.values())
                        for clip in motions.values() for rows in clip["directions"].values() for source, _ in rows}
        self.tile_uv.update((id(source), tile_uv(source)) for source, _ in self.shadows.values())
        self.tile_uv[id(self.shadow_source)] = tile_uv(self.shadow_source)
        self.texture = p.SDL_CreateTexture(p.renderer, p.SDL_PIXELFORMAT_RGBA32, p.SDL_TEXTUREACCESS_STATIC,
                                           width, height)
        if not self.texture:
            raise RuntimeError("군집 아틀라스 텍스처 생성 실패")
        blend = p.SDL_ComposeCustomBlendMode(p.SDL_BLENDFACTOR_ONE, p.SDL_BLENDFACTOR_ONE_MINUS_SRC_ALPHA,
                p.SDL_BLENDOPERATION_ADD, p.SDL_BLENDFACTOR_ONE, p.SDL_BLENDFACTOR_ONE_MINUS_SRC_ALPHA,
                p.SDL_BLENDOPERATION_ADD)
        if (p.SDL_UpdateTexture(self.texture, None, ct.c_char_p(data), width * 4)
                or p.SDL_SetTextureBlendMode(self.texture, blend)
                or p.SDL_SetTextureScaleMode(self.texture, p.SDL_ScaleModeLinear)):
            self.close()
            raise RuntimeError("군집 아틀라스 업로드 또는 블렌딩 설정 실패")

    def supports(self, kind, playback):
        motion, direction, _ = playback
        clip = self.profiles.get(kind, {}).get(motion)
        return clip is not None and direction in clip["directions"]

    def prepare_instances(self, scope, placed, zoom, shadows_enabled):
        if self.frame is None:
            from .crowd_instance_frame import CrowdInstanceFrame
            tiles = array("f")
            self.tile_indices = {}

            def register(source, bounds):
                self.tile_indices[id(source)] = len(tiles) // 8
                tiles.extend((source.x/self.width, source.y/self.height,
                              (source.x+source.w)/self.width, (source.y+source.h)/self.height, *bounds))

            for motions in (*self.profiles.values(), *self.shadow_clips.values()):
                for clip in motions.values():
                    for rows in clip["directions"].values():
                        for source, bounds in rows:
                            register(source, bounds)
            for source, bounds in self.shadows.values():
                register(source, bounds)
            register(self.shadow_source, (-1, -.5, 2, 1))
            self.frame = CrowdInstanceFrame(self.pico, tiles)
        shadows, bodies = array("f"), array("f")
        for foot, x, enemy, sprite, playback, _ in placed:
            motion, direction, seconds = playback
            kind = enemy.profile.kind
            scale = sprite.scale * zoom
            clip = self.profiles[kind][motion]
            source, _ = self._pose_tile(clip, direction, seconds)
            bodies.extend((x, foot, scale, self.tile_indices[id(source)]))
            if shadows_enabled and enemy.alive:
                clip = self.shadow_clips.get(kind, {}).get(motion)
                if clip and direction in clip["directions"]:
                    source, _ = self._pose_tile(clip, direction, seconds)
                elif (kind, direction) in self.shadows:
                    source, _ = self.shadows[kind, direction]
                else:
                    source = self.shadow_source
                    scale = max(4, enemy.profile.hit_radius_pixels * .45 * zoom)
                shadows.extend((x, foot, scale, self.tile_indices[id(source)]))
        shadow_count = len(shadows) // 4
        scope.enter_context(self.frame.bindings())
        self.frame.upload_frame(shadows, bodies)
        return shadow_count

    def prepare_compute(self, scope, body_runs, zoom, shadows_enabled, screen_bounds, *, sort_shadows=False):
        frame = self.ensure_compute_frame()
        shadow_count = frame.prepare(body_runs, zoom, shadows_enabled, screen_bounds, sort_shadows=sort_shadows)
        scope.enter_context(frame.bindings())
        return frame, shadow_count

    def ensure_compute_frame(self):
        if self.compute_frame is None:
            from .crowd_compute_frame import CrowdComputeFrame
            self.compute_frame = CrowdComputeFrame(self.pico, self)
        return self.compute_frame

    def active_frame(self):
        frame = self.compute_frame
        if frame is not None and frame.active:
            return frame
        frame = self.frame
        return frame if frame is not None and frame.active else None

    @staticmethod
    def _scaled_rect(x, foot, bounds, scale):
        left, top, width, height = bounds
        return (round(x + left * scale), round(foot + top * scale),
                max(1, round(width * scale)), max(1, round(height * scale)))

    @staticmethod
    def _pose_tile(clip, direction, seconds):
        index = bisect_right(clip["starts"], seconds, lo=1) - 1
        return clip["directions"][direction][index]

    def _pose_rect(self, clip, direction, seconds, x, foot, scale):
        source, bounds = self._pose_tile(clip, direction, seconds)
        return source, self._scaled_rect(x, foot, bounds, scale)

    def _body_rect(self, kind, playback, x, foot, scale):
        motion, direction, seconds = playback
        return self._pose_rect(self.profiles[kind][motion], direction, seconds, x, foot, scale)

    def _shadow_rect(self, kind, direction, x, foot, scale, radius, playback=None):
        if playback is not None:
            motion, _, seconds = playback
            clip = self.shadow_clips.get(kind, {}).get(motion)
            if clip is not None and direction in clip["directions"]:
                return self._pose_rect(clip, direction, seconds, x, foot, scale)
        tile = self.shadows.get((kind, direction))
        if tile is None:
            return self.shadow_source, (round(x - radius), round(foot - radius * .5), round(radius * 2), round(radius))
        source, bounds = tile
        return source, self._scaled_rect(x, foot, bounds, scale)

    def _copy(self, source, bounds):
        p, target = self.pico, self.destination
        target.x, target.y, target.w, target.h = bounds
        if p.SDL_RenderCopy(p.renderer, self.texture, source, target):
            raise RuntimeError("군집 아틀라스 개별 제출 실패")

    def draw(self, kind, playback, x, foot, scale):
        source, bounds = self._body_rect(kind, playback, x, foot, scale)
        if self.active_frame() is not None:
            self.draw_body_range(1)
        else:
            self._copy(source, bounds)
        return bounds[1]

    def draw_body_range(self, count):
        frame = self.active_frame()
        frame.draw(self.texture, frame.body_cursor, count, 255)
        frame.body_cursor += count

    def _draw_quads(self, quads, alpha):
        # 같은 텍스처와 블렌드를 사용한다. 인덱스 순서를 입력과 같게 유지한다.
        p = self.pico
        if self.vertices is None:
            self.vertices = (p.SDL_Vertex * (MAX_QUADS * 4))()
            self.indices = (ct.c_int * (MAX_QUADS * 6))(
                *(base + index for base in range(0, MAX_QUADS * 4, 4) for index in (0, 1, 2, 0, 2, 3)))
        color = bytes((255, 255, 255, alpha))
        pack = QUAD.pack_into
        try:
            for source, (x, y, w, h) in quads:
                if w <= 0 or h <= 0:
                    continue
                left, top, right, bottom = self.tile_uv[id(source)]
                pack(self.vertices, self.quad_count * QUAD.size,
                     x, y, color, left, top, x + w, y, color, right, top,
                     x + w, y + h, color, right, bottom, x, y + h, color, left, bottom)
                self.quad_count += 1
                if self.quad_count == MAX_QUADS:
                    self._submit_quads()
            if self.quad_count:
                self._submit_quads()
        finally:
            self.quad_count = 0

    def _submit_quads(self):
        p, count = self.pico, self.quad_count
        if p.SDL_RenderGeometry(p.renderer, self.texture, self.vertices, count * 4, self.indices, count * 6):
            raise RuntimeError("군집 아틀라스 배치 제출 실패")
        self.quad_count = 0

    def prepare_flash(self):
        """맞은 적의 점멸 패스를 로딩에서 만든다. OpenGL이 아니면 점멸을 생략한다."""
        if self.flash is None and (getattr(self.pico, "fdrive_native_gl", None) is not None
                                   or renderer_name(self.pico) == "opengl"):
            from .silhouette_flash import SilhouetteFlash
            self.flash = SilhouetteFlash(self.pico)

    def draw_flashes(self, placements):
        """placements는 (kind, playback, x, foot, scale, 0~1 세기)다. 본체를 그린 뒤 부른다."""
        self.prepare_flash()
        if self.flash is None:
            return
        quads = []
        for kind, playback, x, foot, scale, level in placements:
            source, bounds = self._body_rect(kind, playback, x, foot, scale)
            quads.append((bounds, self.tile_uv[id(source)], level))
        self.flash.draw(self.texture, quads)

    def draw_bodies(self, placements):
        self._draw_quads((self._body_rect(*row) for row in placements), 255)

    def draw_shadows(self, placements, opacity, *, batched=False):
        if not placements:
            return 0
        quads = (self._shadow_rect(*row) for row in placements)
        alpha = round(max(0, min(1, opacity)) * 255)
        if batched:
            self._draw_quads(quads, alpha)
            return len(placements)
        p = self.pico
        if p.SDL_SetTextureAlphaMod(self.texture, alpha):
            raise RuntimeError("군집 그림자 투명도 설정 실패")
        try:
            for source, bounds in quads:
                self._copy(source, bounds)
        finally:
            if p.SDL_SetTextureAlphaMod(self.texture, 255):
                raise RuntimeError("군집 그림자 투명도 복원 실패")
        return len(placements)

    def close(self):
        if self.flash:
            self.flash.close()
            self.flash = None
        if self.compute_frame:
            self.compute_frame.close()
            self.compute_frame = None
        if self.frame:
            self.frame.close()
            self.frame = None
        if self.texture:
            self.pico.SDL_DestroyTexture(self.texture)
            self.texture = None
        self.vertices = self.indices = None
