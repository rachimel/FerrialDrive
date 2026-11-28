"""재생 자세 배열에서 군집 선별·정렬과 GPU 입력 패킹을 C++로 수행한다.

규칙의 기준은 EncounterView._draw와 CrowdComputeFrame.prepare다. 계층 렌더·Compute 경로만 지원한다.
아직 교전 렌더에는 연결하지 않았다.
"""

from array import array

import numpy as np

from ferrial_drive.assets.directional import SCREEN_DIRECTIONS
from .crowd_playback import STRIDE
from .enemy_encounter import ENEMY_KINDS
from .enemy_storage import EnemyRecord


SELECT_OFFSETS = array("q", (EnemyRecord.x.offset, EnemyRecord.y.offset, EnemyRecord.phase.offset))


class CrowdLayout:
    """CrowdPlaybackTable의 종류·동작 번호에 아틀라스 스트림을 맞춘다."""

    def __init__(self, table, entries, body_streams):
        self.table, self.module = table, table.module
        self.sprites = [sprite for sprite, _ in entries]
        self.profiles = [profile for _, profile in entries]
        self.motion_count = len(table.motion_names)
        self.streams = np.zeros((len(entries), self.motion_count, len(SCREEN_DIRECTIONS), 4), np.int32)
        for slot, (sprite, profile) in enumerate(entries):
            if not sprite.part_counts:
                continue
            for motion, name in enumerate(table.motion_names):
                for direction, facing in enumerate(SCREEN_DIRECTIONS):
                    stream = body_streams.get((profile.kind, name, facing))
                    if stream is not None:
                        self.streams[slot, motion, direction] = stream
        self.layers = np.array([ENEMY_KINDS.index(profile.kind) for profile in self.profiles], np.int32)

    def select(self, records, rows, slots, layers, xs, foots, motions, directions, window_size, *,
               candidate_margin, margin, player_position_m, shared_distance_m, locked_row):
        """그릴 순서의 입력 번호와 군집 여부를 반환한다. slots의 -1은 군집이 될 수 없는 적이다."""
        order = np.empty(len(rows), np.int32)
        crowd = np.empty(len(rows), np.uint8)
        shared = shared_distance_m is not None and player_position_m is not None
        px, py = player_position_m if shared else (0, 0)
        count = self.module.select(
            records, STRIDE, SELECT_OFFSETS, rows, slots, layers, xs, foots, motions, directions,
            self.streams, self.motion_count, window_size[0], window_size[1], candidate_margin, margin,
            shared, px, py, shared_distance_m if shared else 0, locked_row, order, crowd)
        return order[:count], crowd[:count]

    def pack_submit(self, batch, records, rows, slots, layers, xs, foots, motions, directions, seconds, crowd,
                    zoom, shadows_enabled, sort_shadows, functions=None, config=None, bounds=None):
        """모든 배열은 그릴 순서다. functions가 없으면 GL을 호출하지 않는다."""
        scales = array("d", (sprite.scale * zoom for sprite in self.sprites))
        radii = array("d", (max(4, profile.hit_radius_pixels * .45 * zoom) for profile in self.profiles))
        return self.module.pack_submit(
            batch, records, STRIDE, EnemyRecord.health.offset, EnemyRecord.defeat_deferred.offset,
            rows, slots, layers, xs, foots, motions, directions, seconds, crowd,
            self.streams, self.motion_count, scales, radii, shadows_enabled, sort_shadows,
            functions, config, bounds)
