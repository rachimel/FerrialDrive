"""조작 동작 → 키 배정표. 입력 처리와 조작 안내가 같은 표를 읽는다. 창·SDL을 import하지 않는다.

키는 SDL 상수 이름으로 적고 실행부가 pico 모듈로 코드를 찾는다. 마우스 왼쪽 버튼(`attack`)은 재배정하지 않는다.
키 설정 화면은 아직 없다. 배정을 바꾸려면 `KeyBindings(overrides)`를 실행부에 공급한다.
"""

# 이동 네 방향. 값은 이동 계산이 쓰는 방향 토큰이다.
MOVE_TOKENS = {"move_up": "w", "move_left": "a", "move_down": "s", "move_right": "d"}
DEFAULT_KEYS = {
    "move_up": ("SDLK_w",), "move_left": ("SDLK_a",), "move_down": ("SDLK_s",), "move_right": ("SDLK_d",),
    "dash": ("SDLK_LSHIFT", "SDLK_RSHIFT"), "boost": ("SDLK_SPACE",), "lock": ("SDLK_q",), "swap": ("SDLK_e",),
    "guard": ("SDLK_x",), "overdrive": ("SDLK_r",), "ultimate": ("SDLK_v",), "loadout": ("SDLK_f",),
    "assault": ("SDLK_c",),
}
# 표시 이름이 상수 이름과 다른 키. 좌우 구분 키는 한 이름으로 보인다.
KEY_LABELS = {"SDLK_LSHIFT": "Shift", "SDLK_RSHIFT": "Shift", "SDLK_LCTRL": "Ctrl", "SDLK_RCTRL": "Ctrl",
              "SDLK_SPACE": "Space", "SDLK_UP": "↑", "SDLK_LEFT": "←", "SDLK_DOWN": "↓", "SDLK_RIGHT": "→"}
MOUSE_LABELS = {"attack": "LMB"}


class KeyBindings:
    def __init__(self, overrides=None):
        keys = dict(DEFAULT_KEYS)
        for action, names in (overrides or {}).items():
            if action not in keys or not names or not all(name.startswith("SDLK_") for name in names):
                raise ValueError(f"키 배정이 유효하지 않다: {action}")
            keys[action] = tuple(names)
        used = [name for names in keys.values() for name in names]
        if len(used) != len(set(used)):
            raise ValueError("한 키를 두 동작에 배정할 수 없다.")
        self.keys = keys

    def action(self, pico, code):
        """눌린 키 코드에 배정된 동작. 없으면 None이다."""
        for action, names in self.keys.items():
            if any(getattr(pico, name, None) == code for name in names):
                return action
        return None

    def labels(self, action):
        """안내에 그릴 키 이름들. `move`는 위·왼쪽·아래·오른쪽 순서의 네 키다."""
        if action == "move":
            return tuple(self.labels(direction)[0] for direction in MOVE_TOKENS)
        if action in MOUSE_LABELS:
            return (MOUSE_LABELS[action],)
        name = self.keys[action][0]
        return (KEY_LABELS.get(name, name.removeprefix("SDLK_").upper()),)
