"""Break Assault 전용 카메라의 시간표. 렌더러·교전과 독립이다.

shots의 시각은 연출에서 흐르는 시간(초)이라 타격 정지 중에는 멈춘다.
구도는 easeOutQuint로 넘어가고, 타격의 줌 펀치와 화면 킥은 실제 시간(초)의 elastic으로 되튕긴다.
"""

from dataclasses import dataclass
from math import cos, exp, hypot, isfinite, sin

from ferrial_drive.animation import ease_out_quint, elastic_out


# 돌진 떨림에서 연속 번호의 방향을 겹치지 않게 흩는 각(라디안)
RUMBLE_ANGLE = 2.39996


def _smooth(value):
    value = min(1., max(0., value))
    return value * value * (3 - 2 * value)


@dataclass(frozen=True)
class CameraShot:
    zoom: float
    bias: float             # 0이면 플레이어, 1이면 주 대상을 화면 중심에 둔다.
    lead_m: float           # 시전 방향으로 앞서 보는 거리
    response_seconds: float  # 위치가 목표를 따라붙는 시간 상수


@dataclass(frozen=True)
class AssaultCameraSettings:
    # (시각, 확대, 편향, 앞섬 m, 추적 시간 상수 초)
    shots: tuple
    # 타격마다 순간적으로 더 당기는 비율과 되튕김이 끝나는 시간
    punches: tuple
    punch_seconds: float
    # 타격 방향 화면 킥의 되튕김이 끝나는 시간. 진폭은 타격 설정이 준다.
    kick_seconds: float
    # 결정타의 줌 펀치와 킥은 더 오래 되튕겨 여운을 남긴다.
    final_kick_seconds: float
    # 돌진 중 화면 떨림: (시작 초, 끝 초, 진폭 화면 픽셀, 방향을 바꾸는 간격 초)
    rumble: tuple
    # 위아래 어두운 띠의 화면 높이 비율과 나타나고 사라지는 시간
    letterbox_ratio: float
    letterbox_in_seconds: float
    letterbox_out_seconds: float
    # 화면 끝의 불투명도와, 띠에서 그 값을 유지한 뒤 안쪽으로 투명해지기 시작하는 비율
    letterbox_opacity: float
    letterbox_solid_ratio: float
    # 발밑 좌표 대신 기체의 몸이 화면 중심에 오도록 올리는 높이(확대 전 픽셀)
    focus_height_pixels: float

    @classmethod
    def from_config(cls, config):
        values = dict(config)
        values["shots"] = tuple(tuple(row) for row in values["shots"])
        values["punches"] = tuple(values["punches"])
        values["rumble"] = tuple(values["rumble"])
        return cls(**values)

    def __post_init__(self):
        shots = self.shots
        if (len(shots) < 2 or any(len(row) != 5 or not all(map(isfinite, row)) for row in shots)
                or shots[0][0] != 0 or any(a[0] >= b[0] for a, b in zip(shots, shots[1:]))
                or any(row[1] <= 0 or not 0 <= row[2] <= 1 or row[4] <= 0 for row in shots)):
            raise ValueError("Break Assault 카메라 시간표가 올바르지 않다.")
        if (len(self.punches) != 4 or any(not isfinite(v) or v < 0 for v in self.punches)
                or not all(isfinite(v) and v > 0
                           for v in (self.punch_seconds, self.kick_seconds, self.final_kick_seconds))
                or len(self.rumble) != 4 or not all(map(isfinite, self.rumble))
                or not 0 <= self.rumble[0] < self.rumble[1] or self.rumble[2] < 0 or self.rumble[3] <= 0
                or not 0 <= self.letterbox_ratio < .3
                or not 0 <= self.letterbox_opacity <= 1 or not 0 <= self.letterbox_solid_ratio < 1
                or not isfinite(self.focus_height_pixels) or self.focus_height_pixels < 0
                or min(self.letterbox_in_seconds, self.letterbox_out_seconds) <= 0):
            raise ValueError("Break Assault 카메라의 펀치·떨림·검은 띠 설정이 올바르지 않다.")

    def shot_at(self, seconds):
        """시간표의 두 지점을 easeOutQuint로 이은 구도."""
        shots = self.shots
        if seconds >= shots[-1][0]:
            return CameraShot(*shots[-1][1:])
        index = next(i for i in range(1, len(shots)) if seconds < shots[i][0])
        a, b = shots[index - 1], shots[index]
        t = ease_out_quint((seconds - a[0]) / (b[0] - a[0]))
        return CameraShot(*(x + (y - x) * t for x, y in zip(a[1:], b[1:])))

    def letterbox_at(self, seconds, duration_seconds):
        """띠 한 줄의 화면 높이 비율."""
        return self.letterbox_ratio * min(_smooth(seconds / self.letterbox_in_seconds),
                                          _smooth((duration_seconds - seconds) / self.letterbox_out_seconds))


