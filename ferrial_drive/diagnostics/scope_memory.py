"""선택한 호출 경로의 프로세스 메모리 변화를 프레임 단위로 집계한다."""

from collections import Counter
from contextlib import contextmanager
from time import perf_counter_ns

from .texture_metrics import process_memory


MEMORY_SCOPES = {
    "update.enemies.advance", "update.targets", "update.hud", "update.hud.world_view",
    "update.hud.damage_numbers", "update.hud.particles", "update.audio", "update.ultimate_hits",
    "world.total", "world.enemies.draw_total", "world.ground_effects", "hud.total",
    "world.enemies.prepare_frame", "atlas.stream.ready_uploads", "world.crowd_atlas.shadows",
    "world.enemies.draw_near_shadows", "world.enemies.prepare_bodies", "world.enemies.sheet_reserve",
    "world.enemies.sheet_targets", "world.sheet_upscale", "world.enemies.paint_groups",
    "world.enemies.draw_bodies",
}
OUTSIDE = "선택 경로 밖"


class ScopeMemory:
    def __init__(self, read=process_memory):
        self.read = read
        self.active = False
        self.totals = {}
        self.valid_frames = 0
        self.missing_frames = 0
        self.read_ns = 0  # 카운터 조회에 쓴 누적 시간. 래퍼와 집계 비용은 포함하지 않는다.

    def _sample(self):
        started = perf_counter_ns()
        try:
            return self.read()
        finally:
            self.read_ns += perf_counter_ns() - started

    def begin(self, owner=OUTSIDE):
        self.previous = self._sample()
        self.valid = self.previous["available"]
        self.current = {}
        self.owner = owner
        self.active = True

    def boundary(self):
        sample = self._sample()
        self.valid &= sample["available"]
        if self.valid and self.owner is not None:
            counts = self.current.setdefault(self.owner, Counter())
            for key in ("working_set_bytes", "private_bytes"):
                counts[key] += sample[key] - self.previous[key]
        self.previous = sample

    def switch(self, owner):
        self.boundary()
        self.owner = owner

    @contextmanager
    def scope(self, path):
        self.boundary()
        parent = self.owner
        self.owner = " / ".join(path)
        self.current.setdefault(self.owner, Counter())["calls"] += 1
        try:
            yield
        finally:
            self.boundary()
            self.owner = parent

    def finish(self, row, field="memory_paths"):
        self.boundary()
        self.active = False
        if not self.valid:
            self.missing_frames += 1
            return
        self.valid_frames += 1
        row[field] = self.current
        for path, delta in self.current.items():
            total = self.totals.setdefault(path, Counter())
            total.update(delta)
            for key in ("working_set_bytes", "private_bytes"):
                if delta[key] > 0:
                    total[key + "_growth_frames"] += 1
                    total[key + "_growth"] += delta[key]
                    if delta[key] > total[key + "_max_growth"]:
                        total[key + "_max_growth"] = delta[key]
                        total[key + "_max_frame"] = row["frame"]

    def report(self):
        return {"valid_frames": self.valid_frames, "missing_frames": self.missing_frames,
                "paths": self.totals}
