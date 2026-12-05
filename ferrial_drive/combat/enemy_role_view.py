"""적 역할 규칙의 임시 바닥 표시: 가디언 막·버퍼 강화 범위 링과 역할·효과 표식.

새 적 모델이 들어오기 전 역할 AI를 확인하는 독립 테스트용이다. 교전 화면(EncounterView)이
role_overlay를 가질 때만 부르며, 표현 값은 이 모듈에 모아 둔다.
"""

from math import cos, sin, tau


GUARDIAN_COLOR = "#E6E9F2"
BUFFER_COLOR = "#FF4A36"
RANGED_COLOR = "#F2C14E"
RING_SEGMENTS = 48
RING_OPACITY = .6
# 적 발밑 표식의 월드 반경(m).
MARK_RADIUS_M = 2.2
MARK_SEGMENTS = 16


class EnemyRoleOverlay:
    def __init__(self, *, show_marks=True):
        self.show_marks = show_marks

    def draw(self, view, encounter):
        roles = encounter.roles
        if roles is None:
            return
        settings = roles.settings
        for _, center in roles.guardians:
            self._ring(view, center, settings.guardian.radius_m, GUARDIAN_COLOR, RING_OPACITY)
        for _, center in roles.buffers:
            self._ring(view, center, settings.buffer.radius_m, BUFFER_COLOR, RING_OPACITY)
        if not self.show_marks:
            return
        for enemy in encounter.enemies.values():
            if not enemy.alive:
                continue
            role = enemy.profile.role
            position = enemy.position_m.x, enemy.position_m.y
            if role == "ranged":
                self._ring(view, position, MARK_RADIUS_M, RANGED_COLOR, .9, MARK_SEGMENTS)
            elif role == "guardian":
                self._ring(view, position, MARK_RADIUS_M, GUARDIAN_COLOR, 1, MARK_SEGMENTS)
            elif role == "buffer":
                self._ring(view, position, MARK_RADIUS_M, BUFFER_COLOR, 1, MARK_SEGMENTS)
            # 효과를 받는 아군: 막은 바깥 흰 점선 고리, 강화는 안쪽 붉은 고리.
            if enemy.enemy_id in roles.shielded_ids and role != "guardian":
                self._ring(view, position, MARK_RADIUS_M * 1.35, GUARDIAN_COLOR, .7, MARK_SEGMENTS, dashed=True)
            if enemy.enemy_id in roles.boosted_ids:
                self._ring(view, position, MARK_RADIUS_M * .7, BUFFER_COLOR, .85, MARK_SEGMENTS)

    @staticmethod
    def _ring(view, center, radius_m, color, opacity, segments=RING_SEGMENTS, dashed=False):
        r = view.primitives
        cx, cy = center
        points = []
        for index in range(segments + 1):
            angle = tau * index / segments
            x, y = view.projection.project((cx + cos(angle) * radius_m, cy + sin(angle) * radius_m))
            points.append(view.camera.world_to_screen((x, y)))
        for index, (first, second) in enumerate(zip(points, points[1:])):
            if dashed and index % 2:
                continue
            r.line(*first, *second, color, opacity)
