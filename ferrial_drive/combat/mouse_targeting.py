"""첫 후보는 즉시 획득하고 다른 표적으로 교체할 때만 대기한다."""

from math import hypot, isfinite


class MouseAutoTargeting:
    def __init__(self, switch_margin_seconds=1):
        if not isfinite(switch_margin_seconds) or switch_margin_seconds < 0:
            raise ValueError("표적 교체 대기는 0 이상 유한 초 값이어야 한다.")
        self.switch_margin_seconds = switch_margin_seconds
        self.reset()

    def reset(self, selected_id=None):
        self.selected_id, self.pending_id = selected_id, None
        self.pending_seconds = 0

    def update(self, candidates, mouse_world, delta_seconds, *, acquisition_ids, preferred_id=None,
               switch_delay_seconds=None):
        return self.update_positions(((candidate.target_id, candidate.position) for candidate in candidates),
                                     mouse_world, delta_seconds, acquisition_ids=acquisition_ids,
                                     preferred_id=preferred_id, switch_delay_seconds=switch_delay_seconds)

    def update_positions(self, candidates, mouse_world, delta_seconds, *, acquisition_ids, preferred_id=None,
                         switch_delay_seconds=None):
        """활성 후보 중 화면 획득이 가능하거나 이미 추적 중인 표적을 평가한다."""
        delay = self._switch_delay(mouse_world, delta_seconds, switch_delay_seconds)
        nearest, ids = None, set()
        preferred_valid = False
        current_valid = False
        for target_id, position in candidates:
            if not target_id or len(position) != 2 or not isfinite(position[0]) or not isfinite(position[1]):
                raise ValueError("표적은 고유 ID와 유한한 2차원 위치가 필요하다.")
            if target_id in ids:
                raise ValueError("표적 ID는 중복될 수 없다.")
            ids.add(target_id)
            retained = target_id == self.selected_id
            current_valid = current_valid or retained
            if retained or target_id in acquisition_ids:
                distance = hypot(position[0] - mouse_world[0], position[1] - mouse_world[1])
                if nearest is None or (distance, target_id) < nearest:
                    nearest = distance, target_id
                preferred_valid |= target_id == preferred_id
        best = preferred_id if preferred_valid else nearest[1] if nearest is not None else None
        return self._select(best, current_valid, delta_seconds, delay)

    def update_visible(self, position_of, visible, retained, mouse_world, delta_seconds, preferred, switch_delay_seconds,
                       nearest_of=None):
        """HUD가 같은 갱신에서 활성·시야 판정을 끝낸 고유 ID만 받는다.

        position_of(id)는 표적의 (x, y)를 준다.
        nearest_of(ids, x, y)는 (거리, ID)가 가장 작은 값을 주는 배열 계산이다. 없으면 순회한다.
        """
        delay = self._switch_delay(mouse_world, delta_seconds, switch_delay_seconds)
        selected = self.selected_id
        if preferred is not None and (preferred in visible or (retained and preferred == selected)):
            return self._select(preferred, retained, delta_seconds, delay)
        mx, my = mouse_world
        nearest = None
        if retained:
            x, y = position_of(selected)
            nearest = hypot(x - mx, y - my), selected
        if nearest_of is not None:
            candidate = nearest_of(visible, mx, my)
            if candidate is not None and (nearest is None or candidate < nearest):
                nearest = candidate
        else:
            for key in visible:
                x, y = position_of(key)
                candidate = hypot(x - mx, y - my), key
                if nearest is None or candidate < nearest:
                    nearest = candidate
        return self._select(nearest[1] if nearest else None, retained, delta_seconds, delay)

    def _switch_delay(self, mouse_world, delta_seconds, switch_delay_seconds):
        if (not isfinite(delta_seconds) or delta_seconds < 0
                or not all(map(isfinite, mouse_world))):
            raise ValueError("커서 좌표와 갱신 시간은 유한해야 한다.")
        delay = self.switch_margin_seconds if switch_delay_seconds is None else switch_delay_seconds
        if not isfinite(delay) or delay < 0:
            raise ValueError("표적 교체 대기는 0 이상 유한 초 값이어야 한다.")
        return delay

    def _select(self, best, current_valid, delta_seconds, delay):
        if not current_valid:
            self.selected_id = None
        if self.selected_id is None and best is not None:
            self.reset(best)
            return self.selected_id
        if best is None or best == self.selected_id:
            self.pending_id, self.pending_seconds = None, 0
        elif best != self.pending_id:
            self.pending_id, self.pending_seconds = best, 0
        else:
            self.pending_seconds += delta_seconds
        if best is not None and best != self.selected_id and self.pending_seconds + 1e-9 >= delay:
            self.selected_id = best
            self.pending_id, self.pending_seconds = None, 0
        return self.selected_id
