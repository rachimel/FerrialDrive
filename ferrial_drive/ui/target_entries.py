"""활성 표적만 순회하고 퇴장한 표적은 ID 조회로만 남기는 HUD 표적 목록."""


class TargetEntries(dict):
    """순회·길이·items는 활성 표적이다. 조회·get·in은 퇴장 표적도 찾는다."""

    def __init__(self):
        super().__init__()
        self.retired = {}

    def retire(self, keys):
        for key in keys:
            if dict.__contains__(self, key):
                self.retired[key] = dict.pop(self, key)

    def __missing__(self, key):
        return self.retired[key]

    def __contains__(self, key):
        return dict.__contains__(self, key) or key in self.retired

    def __setitem__(self, key, value):
        self.retired.pop(key, None)
        dict.__setitem__(self, key, value)

    def get(self, key, default=None):
        if dict.__contains__(self, key):
            return dict.__getitem__(self, key)
        return self.retired.get(key, default)

    def clear(self):
        self.retired.clear()
        dict.clear(self)