class AssaultCameraRig:
    """시전 한 번의 카메라 상태. 카메라에 위치와 확대를 직접 넣는다."""

    # 시전 직전 확대에서 시간표로 넘어가는 시간
    BLEND_IN_SECONDS = .12

    def __init__(self, settings, start_zoom):
        self.settings, self.start_zoom = settings, start_zoom
        self.punch_amount = self.punch_age_seconds = 0.
        self.kick_pixels = (0., 0.)
        self.kick_age_seconds = 0.
        self.punch_duration_seconds = settings.punch_seconds
        self.kick_duration_seconds = settings.kick_seconds

    def punch(self, index):
        self.punch_amount, self.punch_age_seconds = self.settings.punches[index], 0.
        final = index == len(self.settings.punches) - 1
        self.punch_duration_seconds = self.settings.final_kick_seconds if final else self.settings.punch_seconds
        self.kick_duration_seconds = self.settings.final_kick_seconds if final else self.settings.kick_seconds

    def kick(self, direction, pixels):
        """타격 방향으로 화면을 차고 elastic으로 되튕긴다."""
        length = hypot(*direction) or 1.
        self.kick_pixels = tuple(value / length * pixels for value in direction)
        self.kick_age_seconds = 0.

    def advance(self, real_seconds):
        self.punch_age_seconds += real_seconds
        self.kick_age_seconds += real_seconds

    @property
    def punch_ratio(self):
        return 1 + self.punch_amount * (1 - elastic_out(self.punch_age_seconds / self.punch_duration_seconds))

    def zoom_at(self, seconds):
        zoom = self.settings.shot_at(seconds).zoom
        blend = _smooth(seconds / self.BLEND_IN_SECONDS)
        return (self.start_zoom + (zoom - self.start_zoom) * blend) * self.punch_ratio

    def frame(self, camera, player_world, target_world, lead_world, seconds, real_seconds):
        """lead_world는 시전 방향 1m의 월드 픽셀 벡터다."""
        shot = self.settings.shot_at(seconds)
        desired = tuple(a + (b - a) * shot.bias + lead * shot.lead_m
                        for a, b, lead in zip(player_world, target_world, lead_world))
        desired = desired[0], desired[1] - self.settings.focus_height_pixels
        weight = 1 - exp(-real_seconds / shot.response_seconds)
        position = tuple(a + (b - a) * weight for a, b in zip(camera.position, desired))
        camera.drive(position, self.zoom_at(seconds), real_seconds)

    def offset_pixels(self, seconds):
        """타격 킥과 돌진 떨림을 합친 화면 변위."""
        remain = 1 - elastic_out(self.kick_age_seconds / self.kick_duration_seconds)
        return tuple(kick * remain + shake for kick, shake in zip(self.kick_pixels, self.rumble_offset(seconds)))

    def rumble_offset(self, seconds):
        start, end, amplitude, interval = self.settings.rumble
        if not start <= seconds < end:
            return 0., 0.
        step = int((seconds - start) / interval)
        return cos(step * RUMBLE_ANGLE) * amplitude, sin(step * RUMBLE_ANGLE) * amplitude
