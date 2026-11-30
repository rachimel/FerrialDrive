"""게임에서 직접 공급할 수 있는 v2 HUD 표시 데이터."""

from dataclasses import dataclass
from math import isfinite

from ferrial_drive.ui.state import HudState
from ferrial_drive.ui.components import Rect


@dataclass(frozen=True)
class DialogueInfo:
    speaker: str
    lines: tuple[str, ...]
    dynamic_prefix_line: int | None = None


@dataclass(frozen=True)
class HudV2State:
    hud: HudState
    energy_ratio: float
    energy_level: int
    overdrive: bool = False
    counter: bool = False
    dash_ready: bool = True
    target_body: Rect | None = None
    dialogue: DialogueInfo | None = None
    overdrive_charge_ratio: float = 0
    ultimate_cooldown_seconds: float = 0
    ultimate_cooldown_duration_seconds: float = 5
    radar_scale: float = 1
    radar_solid_ratio: float = 0
    minimap_range: float = 1
    overdrive_standby_seconds: float = 0
    overdrive_remaining_seconds: float = 0
    overdrive_cooldown_seconds: float = 0
    skill_cooldown_seconds: float = 0
    back_weapon_cooldown_seconds: float = 0
    back_weapon_cooldown_duration_seconds: float = 5
    counter_cooldown_seconds: float = 0
    counter_cooldown_duration_seconds: float = 3
    ultimate_available: bool = True
    ultimate_level: int = 3
    guard_status: str = ""

    @property
    def overdrive_ready(self):
        return self.overdrive_standby_seconds > 0 and not self.overdrive

    @property
    def ultimate_ready(self):
        return self.ultimate_available and self.energy_level == 3 and self.ultimate_cooldown_seconds == 0

    @property
    def ultimate_recovery_ratio(self):
        return max(0, 1 - self.ultimate_cooldown_seconds / self.ultimate_cooldown_duration_seconds)

    @property
    def back_weapon_recovery_ratio(self):
        return max(0, 1 - self.back_weapon_cooldown_seconds / self.back_weapon_cooldown_duration_seconds)

    @property
    def counter_recovery_ratio(self):
        return max(0, 1 - self.counter_cooldown_seconds / self.counter_cooldown_duration_seconds)

    def __post_init__(self):
        for name in ("overdrive_standby_seconds", "overdrive_remaining_seconds", "overdrive_cooldown_seconds",
                     "skill_cooldown_seconds", "back_weapon_cooldown_seconds", "counter_cooldown_seconds"):
            if not isfinite(getattr(self, name)) or getattr(self, name) < 0:
                raise ValueError("Overdrive·쿨다운 시간은 0 이상의 유한값이어야 한다.")
        if not isfinite(self.radar_scale) or self.radar_scale <= 0:
            raise ValueError("레이더 배율은 유한한 양수여야 한다.")
        if not isfinite(self.radar_solid_ratio) or not 0 <= self.radar_solid_ratio <= 1:
            raise ValueError("레이더 불투명 전환 비율은 0~1이어야 한다.")
        if not isfinite(self.minimap_range) or self.minimap_range < 1:
            raise ValueError("미니맵 표시 거리 배율은 1 이상의 유한값이어야 한다.")
        if not isfinite(self.energy_ratio) or not 0 <= self.energy_ratio <= 1:
            raise ValueError("에너지 표시 비율은 0~1이어야 한다.")
        if type(self.energy_level) is not int or not 1 <= self.energy_level <= 3:
            raise ValueError("에너지 레벨은 1~3의 정수여야 한다.")
        if not isfinite(self.overdrive_charge_ratio) or not 0 <= self.overdrive_charge_ratio <= 1:
            raise ValueError('Overdrive 추가 충전 비율은 0~1이어야 한다.')
        if not isfinite(self.ultimate_cooldown_seconds) or self.ultimate_cooldown_seconds < 0:
            raise ValueError('필살기 쿨다운은 0 이상의 초 단위 값이어야 한다.')
        if not isfinite(self.ultimate_cooldown_duration_seconds) or self.ultimate_cooldown_duration_seconds <= 0:
            raise ValueError('필살기 전체 쿨다운은 양수의 초 단위 값이어야 한다.')
        if not isfinite(self.back_weapon_cooldown_duration_seconds) or self.back_weapon_cooldown_duration_seconds <= 0:
            raise ValueError("백웨폰 전체 쿨다운은 양수의 초 단위 값이어야 한다.")
        if not isfinite(self.counter_cooldown_duration_seconds) or self.counter_cooldown_duration_seconds <= 0:
            raise ValueError("카운터 전체 쿨다운은 양수의 초 단위 값이어야 한다.")
        body = self.target_body
        if body is not None and (not all(isfinite(value) for value in (body.x, body.y, body.width, body.height))
                                 or body.width <= 0 or body.height <= 0):
            raise ValueError("표적 몸통은 유한한 화면 좌표와 양수 크기가 필요하다.")
