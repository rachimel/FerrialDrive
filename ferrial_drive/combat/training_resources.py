"""훈련장 설정을 읽어 전투 표현 자원을 만든다.

각 함수는 필요한 설정·경로·렌더러를 인자로 받아 객체만 돌려준다. 앱 상태에 직접 쓰지 않으며
연결 순서는 호출자가 정한다. 창·실행 루프를 열지 않는다.
"""

import json

from ferrial_drive.animation import PLAYER_MOTION_FPS
from ferrial_drive.assets.sprites import SpriteClip, SpriteFrame
from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.sword_effects import BladeTrajectory, SwordEffects, SwordTarget

DIRECTIONS = ("s", "sw", "w", "nw", "n", "ne", "e", "se")


def missile_effects(renderer, swap_settings, relative_path):
    from ferrial_drive.rendering.pico_missile_effects import PicoMissileEffects

    paths = {}
    for kind in ("smoke", "dust", "fire"):
        value = swap_settings.get(f"missile_{kind}_texture")
        paths[kind] = relative_path(value) if value else None
    return PicoMissileEffects(renderer, paths)


def demo_clips(weapons, weapons_enabled):
    """실제 에셋 없이 시연할 이동·공격 클립을 같은 이름 규약으로 만든다."""
    frames = tuple(SpriteFrame((0, 0, 1, 1), (0, 0)) for _ in range(8))
    clips = {f"{state}_loop/{direction}": SpriteClip(PLAYER_MOTION_FPS, frames)
             for state in ("idle", "dash", "boost") for direction in DIRECTIONS}
    attack_clips = {f"combo_{index:02}/{direction}": SpriteClip(PLAYER_MOTION_FPS, frames[:count])
                    for index, count in enumerate((6, 6, 6, 8), 1) for direction in DIRECTIONS}
    if weapons_enabled:
        for motion, count in weapons["motion_frames"].items():
            for direction in DIRECTIONS:
                clips[f"{motion}/{direction}"] = SpriteClip(PLAYER_MOTION_FPS, tuple(frames[0] for _ in range(count)))
    return clips, attack_clips


def ground_effects(pico, settings, mesh_data, relative_path):
    """직접 OpenGL과 설정이 있을 때만 지면 입자와 렌더러를 만든다."""
    from ferrial_drive.rendering.canvas import renderer_name

    if renderer_name(pico) != "opengl" or not settings or not settings.get("enabled", True):
        return None, None
    from ferrial_drive.combat.ground_effects import GroundEffects
    from ferrial_drive.rendering.pico_ground_effects import PicoGroundEffects

    effects = GroundEffects(mesh_data.path("ground.json"),
        appearance=settings["appearance"], capacity=settings.get("capacity", 128),
        emission_seconds=settings.get("emission_seconds", 0.04), near_front_pixels=settings["near_emitter_front_pixels"])
    return effects, PicoGroundEffects(pico, relative_path(settings["atlas"]))


def sword_effects(settings, *, demo, mesh_data, relative_path, style, projection, easing, renderer, timings,
                  progress):
    """검 궤적·효과·Trail 렌더러와 훈련 표적을 만든다. 설정이 꺼져 있으면 None을 돌려준다."""
    if not settings or not settings.get("enabled", True):
        return None, None, []
    from ferrial_drive.rendering.pico_sword_effects import PicoSwordEffects

    source = relative_path(settings["demo_trajectory"]) if demo else mesh_data.path("blade.json")
    effects = SwordEffects(BladeTrajectory.load(source), settings, scale=style["sprite_scale"],
        project=projection.project, easing=easing,
        y_pixels_per_meter=projection.pixels_per_meter * projection.y_scale,
        hitbox_type=settings.get("hitbox_type", "capsule"))
    flow_field = "demo_flow_texture_directory" if demo else "flow_texture_directory"
    flow_directory = relative_path(settings[flow_field]) if flow_field in settings else None
    trail = PicoSwordEffects(renderer, trail_backend=settings.get("trail_renderer", "compute"),
                             flow_directory=flow_directory, generate_missing_flow=demo)
    progress(0.90, "Trail 준비")
    with timings.scope("loading.sword_trail.prepare"):
        trail.prepare(settings)
    targets = [SwordTarget(row["id"],
        Vec2(*projection.project(row["position_m"])) + Vec2(0, -row["height_pixels"]),
        row["radius_pixels"], row.get("material", "generic"), tuple(row["position_m"]))
        for row in settings.get("targets", [])]
    return effects, trail, targets


def movement_audio(audio, *, demo, relative_path, volume, phase_windows, easing):
    """효과음 믹서와 이동·공격 신호 연결을 만든다."""
    from ferrial_drive.audio.effects import SoundEffects
    from ferrial_drive.combat.movement_audio import MovementSoundCues

    bank = relative_path(audio["bank"])
    player = SoundEffects(bank, relative_path(audio["demo_directory" if demo else "directory"]),
        volume=volume, channels=audio.get("channels", 24),
        user_bank=relative_path(audio["user_bank"]) if audio.get("user_bank") else None,
        warn_missing_files=not demo,
        event_gains=audio.get("event_gains"), sample_gains=audio.get("sample_gains"),
        tail_mix_budgets=audio.get("tail_mix_budgets"))
    cues = MovementSoundCues(player, phase_windows, easing=easing,
                             motion=json.loads(bank.read_text(encoding="utf-8"))["motion"])
    return player, cues
