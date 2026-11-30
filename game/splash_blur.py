"""스플래시 전환의 초점 흐림과 세로 모션 블러. 게임 렌더러의 방향 블러를 재사용한다."""

from contextlib import contextmanager

from ferrial_drive.ui.components import Rect


# 이보다 짧은 번짐(px)은 레이어를 거치지 않고 그대로 그린다.
MIN_LENGTH_PIXELS = .5
# 가로·세로를 겹칠 때 두 레이어의 대상 텍스처를 나누는 배율.
INNER_RESOLUTION_SCALE = .999
# 번짐 길이 몇 px마다 표본 하나를 둘지.
PIXELS_PER_SAMPLE = 2


def _samples(length):
    return min(65, max(9, int(length / PIXELS_PER_SAMPLE) | 1))


class SplashBlur:
    """`provider`는 방향 블러를 가진 게임 렌더러를 돌려준다. 없으면 흐림 없이 그린다.

    렌더러의 대상 텍스처는 두 장이므로, 흐림 안에서 다시 요청한 흐림은 그대로 통과시킨다.
    """

    def __init__(self, provider=None):
        self.provider = provider
        self.active = False

    def _renderer(self):
        renderer = self.provider() if self.provider else None
        return renderer if hasattr(renderer, "directional_blur") else None

    def prepare(self):
        """재생 중에 셰이더를 만들지 않도록 미리 준비한다."""
        renderer = self._renderer()
        if renderer is not None:
            renderer.prepare_directional_blur()

    @contextmanager
    def _claim(self, length):
        """흐림을 적용할 수 있으면 렌더러를, 아니면 None을 준다."""
        renderer = self._renderer()
        if self.active or renderer is None or length < MIN_LENGTH_PIXELS:
            yield None
            return
        self.active = True
        try:
            yield renderer
        finally:
            self.active = False

    @staticmethod
    def _layer(renderer, bounds, displacement, resolution_scale=1):
        return renderer.directional_blur(bounds, displacement, 1, _samples(max(map(abs, displacement))),
                                         resolution_scale=resolution_scale)

    @contextmanager
    def vertical(self, bounds, length):
        """길이(px)만큼 세로로 번지게 한다."""
        with self._claim(length) as renderer:
            if renderer is None:
                yield
                return
            with self._layer(renderer, bounds, (0, length)):
                yield

    @contextmanager
    def soft(self, bounds, length):
        """가로와 세로 번짐을 겹쳐 초점이 나간 상태를 만든다.

        불투명도를 가진 일반 합성만 담는다. 가산 합성은 투명 레이어의 알파를 만들지 않는다.
        """
        with self._claim(length) as renderer:
            if renderer is None:
                yield
                return
            # 바깥 합성은 세로 여백을 두지 않으므로 안쪽의 세로 번짐까지 영역에 넣는다.
            spread = Rect(bounds.x, bounds.y - length, bounds.width, bounds.height + 2 * length)
            with self._layer(renderer, spread, (length, 0)):
                with self._layer(renderer, bounds, (0, length), INNER_RESOLUTION_SCALE):
                    yield
