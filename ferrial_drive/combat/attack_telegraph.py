"""근접 공격 예고의 준비 시간과 자세 진행. 시간은 초이며 창을 소유하지 않는다.

신호 시각이 0보다 큰 적의 근접 준비는 당기기 → 자세 정지 → 타격 직전 전진으로 재생한다.
automate/render_batch/crowd_playback.cpp가 같은 곡선을 사용한다.
"""


def phase_duration_seconds(profile, phase, attack_kind):
    """공격 단계의 길이. 근접 준비만 별도 값을 쓸 수 있다."""
    if phase == "windup" and attack_kind == "melee":
        return getattr(profile, "melee_windup_seconds", 0) or profile.windup_seconds
    return getattr(profile, f"{phase}_seconds")


def windup_progress(profile, attack_kind, remaining_seconds):
    """준비 동작의 재생 진행률(0~1)."""
    duration = phase_duration_seconds(profile, "windup", attack_kind)
    cue = getattr(profile, "cue_lead_seconds", 0)
    if attack_kind != "melee" or cue <= 0:
        return 1 - remaining_seconds / duration
    hold = profile.windup_hold_fraction
    if remaining_seconds > cue:
        return hold * (duration - remaining_seconds) / (duration - cue)
    strike = profile.strike_seconds
    if remaining_seconds > strike:
        return hold
    return hold + (1 - hold) * (1 - remaining_seconds / strike)


def cue_glint(profile, remaining_seconds, burst_seconds):
    """신호 섬광의 (폭발 세기, 밝기). 둘 다 0~1이다.

    폭발은 신호 직후 burst_seconds 동안 줄고, 밝기는 그 뒤 부드럽게 줄어 타격 시점에 0이 된다.
    """
    cue = profile.cue_lead_seconds
    burst = min(1., max(0., 1 - (cue - remaining_seconds) / burst_seconds))
    fading = cue - burst_seconds
    ratio = 1. if fading <= 0 else min(1., max(0., remaining_seconds / fading))
    return burst, ratio * ratio * (3 - 2 * ratio)
