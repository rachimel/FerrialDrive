"""훈련장 월드의 데모 기체·훈련 표적·검 잔상 그리기. 필요한 값만 인자로 받는다.

자세 선택·전투 상태 판정은 호출자가 한다. 창·입력·시간 갱신을 소유하지 않는다.
"""

from math import atan2, cos, sin, tau

from ferrial_drive.assets.directional import SCREEN_DIRECTIONS
from ferrial_drive.rendering.motion_vectors import target_phase
from ferrial_drive.ui.components import Rect


def draw_demo_mech(renderer, x, y, zoom, energy_color, facing, *, gun_point=None, sweep_phase=None):
    """에셋 없는 시연용 도형 기체. 총 자세면 총구까지 선을 긋고, 공격 중이면 검선을 휘두른다."""
    r = renderer
    r.rect(Rect(x - 24 * zoom, y - 95 * zoom, 48 * zoom, 62 * zoom), "#83969D")
    r.rect(Rect(x - 12 * zoom, y - 80 * zoom, 24 * zoom, 4 * zoom), energy_color)
    for side in (-1, 1):
        r.rect(Rect(x + (side * 14 - 6) * zoom, y - 34 * zoom, 12 * zoom, 32 * zoom), "#566D76")
    length = max(1e-8, (facing[0] ** 2 + facing[1] ** 2) ** 0.5)
    dx, dy = facing[0] / length, facing[1] / length
    if gun_point is not None:
        r.line(x + dx * 18 * zoom, y + (-48 + dy * 18) * zoom, *gun_point, "#E4E9EC")
        return
    if sweep_phase is not None:
        angle = atan2(dy, dx) - tau / 4 + sweep_phase * tau * 0.6
        dx, dy = cos(angle), sin(angle)
    r.line(x + 27 * zoom, y - 48 * zoom, x + (27 + dx * 75) * zoom, y + (-48 + dy * 40) * zoom, "#80D6F0")


def draw_training_targets(renderer, camera, targets, *, flash, hits, defeated):
    """살아 있는 훈련 표적의 원·십자·명중 수를 그린다. 점멸 중이면 흰색이다."""
    zoom = camera.zoom
    for target in targets:
        if defeated(target.target_id):
            continue
        tx, ty = camera.world_to_screen((target.center.x, target.center.y))
        color = "#FFFFFF" if flash.get(target.target_id, 0) > 0 else "#D6AD76"
        renderer.circle(tx, ty, target.radius_pixels * zoom, color, 0.8)
        renderer.line(tx - 7 * zoom, ty, tx + 7 * zoom, ty, color, 0.8)
        renderer.line(tx, ty - 7 * zoom, tx, ty + 7 * zoom, color, 0.8)
        renderer.text(f"{target.target_id} · {hits[target.target_id]}", tx, ty - (target.radius_pixels + 16) * zoom,
                      "small", color, align="center")


def paint_sword_echoes(mesh, sword_effects, clips, easing, camera, projection, scale, color, *, back, groups):
    """검 공격 잔상을 남은 불투명도로 그린다. 잔상 자세 캐시는 메시가 소유한다."""
    mesh.prune_echo_cache(sword_effects.echoes)
    for echo in sword_effects.echoes:
        remaining = sword_effects.opacity(echo)
        opacity = echo.opacity * remaining ** 1.1
        if opacity <= 0:
            continue
        name, direction = echo.clip_name.split("/")
        duration = clips[echo.clip_name].duration_ms / 1000
        seconds = duration * target_phase(min(1, echo.elapsed_seconds / duration), easing=easing)
        if echo.pose_clip_name:
            pair = echo.pose_clip_name.rsplit("/", 1)[1]
            angles = int(pair[1]) * 45, int(pair[3]) * 45
        else:
            yaw = SCREEN_DIRECTIONS.index(direction) * 45
            angles = yaw, yaw
        x, y = camera.world_to_screen(projection.project(echo.position_m))
        mesh.paint_cached_echo(echo, name, seconds, angles, x, y, scale, back=back, group_visibility=groups,
                               energy_color=color, opacity=opacity, tint=echo.tint, tint_mix=echo.tint_mix,
                               brightness=.16 + .84 * remaining)
