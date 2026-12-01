"""적 레코드 배열에서 재생 자세를 C++로 한꺼번에 계산한다.

규칙의 기준은 EnemySprite.playback이다. 그 규칙이나 EnemyRecord를 바꾸면
automate/render_batch/crowd_playback.cpp와 대조 검사를 함께 갱신한다.
아직 교전 렌더에는 연결하지 않았다.
"""

from array import array

import numpy as np

from ferrial_drive.assets.directional import SCREEN_DIRECTIONS
from ferrial_drive.rendering.native_crowd_batch import load_module
from .attack_telegraph import phase_duration_seconds
from .enemy_storage import ATTACK_KINDS, EnemyRecord


# crowd_playback.cpp의 Offset 순서와 같다.
RECORD_FIELDS = ("fx", "fy", "health", "defeat_deferred", "death_remaining", "phase", "break_duration",
                 "remaining", "push_remaining", "push_duration", "walk_x", "walk_y", "walk", "attack_kind")
OFFSETS = array("q", (getattr(EnemyRecord, name).offset for name in RECORD_FIELDS))
STRIDE = len(bytes(EnemyRecord()))


class CrowdPlaybackTable:
    """종류 번호별 재생 수치와 동작 이름. 스프라이트나 프로필이 바뀌면 다시 만든다."""

    def __init__(self, entries):
        self.motion_names = []
        values = array("d")
        for sprite, profile in entries:
            values.extend(self._row(sprite, profile))
        self.params = values
        self.module = load_module()

    def _motion(self, name):
        if name not in self.motion_names:
            self.motion_names.append(name)
        return self.motion_names.index(name)

    def _row(self, sprite, profile):
        break_motion = sprite.break_action_motion or sprite.break_motion
        move_cycle = sprite._move_cycle if sprite._move_cycle is not None else sprite.duration("move")
        death_cycle = sprite._death_cycle if sprite._death_cycle is not None else sprite.death_seconds
        row = [sprite.stride_m, move_cycle, death_cycle, sprite.duration(break_motion), sprite.duration("hit"),
               profile.windup_seconds, profile.active_seconds, profile.recovery_seconds,
               self._motion(sprite.break_motion), self._motion(break_motion),
               self._motion("hit"), self._motion("move")]
        for kind in ATTACK_KINDS:
            span = sprite._attack_spans.get(kind, sprite._attack_spans.get(None))
            if span is None:
                spec = sprite.attack_motions.get(kind)
                span = (sprite._build_attack_spans(spec["motion"], spec["attack_frames"]) if spec else
                        sprite._build_attack_spans("attack", sprite.attack_frames))
            motion, ranges = span
            row.append(self._motion(motion))
            row.extend(value for pair in ranges for value in pair)
        row.extend((phase_duration_seconds(profile, "windup", "melee"), getattr(profile, "cue_lead_seconds", 0),
                    getattr(profile, "strike_seconds", 0), getattr(profile, "windup_hold_fraction", 0)))
        return row

    def compute(self, storage, rows, row_slots):
        """rows는 저장소 행, row_slots는 같은 순서의 종류 번호다. 동작·방향 번호와 초를 반환한다."""
        rows = np.ascontiguousarray(rows, np.int64)
        row_slots = np.ascontiguousarray(row_slots, np.int32)
        motions = np.empty(len(rows), np.int8)
        directions = np.empty(len(rows), np.int8)
        seconds = np.empty(len(rows))
        self.module.playback(storage.records, STRIDE, OFFSETS, rows, row_slots, self.params,
                             motions, directions, seconds)
        return motions, directions, seconds

    def decode(self, motions, directions, seconds):
        """대조 검사용 Python 튜플. 렌더 경로에서는 만들지 않는다."""
        return [(self.motion_names[m], SCREEN_DIRECTIONS[d], s)
                for m, d, s in zip(motions.tolist(), directions.tolist(), seconds.tolist())]
