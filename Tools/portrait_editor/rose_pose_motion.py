"""로제 포즈 전환 동작. import만으로 창이나 Live2D를 시작하지 않는다.

포즈 값(JSON)을 목표로 파라미터마다 정해진 시간에 멈추는 5차 곡선을 따라가고, 상의 교체와 대기 중 움직임을 더한다.
렌더·입력·시간 갱신은 실행하는 쪽에서 관리한다.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

POSE_FILE = Path(__file__).resolve().parent / 'rose_pose_values.json'
OUTFIT_PARAM = 'ParamRosePose'  # 0 팔짱, 1 한 손 허리. 중간값은 두 상의가 겹쳐 보여 쓰지 않는다
EYE_PARAMS = ('ParamEyeLOpen', 'ParamEyeROpen')

STEP_SEC = 1 / 240
BLINK_SEC = 0.16
OUTFIT_SWAP_SEC = 0.14      # 눌림 한가운데에서 상의를 바꾼다
SOFT_KNEE = 8.0             # 몸 각도는 이 값부터 완만하게 눌러 한계에 딱 부딪히지 않게 한다
SOFT_LIMIT = 10.0
IDLE_SCALE = 1.5
TAP_EVERY_SEC, TAP_SEC = 5.5, 0.7
FINGER_PARAM = 'ParamRoseTap'   # 팔 위의 손·허리 손의 손가락 들기(0~1). 없는 모델에서는 건너뛴다
GRIP_PARAM = 'ParamRoseGrip'    # 팔짱 반대 손·내린 손의 손가락 쥐기(0~1). 없는 모델에서는 건너뛴다
HAND_EASE_SEC = 0.3             # 포즈를 바꾸면 직전 손 모양에서 이 시간 동안 이어 간다
# 포즈 값의 hands.tap / hands.grip에 적지 않은 항목은 아래 값을 쓴다. 시간은 초다
TAP_DEFAULTS = {'start': 0.9, 'cycle': 1.8, 'beats': (0.0, 0.34), 'raise': 0.17, 'drop': 0.06, 'amount': 1.0}
GRIP_DEFAULTS = {'start': 1.6, 'cycle': 3.6, 'close': 0.35, 'hold': 0.45, 'release': 0.75,
                 'amount': 1.0, 'rest': 0.0}   # rest는 쥐지 않는 동안 유지하는 값

# 대기 중 천천히 체중을 옮기는 흔들림: (파라미터, 크기, 주기 초, 위상)
WEIGHT_SHIFT = (('ParamBodyAngleZ', 1.6, 3.4, 0.0), ('ParamBodyAngleX', 2.4, 4.6, 1.3),
                ('ParamAngleX', 3.0, 4.6, 0.5), ('ParamAngleZ', 1.4, 2.9, 2.1))

# 전환 곡선. 이름 앞부분: (시작 지연 초, 이동 시간 초). 위에서부터 먼저 맞는 것을 쓴다
TRANSITIONS = (
    ('ParamEyeBall', (0.00, 0.18)),
    ('ParamEye', (0.03, 0.22)),
    ('ParamBrow', (0.04, 0.30)),
    ('ParamBodyAngle', (0.00, 0.55)),
    ('ParamRoseStep', (0.00, 0.55)),
    ('ParamAngle', (0.06, 0.52)),
    ('ParamRoseArm', (0.06, 0.50)),
    ('', (0.03, 0.40)),
)
SWAP_DIP = -3.0             # 상의를 바꾸는 순간을 가리는 눌림(ParamBodyAngleY). 한 번 내려갔다 돌아온다
SWAP_DIP_SEC = 0.30         # 눌림의 가운데가 상의 교체 시각이다


def quintic_segment(start, velocity, target, duration):
    """(start, velocity)에서 출발해 duration 뒤 속도·가속도 0으로 target에 닿는 5차식 계수."""
    distance = target - start
    return (start, velocity, 0.0,
            (10 * distance - 6 * velocity * duration) / duration ** 3,
            (-15 * distance + 8 * velocity * duration) / duration ** 4,
            (6 * distance - 3 * velocity * duration) / duration ** 5)


def quintic_state(segment, time_sec):
    """계수의 time_sec 시점 (위치, 속도)."""
    position = sum(c * time_sec ** power for power, c in enumerate(segment))
    velocity = sum(power * c * time_sec ** (power - 1) for power, c in enumerate(segment) if power)
    return position, velocity


def swap_dip(since_swap_sec):
    part = since_swap_sec / SWAP_DIP_SEC + 0.5
    return SWAP_DIP * math.sin(math.pi * part) ** 2 if 0.0 < part < 1.0 else 0.0


def load_poses(path=POSE_FILE):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if not data.get('poses'):
        raise ValueError(f'포즈가 없다: {path}')
    return data


def gesture_spec(defaults, overrides):
    unknown = set(overrides) - set(defaults)
    if unknown:
        raise ValueError(f'모르는 손동작 항목: {sorted(unknown)}')
    spec = {**defaults, **overrides}
    if spec['cycle'] <= 0 or not 0.0 <= spec['amount'] <= 1.0:
        raise ValueError(f'손동작 값이 범위를 벗어난다: {spec}')
    return spec


def finger_tap(elapsed_sec, spec):
    """포즈를 고른 뒤 지난 시간에 대한 손가락 들기 값. beats의 각 시각에서 천천히 들고 빠르게 내린다."""
    if elapsed_sec < spec['start']:
        return 0.0
    phase = (elapsed_sec - spec['start']) % spec['cycle']
    for beat in spec['beats']:
        local = phase - beat
        if 0.0 <= local < spec['raise']:
            return spec['amount'] * math.sin(0.5 * math.pi * local / spec['raise'])
        if spec['raise'] <= local < spec['raise'] + spec['drop']:
            return spec['amount'] * (1.0 - ((local - spec['raise']) / spec['drop']) ** 2)
    return 0.0


def finger_grip(elapsed_sec, spec):
    """포즈를 고른 뒤 지난 시간에 대한 쥐기 값. rest에서 amount까지 쥐고 버틴 뒤 푼다."""
    rest = spec['rest']
    if elapsed_sec < spec['start']:
        return rest
    phase = (elapsed_sec - spec['start']) % spec['cycle']
    if phase < spec['close']:
        part = phase / spec['close']
    elif phase < spec['close'] + spec['hold']:
        return spec['amount']
    else:
        part = 1.0 - (phase - spec['close'] - spec['hold']) / spec['release']
    part = max(0.0, min(1.0, part))
    return rest + (spec['amount'] - rest) * part * part * (3.0 - 2.0 * part)


def soft_limit(value, knee=SOFT_KNEE, limit=SOFT_LIMIT):
    over = abs(value) - knee
    if over <= 0:
        return value
    return math.copysign(knee + (limit - knee) * math.tanh(over / (limit - knee)), value)


class PoseMotion:
    """포즈 전환 상태. defaults는 움직일 파라미터의 기본값, ranges는 (최소, 최대)다."""

    def __init__(self, defaults, ranges, config):
        self.segments = {}   # 진행 중인 이동: 이름 -> [경과 초, 이동 시간, 계수]
        self.pending = {}    # 시작을 기다리는 이동: 이름 -> [남은 지연 초, 이동 시간, 목표]
        self.dipping = False
        self.defaults = dict(defaults)
        self.ranges = dict(ranges)
        self.poses = config['poses']
        self.idle_settings = config['idle']
        invalid = [(pose['id'], name, value) for pose in self.poses for name, value in pose['values'].items()
                   if name not in self.ranges or not self.ranges[name][0] <= value <= self.ranges[name][1]]
        if invalid:
            raise ValueError(f'모델에 없거나 범위를 벗어난 포즈 값: {invalid}')
        defaults_by_key = {'tap': TAP_DEFAULTS, 'grip': GRIP_DEFAULTS}
        self.hands = [{key: gesture_spec(defaults_by_key[key], value)
                       for key, value in pose.get('hands', {}).items()} for pose in self.poses]
        self.hand_now = {FINGER_PARAM: 0.0, GRIP_PARAM: 0.0}
        self.hand_from = dict(self.hand_now)
        self.index = 0
        self.current = dict(self.defaults)
        self.velocity = {name: 0.0 for name in self.defaults}
        self.start = dict(self.defaults)
        self.target = dict(self.defaults)
        self.elapsed = 10.0
        self.blink = False
        self.swap_pending = False

    def values_of(self, index):
        values = dict(self.defaults)
        values.update(self.poses[index]['values'])
        return values

    def select(self, index):
        self.index = index % len(self.poses)
        self.start = dict(self.target)
        if OUTFIT_PARAM in self.start:
            self.start[OUTFIT_PARAM] = self.current[OUTFIT_PARAM]
        self.target = self.values_of(self.index)
        self.hand_from = dict(self.hand_now)
        self.elapsed = 0.0
        self.swap_pending = (OUTFIT_PARAM in self.target
                             and self.target[OUTFIT_PARAM] != self.start[OUTFIT_PARAM])
        changed = any(abs(self.target[name] - self.start[name]) > 1e-6 for name in self.target)
        self.dipping = self.swap_pending
        self._plan([name for name in self.defaults if name != OUTFIT_PARAM
                    and abs(self.target[name] - self.start[name]) > 1e-6])
        # 눈을 뜬 포즈끼리 바꿀 때만 깜빡임으로 시선 이동을 연다
        self.blink = changed and min(self.start[EYE_PARAMS[0]], self.target[EYE_PARAMS[0]]) > 0.5

    def toggle_outfit(self):
        """현재 포즈에서 상의만 바꾼다."""
        self.start = dict(self.target)
        self.start[OUTFIT_PARAM] = self.current[OUTFIT_PARAM]
        self.hand_from = dict(self.hand_now)
        self.target = dict(self.target)
        self.target[OUTFIT_PARAM] = 0.0 if self.target[OUTFIT_PARAM] > 0.5 else 1.0
        self.elapsed = OUTFIT_SWAP_SEC - SWAP_DIP_SEC / 2  # 눌림이 처음부터 재생되는 시각
        self.swap_pending = True
        self.blink = False
        self.dipping = True

    def _plan(self, names):
        """names의 새 이동을 예약한다. 시작 전까지는 진행 중인 이동을 이어 간다."""
        for name in names:
            delay, duration = next(timing for prefix, timing in TRANSITIONS if name.startswith(prefix))
            self.pending[name] = [delay, duration, self.target[name]]

    def _advance(self, name, h):
        if name in self.pending:
            wait = self.pending[name]
            wait[0] -= h
            if wait[0] <= 0:
                del self.pending[name]
                segment = quintic_segment(self.current[name], self.velocity[name], wait[2], wait[1])
                self.segments[name] = [0.0, wait[1], segment]
        moving = self.segments.get(name)
        if moving is None:
            return self.current[name], 0.0
        moving[0] = min(moving[1], moving[0] + h)
        position, velocity = quintic_state(moving[2], moving[0])
        if moving[0] >= moving[1]:
            del self.segments[name]
            velocity = 0.0
        return position, velocity

    def step(self, delta_sec):
        remaining = delta_sec
        while remaining > 1e-9:
            h = min(STEP_SEC, remaining)
            remaining -= h
            self.elapsed += h
            if self.swap_pending and self.elapsed >= OUTFIT_SWAP_SEC:
                self.swap_pending = False
            for name in self.defaults:
                if name == OUTFIT_PARAM:
                    source = self.target if self.elapsed >= OUTFIT_SWAP_SEC else self.start
                    self.current[name] = source[name]
                    continue
                x, v = self._advance(name, h)
                low, high = self.ranges[name]
                if name.startswith('ParamBodyAngle'):
                    low, high = low * 1.6, high * 1.6  # 출력할 때 soft_limit으로 누른다
                if x < low or x > high:
                    x, v = min(high, max(low, x)), 0.0
                self.current[name], self.velocity[name] = x, v
        values = dict(self.current)
        if self.dipping and 'ParamBodyAngleY' in values:
            values['ParamBodyAngleY'] += swap_dip(self.elapsed - OUTFIT_SWAP_SEC)
        for name in values:
            if name.startswith('ParamBodyAngle'):
                values[name] = soft_limit(values[name])
        if self.blink and self.elapsed < BLINK_SEC:
            closed = 1.0 - abs(2 * self.elapsed / BLINK_SEC - 1.0)
            for name in EYE_PARAMS:
                values[name] *= 1.0 - closed
        hands = self.hands[self.index]
        for key, name, curve in (('tap', FINGER_PARAM, finger_tap), ('grip', GRIP_PARAM, finger_grip)):
            if name not in values:
                continue
            spec = hands.get(key)
            if spec is not None and self.elapsed >= max(spec['start'], HAND_EASE_SEC):
                values[name] = curve(self.elapsed, spec)
            else:
                rest = spec.get('rest', 0.0) if spec is not None else 0.0
                part = max(0.0, min(1.0, self.elapsed / HAND_EASE_SEC))
                values[name] = self.hand_from[name] + (rest - self.hand_from[name]) * part * part * (3.0 - 2.0 * part)
            self.hand_now[name] = values[name]
        return values

    def idle(self, values, time_sec):
        """step 결과에 숨, 깜빡임, 발끝 까딱, 체중 이동을 덧씌운 새 값."""
        settings = self.idle_settings
        values = dict(values)
        values['ParamAngleZ'] += settings['angle_z_deg'] * math.sin(2 * math.pi * time_sec / settings['period_sec'])
        phase = time_sec % settings['blink_every_sec']
        if phase < settings['blink_sec']:
            closed = math.sin(math.pi * phase / settings['blink_sec'])
            for name in EYE_PARAMS:
                values[name] *= 1.0 - closed
        breath = 0.5 - 0.5 * math.cos(2 * math.pi * time_sec / 3.6)
        values['ParamBreath'] = breath
        values['ParamRoseArm'] = max(-1.0, min(1.0, values.get('ParamRoseArm', 0.0) + 0.35 * (breath - 0.5)))
        values['ParamBodyAngleZ'] += 1.2 * math.sin(2 * math.pi * time_sec / (settings['period_sec'] * 1.7))
        tap = (time_sec - 1.5) % TAP_EVERY_SEC
        if tap < TAP_SEC:
            values['ParamRoseToeVR'] = max(values.get('ParamRoseToeVR', 0.0),
                                           abs(math.sin(2 * math.pi * tap / TAP_SEC)))
        for name, amount, period, shift in WEIGHT_SHIFT:
            low, high = self.ranges[name]
            wave = IDLE_SCALE * amount * math.sin(2 * math.pi * time_sec / period + shift)
            values[name] = min(high, max(low, values[name] + wave))
        return values


def fit_camera(model, size, face):
    """중립 정점 범위로 전신 또는 머리 영역의 (배율, x, y)를 계산한다. GL 컨텍스트가 필요하다."""
    import numpy as np
    from OpenGL import GL

    GL.glViewport(0, 0, *size)
    model.Resize(*size)

    def projected(points, scale, dx, dy):
        model.SetScale(scale)
        model.SetOffset(dx, dy)
        model.Draw()
        matrix = np.asarray(model.GetMvp(), dtype=float).reshape(4, 4, order='F')
        clip = np.column_stack([points, np.zeros(len(points)), np.ones(len(points))]) @ matrix.T
        return clip[:, :2] / clip[:, 3:4]

    vertices = np.concatenate([np.asarray(model.GetDrawableVertices(i), dtype=float).reshape(-1, 2)
                               for i in range(len(model.GetDrawableIds()))])
    low, high = vertices.min(axis=0), vertices.max(axis=0)
    if face:
        span = high[1] - low[1]
        center = np.array([(low[0] + high[0]) / 2, high[1] - span * 0.11])
        frame = np.array([[center[0], high[1] - span * 0.22], [center[0], high[1]]])
    else:
        center = (low + high) / 2
        frame = np.array([[center[0], low[1]], [center[0], high[1]]])
    ys = projected(frame, 1.0, 0.0, 0.0)[:, 1]
    scale = 1.84 / max(1e-6, abs(ys[1] - ys[0]))
    point = center[None, :]
    origin = projected(point, scale, 0.0, 0.0)[0]
    axis_x = projected(point, scale, 1.0, 0.0)[0] - origin
    axis_y = projected(point, scale, 0.0, 1.0)[0] - origin
    offset = np.linalg.solve(np.column_stack([axis_x, axis_y]), -origin)
    return float(scale), float(offset[0]), float(offset[1])
