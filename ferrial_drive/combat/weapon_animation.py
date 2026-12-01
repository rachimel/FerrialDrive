"""수납·인출·조준과 총 이동 모션 선택. 실제 이동과 사격 규칙은 소유하지 않는다."""

from dataclasses import dataclass
from math import isfinite


HELD_GUN_MOTIONS = frozenset((
    "gun_ready", "gun_hip_fire", "gun_hip_dash", "gun_aim_enter",
    "gun_aim_hold", "gun_aim_fire", "gun_aim_exit", "gun_aim_dash",
))


@dataclass(frozen=True)
class WeaponMotion:
    name: str
    elapsed_seconds: float
    playback_speed: float = 1
    loop: bool = False
    direction: str = "se"

    @property
    def clip_name(self):
        return self.name + "/" + self.direction

    @property
    def motion(self):
        return self.name


class WeaponAnimation:
    def __init__(self, *, swap_speed=1, aim_speed=1):
        if any(not isfinite(v) or v <= 0 for v in (swap_speed, aim_speed)):
            raise ValueError("스왑·조준 배율은 양수 유한값이어야 한다.")
        self.swap_speed = swap_speed
        self.aim_speed = aim_speed
        self.reset()

    def reset(self):
        self.kind = self.target_kind = "melee"
        self.queue = []
        self.queue_speed = None
        self.elapsed_seconds = 0.0
        self.aiming = False
        self.aim_transition = None
        self.aim_elapsed_seconds = 0.0
        self.movement_state = "idle"
        self.movement_elapsed_seconds = 0.0
        self.animation_speed = 1

    @property
    def switching(self):
        return bool(self.queue)

    @property
    def switch_speed(self):
        """진행 중인 전환의 재생 배율."""
        return self.queue_speed or self.swap_speed

    def request(self, kind, *, force=False, draw_only_speed=None):
        """draw_only_speed를 주면 총을 넣는 동작 없이 발검만 그 배율로 재생한다."""
        if kind not in ("melee", "ranged"):
            raise ValueError("근접·원거리 무기만 지원한다.")
        if self.switching or (kind == self.kind and not force):
            return False
        self.target_kind = kind
        self.queue = ["sword_sheath" if self.kind == "melee" else "gun_holster",
                      "sword_draw" if kind == "melee" else "gun_draw"]
        self.queue_speed = None
        if draw_only_speed is not None and self.kind == "ranged" and kind == "melee":
            if not isfinite(draw_only_speed) or draw_only_speed <= 0:
                raise ValueError("발검 재생 배율은 양수 유한값이다.")
            self.queue = ["sword_draw"]
            self.queue_speed = draw_only_speed
        self.elapsed_seconds = 0
        self.aim_transition = None
        return True

    def equip(self, kind):
        """전환 동작 없이 바로 장착한다. 진행 중인 전환도 대체한다."""
        if kind not in ("melee", "ranged"):
            raise ValueError("근접·원거리 무기만 지원한다.")
        self.kind = self.target_kind = kind
        self.queue = []
        self.queue_speed = None
        self.elapsed_seconds = 0.0
        self.aiming = False
        self.aim_transition = None

    def update(self, seconds, durations, *, aiming=False, state="idle", animation_speed=1):
        if not isfinite(seconds) or seconds < 0 or not isfinite(animation_speed) or animation_speed <= 0:
            raise ValueError("갱신 시간은 0 이상 초, 재생 배율은 양수다.")
        self.animation_speed = animation_speed
        seconds *= animation_speed
        self.elapsed_seconds += seconds * (self.switch_speed if self.switching else 1)
        while self.queue and self.elapsed_seconds + 1e-10 >= durations.get(self.queue[0], 0.5):
            self.elapsed_seconds = max(0, self.elapsed_seconds - durations.get(self.queue[0], 0.5))
            self.queue.pop(0)
            if not self.queue:
                self.kind = self.target_kind
                self.aiming = False
                self.elapsed_seconds = 0
                self.queue_speed = None
        self.aim_elapsed_seconds += seconds * self.aim_speed
        aiming = aiming and self.kind == "ranged" and not self.switching
        if aiming != self.aiming:
            self.aiming = aiming
            self.aim_transition = "gun_aim_enter" if aiming else "gun_aim_exit"
            self.aim_elapsed_seconds = 0
        if self.kind != "ranged" or self.switching:
            self.aim_transition = None
        if self.aim_transition and self.aim_elapsed_seconds >= durations.get(self.aim_transition, 2/3):
            self.aim_transition = None
        if state != self.movement_state:
            self.movement_elapsed_seconds = 0
            self.movement_state = state
        self.movement_elapsed_seconds += seconds

    def select(self, state, *, shot_age_seconds, shot_interval_seconds, durations):
        if self.queue:
            return WeaponMotion(self.queue[0], self.elapsed_seconds, self.animation_speed * self.switch_speed)
        if self.kind == "melee":
            return None
        prefix = "gun_aim" if self.aiming else "gun_hip"
        if self.aim_transition:
            return WeaponMotion(self.aim_transition, self.aim_elapsed_seconds, self.animation_speed * self.aim_speed)
        if state in ("dash", "boost"):
            return WeaponMotion(prefix + "_dash", self.movement_elapsed_seconds, self.animation_speed, True)
        if shot_age_seconds < shot_interval_seconds:
            name = prefix + "_fire"
            speed = durations.get(name, 0.5) / shot_interval_seconds
            return WeaponMotion(name, shot_age_seconds * speed, speed)
        return WeaponMotion("gun_aim_hold" if self.aiming else "gun_ready", self.movement_elapsed_seconds,
                            self.animation_speed, True)
