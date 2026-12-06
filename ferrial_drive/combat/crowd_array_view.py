"""군집 적을 Python 행으로 만들지 않고 교전 렌더에 넘기는 경로.

군집 backend가 arrays일 때 사용한다. 기본값이며 rendering/crowd_backend.py가 정한다.
개별 렌더 적은 기존 행 형식을 유지하고,
연속 군집은 CrowdSegment 행 하나로 대신해 기존 계층·가림 순서를 따른다.
"""

import numpy as np

from .camera import LookAheadCamera
from .crowd_layout import CrowdLayout
from .crowd_playback import CrowdPlaybackTable
from .enemy_encounter import ENEMY_KINDS
from .enemy_storage import PHASES, EnemyView
from .training_ground import GroundProjection


ACTIVE_PHASE = PHASES.index("active")


class CrowdSegment:
    """같은 종류 층에서 개별 렌더 없이 이어지는 군집 본체 구간."""

    __slots__ = ("profile", "count", "motions", "active")

    def __init__(self, profile, count, motions, active):
        self.profile, self.count = profile, count
        self.motions, self.active = motions, active


class CrowdSelection:
    """한 프레임의 그리기 순서 배열. individual의 순서는 positions와 같다."""

    def __init__(self, **values):
        self.__dict__.update(values)

    def __len__(self):
        return len(self.rows)


