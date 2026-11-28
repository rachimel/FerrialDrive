"""톤파 타격의 화면 부채꼴·명중 대상과 리본 손 궤적을 계산한다.

규칙 상태는 TonfaCombo가 갖는다. 이 모듈은 효과를 직접 그리거나 피해를 적용하지 않는다.
"""

from dataclasses import dataclass
from math import cos, sin

from ferrial_drive.combat.alternate_loadout import step_progress
from ferrial_drive.combat.geometry import Vec2


@dataclass(frozen=True)
class TonfaStrikeResult:
    center: Vec2
    edge: tuple
    hit_target_ids: tuple
    followup: object = None


def resolve_tonfa_strikes(tonfa, strikes, player_position_m, targets, project):
    """타격마다 화면 부채꼴과 명중 표적을 입력 순서대로 돌려준다. 샷건 손 타격은 후속 사격으로 넘긴다."""
    results = []
    for strike in strikes:
        origin = strike.origin_m or Vec2(*player_position_m)
        center = Vec2(*project((origin.x, origin.y)))
        edge = tuple(Vec2(*project((point.x, point.y))) for point in tonfa.sector_edge(origin, strike.direction))
        hits = tuple(target.target_id for target in targets
                     if target.position_m is not None
                     and tonfa.touches(origin, strike.direction, Vec2(*target.position_m)))
        results.append(TonfaStrikeResult(center, edge, hits, strike if strike.shotgun_hand else None))
    return results


def tonfa_hand_path(tonfa, center, scale, facing, tracks):
    """리본 위상 0~1에서 공격 손의 화면 위치를 돌려주는 함수를 만든다. 추적 데이터가 없으면 기본 호를 쓴다."""
    sign = -1 if tonfa.attack_hand == "l" else 1
    side = Vec2(-facing.y, facing.x) * sign
    clip = f"tonfa_fist_{tonfa.attack_hand}/{tonfa.combo.direction}"

    def hand_at(phase):
        if tracks and clip in tracks.tracks:
            duration = tracks.tracks[clip][-1][0]
            return center + tracks.sample(clip, duration * phase) * scale * 2
        angle = (1 - step_progress((phase - .16) / .44) * 2) * 1.1
        return center + (Vec2(0, -110) + (facing * cos(angle) + side * sin(angle)) * 70) * scale

    return hand_at