class CrowdArrayPath:
    def __init__(self):
        self.key = self.layout = None

    @staticmethod
    def supports(view, encounter):
        return (not view.show_enemy_labels and not view.deferred_enemy_enabled
                and len(encounter.enemies) >= 64
                and type(view.camera) is LookAheadCamera and type(view.projection) is GroundProjection)

    def _tables(self, view, storage, frame):
        mesh = (view.humanoid_mesh is not None, getattr(view, "small_mesh", None) is not None)
        key = (storage, storage.revision, EnemyView.profile_version, frame, mesh,
               tuple(view.sprites.items()))
        if self.key is not None and self._same_key(key):
            return
        entries, index = [], {}
        slots = np.full(len(storage.views), -1, np.int32)
        layers = np.empty(len(storage.views), np.int32)
        for row, enemy in enumerate(storage.views):
            profile = enemy.profile
            layers[row] = ENEMY_KINDS.index(profile.kind)
            if (profile.kind == "humanoid" and mesh[0]) or (profile.kind == "small" and mesh[1]):
                continue
            sprite = view.sprites.get(profile.kind)
            if sprite is None:
                continue
            slot = index.get(id(profile))
            if slot is None:
                slot = index[id(profile)] = len(entries)
                entries.append((sprite, profile))
            slots[row] = slot
        table = CrowdPlaybackTable(entries)
        self.layout = CrowdLayout(table, entries, frame.body_streams)
        self.row_of = {id(enemy): row for row, enemy in enumerate(storage.views)}
        self.slots, self.layers, self.key = slots, layers, key

    def _same_key(self, key):
        old = self.key
        # 저장소·프레임·스프라이트는 값 비교 대신 객체 동일성을 확인한다.
        return (old[0] is key[0] and old[1:3] == key[1:3] and old[3] is key[3] and old[4] == key[4]
                and len(old[5]) == len(key[5])
                and all(a[0] == b[0] and a[1] is b[1] for a, b in zip(old[5], key[5])))

    def select(self, view, encounter, frame, window_size, margin, player_position_m, locked_id,
               shared_distance_m, use_shared_frame, humanoid_marker, crowd_marker, *, small_marker=None):
        storage = encounter.enemies.storage
        self._tables(view, storage, frame)
        layout = self.layout
        width, height = window_size
        candidate_margin = margin + 1
        left, top = view.projection.unproject(
            view.camera.screen_to_world((-candidate_margin - 1, -candidate_margin - 1)))
        right, bottom = view.projection.unproject(view.camera.screen_to_world(
            (width + candidate_margin + 1, height + candidate_margin + 1)))
        batch = encounter.movement_batch
        rows = batch.visible_rows(storage, left, top, right, bottom)
        xs, foots = batch.project_arrays(storage, rows, view.projection, view.camera)
        slots, layers = self.slots[rows], self.layers[rows]
        eligible = slots >= 0
        motions = np.zeros(len(rows), np.int8)
        directions = np.zeros(len(rows), np.int8)
        seconds = np.zeros(len(rows))
        motions[eligible], directions[eligible], seconds[eligible] = layout.table.compute(
            storage, rows[eligible], slots[eligible])
        locked = encounter.enemies.get(locked_id) if locked_id is not None else None
        locked_row = self.row_of.get(id(locked), -1)
        order, crowd = layout.select(storage.records, rows, slots, layers, xs, foots, motions, directions,
            window_size, candidate_margin=candidate_margin, margin=margin, player_position_m=player_position_m,
            shared_distance_m=shared_distance_m, locked_row=locked_row)
        selection = CrowdSelection(storage=storage, bodies=batch.bodies(storage), rows=rows[order],
            slots=slots[order], layers=layers[order], xs=xs[order], foots=foots[order], motions=motions[order],
            directions=directions[order], seconds=seconds[order], flags=crowd,
            crowd_marker=crowd_marker)
        positions = np.flatnonzero(crowd == 0)
        selection.positions = positions
        selection.individual = []
        humanoid_rows = []
        for position in positions.tolist():
            row = int(selection.rows[position])
            enemy = storage.views[row]
            kind = enemy.profile.kind
            foot, x = selection.foots[position].item(), selection.xs[position].item()
            if kind == "humanoid" and view.humanoid_mesh is not None:
                selection.individual.append((foot, x, enemy, None, None, humanoid_marker))
                humanoid_rows.append((row, enemy))
                continue
            if kind == "small" and small_marker is not None and getattr(view, "small_mesh", None) is not None:
                selection.individual.append((foot, x, enemy, None, None, small_marker))
                continue
            sprite = view.sprites.get(kind)
            playback = self._playback(selection, position) if sprite is not None else None
            shared = bool(sprite and sprite.part_counts
                          and use_shared_frame(enemy, player_position_m, locked_id, shared_distance_m))
            selection.individual.append((foot, x, enemy, sprite, playback, shared))
        # 메시 자세 준비는 기존처럼 저장소 순서로 요청한다.
        selection.humanoids = [enemy for _, enemy in sorted(humanoid_rows, key=lambda pair: pair[0])]
        return selection

    def _playback(self, selection, position):
        one = slice(position, position + 1)
        return self.layout.table.decode(selection.motions[one], selection.directions[one],
                                        selection.seconds[one])[0]

    def submit(self, selection, individual, atlas, frame, scope, zoom, shadows_enabled, bounds):
        """대체 선택이 끝난 개별 행을 반영해 제출하고, 그리기용 행 목록을 반환한다."""
        flags = selection.flags.copy()
        kept = {}
        for position, row in zip(selection.positions.tolist(), individual):
            if row[-1] == selection.crowd_marker:
                flags[position] = 1
            else:
                kept[position] = row
        shadow_count = 0
        submitted = None
        if flags.any():
            shadow_count = frame.submit_arrays(self.layout, selection, flags, zoom, shadows_enabled, bounds,
                                               sort_shadows=True)
            scope.enter_context(frame.bindings())
            submitted = frame
        return submitted, shadow_count, self._rows(selection, flags, kept)

    def _rows(self, selection, flags, kept):
        count = len(flags)
        if not count:
            return []
        layers = selection.layers
        # 군집 여부나 종류 층이 바뀌는 곳에서 구간을 끊는다.
        breaks = np.flatnonzero((flags[1:] != flags[:-1]) | (layers[1:] != layers[:-1])) + 1
        edges = [0, *breaks.tolist(), count]
        phases = selection.bodies["phase"][selection.rows]
        alive = ((selection.bodies["health"][selection.rows] > 0)
                 | selection.bodies["defeat_deferred"][selection.rows].astype(bool))
        attacking = flags.astype(bool) & alive & (phases == ACTIVE_PHASE)
        names = self.layout.table.motion_names
        result = []
        for start, end in zip(edges, edges[1:]):
            if not flags[start]:
                result.extend(kept[position] for position in range(start, end))
                continue
            profile = self.layout.profiles[selection.slots[start]]
            totals = np.bincount(selection.motions[start:end], minlength=len(names))
            motions = {f"{profile.kind}/{names[code]}": int(totals[code]) for code in np.flatnonzero(totals)}
            active = []
            for position in (np.flatnonzero(attacking[start:end]) + start).tolist():
                enemy = selection.storage.views[int(selection.rows[position])]
                active.append((selection.foots[position].item(), selection.xs[position].item(), enemy,
                               self.layout.sprites[selection.slots[position]],
                               self._playback(selection, position), selection.crowd_marker))
            segment = CrowdSegment(profile, end - start, motions, active)
            result.append((selection.foots[start].item(), selection.xs[start].item(), segment, None, None,
                           selection.crowd_marker))
        return result
