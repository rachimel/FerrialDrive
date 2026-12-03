"""적 처치 연출의 상태와 덧그리기 도형. 렌더러·교전 판정과 독립이다.

연출 종류
- cut(검 처치): 벤 선의 섬광과 양쪽으로 갈라져 빛나는 단면, 단면에서 튀는 불꽃.
- delayed(콤보 마지막 타 처치): 몸에 금이 번진 뒤 한 박자 늦게 폭발한다.
- blast(총·기타 처치): 즉시 폭발과 금속 파편, 바닥 그을음.
- heavy(큰 적·Break 처치): 날아가며 두 번 튕기는 먼지와 오래 남는 잔해 연기.

몸체는 기존 사망 동작을 그대로 쓰고 이 모듈은 위에 덧그린다. 폭발·파편·먼지는 기존 효과에
사건으로 넘긴다. 좌표는 월드 픽셀이고 방향은 화면 방향 단위 벡터다.
"""

from dataclasses import dataclass, field
from math import cos, hypot, isfinite, pi, sin, tau
from random import Random

KILL_STYLES = ("cut", "delayed", "blast", "heavy")

DEFAULT_SETTINGS = {
    "enabled": True,
    # 이 기종은 무기와 상관없이 heavy로 쓰러진다.
    "large_kinds": ["humanoid"],
    "max_effects": 24,
    # 작은 적도 읽히도록 기체 반경에 하한과 배율을 둔다. (월드 px)
    "min_size_pixels": 34,
    "size_scale": 1.5,
    "cut_seconds": 0.42,
    "delay_seconds": 0.28,
    "bounce_seconds": [0.2, 0.42],
    "scorch_seconds": 1.6,
    "smoke_seconds": 2.6,
    "cut_color": "#E8FBFF",
    "glow_color": "#FFB35C",
    "scorch_color": "#140F0B",
    "smoke_color": "#5A5650",
}


def choose_style(source, kind, *, finishing=False, large_kinds=()):
    """처치 원인과 기종으로 연출을 고른다. source는 sword·gun·finisher 또는 None이다."""
    if source == "finisher" or kind in large_kinds:
        return "heavy"
    if source == "sword":
        return "delayed" if finishing else "cut"
    return "blast"


def _unit(vector, fallback=(1., 0.)):
    length = hypot(*vector) if vector is not None else 0.
    if length < 1e-9 or not isfinite(length):
        return fallback
    return vector[0] / length, vector[1] / length


@dataclass
class KillEffect:
    style: str
    origin: tuple  # 몸통 중심 (월드 px)
    ground: tuple  # 발 위치 (월드 px)
    axis: tuple  # 타격 진행 방향
    cut: tuple  # 베인 선 방향
    size: float  # 기체 반경 (월드 px)
    birth: float
    seed: int
    key: object = None  # 위치를 따라갈 적 ID
    fired: set = field(default_factory=set)


class KillEffects:
    def __init__(self, settings=None):
        merged = {**DEFAULT_SETTINGS, **(settings or {})}
        self.enabled = merged["enabled"]
        self.large_kinds = tuple(merged["large_kinds"])
        self.max_effects = merged["max_effects"]
        self.min_size_pixels = merged["min_size_pixels"]
        self.size_scale = merged["size_scale"]
        self.cut_seconds = merged["cut_seconds"]
        self.delay_seconds = merged["delay_seconds"]
        self.bounce_seconds = tuple(merged["bounce_seconds"])
        self.scorch_seconds = merged["scorch_seconds"]
        self.smoke_seconds = merged["smoke_seconds"]
        self.colors = {name: merged[f"{name}_color"] for name in ("cut", "glow", "scorch", "smoke")}
        seconds = (self.min_size_pixels, self.size_scale, self.cut_seconds, self.delay_seconds, self.scorch_seconds, self.smoke_seconds, *self.bounce_seconds)
        if (type(self.enabled) is not bool or type(self.max_effects) is not int or self.max_effects < 1
                or not all(isfinite(value) and value > 0 for value in seconds)):
            raise ValueError("처치 연출의 활성·상한·크기·시간(초) 설정 오류")
        self.reset()

    def reset(self):
        self.items = []
        self.time_seconds = 0.
        self.random = Random(1203)

    def lifetime(self, style):
        if style == "cut":
            return self.cut_seconds
        if style == "delayed":
            return self.delay_seconds + self.scorch_seconds
        if style == "blast":
            return self.scorch_seconds
        return max(self.smoke_seconds, self.scorch_seconds)

    def spawn(self, style, origin, ground, axis, cut_axis, size, *, key=None):
        """연출을 시작하고 즉시 처리할 사건 목록을 돌려준다."""
        if style not in KILL_STYLES:
            raise ValueError(f"지원하지 않는 처치 연출이다: {style}")
        if not self.enabled:
            return []
        axis = _unit(axis)
        # 베인 선이 없으면 진행 방향에 수직으로 벤 것으로 본다.
        cut = _unit(cut_axis, (-axis[1], axis[0]))
        size = max(float(size), self.min_size_pixels) * self.size_scale
        effect = KillEffect(style, tuple(origin), tuple(ground), axis, cut, size, self.time_seconds,
                            self.random.randrange(1 << 30), key)
        self.items.append(effect)
        del self.items[:-self.max_effects]
        return self._due(effect)

    def update(self, seconds):
        """시간을 진행하고 이번에 도래한 사건 (이름, 연출) 목록을 돌려준다."""
        self.time_seconds += seconds
        now = self.time_seconds
        self.items = [effect for effect in self.items if now - effect.birth < self.lifetime(effect.style)]
        return [event for effect in self.items for event in self._due(effect)]

    def _due(self, effect):
        """연출별 사건 일정. 한 번 낸 사건은 다시 내지 않는다."""
        age = self.time_seconds - effect.birth
        schedule = {"cut": (("split", 0.),),
                    "delayed": (("crack", 0.), ("explode", self.delay_seconds)),
                    "blast": (("explode", 0.),),
                    "heavy": (("launch", 0.), *((f"bounce_{index}", when)
                                                for index, when in enumerate(self.bounce_seconds)))}[effect.style]
        events = []
        for name, when in schedule:
            if name not in effect.fired and age + 1e-9 >= when:
                effect.fired.add(name)
                events.append((name, effect))
        return events

    def follow(self, key, origin, ground):
        """사망 동작으로 미끄러지는 몸을 따라 연출 위치를 옮긴다."""
        for effect in self.items:
            if effect.key == key:
                effect.origin, effect.ground = tuple(origin), tuple(ground)

    def floor_triangles(self, to_screen):
        """적 몸 아래에 깔 그을음 삼각형 (점 셋, 색, 불투명도)."""
        floor = []
        for effect in self.items:
            age = self.time_seconds - effect.birth
            if effect.style in ("blast", "delayed", "heavy"):
                start = self.delay_seconds if effect.style == "delayed" else 0.
                if age >= start:
                    self._scorch(floor, effect, age - start, to_screen)
        return floor

    def body_triangles(self, to_screen):
        """다른 월드 효과보다 위에 그릴 단면·금·연기 삼각형."""
        body = []
        for effect in self.items:
            age = self.time_seconds - effect.birth
            if effect.style == "cut":
                self._cut(body, effect, age, to_screen)
            elif effect.style == "delayed" and age < self.delay_seconds:
                self._cracks(body, effect, age / self.delay_seconds, to_screen)
            elif effect.style == "heavy":
                self._smoke(body, effect, age, to_screen)
        return body

    def triangles(self, to_screen):
        return self.floor_triangles(to_screen) + self.body_triangles(to_screen)

    def _quad(self, out, a, b, half_width, color, opacity, to_screen):
        direction = _unit((b[0] - a[0], b[1] - a[1]))
        nx, ny = -direction[1] * half_width, direction[0] * half_width
        corners = [to_screen((x, y)) for x, y in ((a[0] + nx, a[1] + ny), (b[0] + nx, b[1] + ny),
                                                   (b[0] - nx, b[1] - ny), (a[0] - nx, a[1] - ny))]
        out.append((corners[0], corners[1], corners[2], color, opacity))
        out.append((corners[0], corners[2], corners[3], color, opacity))

    def _fan(self, out, center, radii, color, opacity, to_screen, segments=12):
        middle = to_screen(center)
        rim = [to_screen((center[0] + cos(tau * i / segments) * radii[0],
                          center[1] + sin(tau * i / segments) * radii[1])) for i in range(segments)]
        for i in range(segments):
            out.append((middle, rim[i], rim[(i + 1) % segments], color, opacity))

    def _cut(self, out, effect, age, to_screen):
        """베인 선 섬광이 지나간 뒤 단면이 위아래로 벌어지며 식는다."""
        progress = min(1., age / self.cut_seconds)
        ox, oy = effect.origin
        cx, cy = effect.cut
        nx, ny = -cy, cx
        length = effect.size * 2.8
        # 섬광: 첫 0.1초 동안 선 끝까지 뻗고 굵게 빛난다.
        reach = min(1., age / 0.06)
        flash = max(0., 1 - age / 0.16)
        if flash > 0:
            a = (ox - cx * length * .5, oy - cy * length * .5)
            b = (a[0] + cx * length * reach, a[1] + cy * length * reach)
            self._quad(out, a, b, effect.size * .16 * flash + 1.5, self.colors["cut"], .55 * flash, to_screen)
            self._quad(out, a, b, effect.size * .05 + 1., "#FFFFFF", flash, to_screen)
        # 단면: 몸 폭만큼의 빛나는 두 선이 서로 멀어진다.
        gap = effect.size * .32 * (1 - (1 - progress) ** 3)
        glow = (1 - progress) ** 1.5
        half = effect.size * .9
        for sign in (-1, 1):
            sx, sy = ox + nx * gap * sign, oy + ny * gap * sign
            a, b = (sx - cx * half, sy - cy * half), (sx + cx * half, sy + cy * half)
            self._quad(out, a, b, 5., self.colors["glow"], .35 * glow, to_screen)
            self._quad(out, a, b, 2., "#FFF6E0", .95 * glow, to_screen)
        # 단면 불꽃: 선을 따라 흩어진 짧은 줄기가 바깥으로 튄다.
        rng = Random(effect.seed)
        for _ in range(10):
            along = rng.uniform(-half, half)
            sign = rng.choice((-1, 1))
            speed = rng.uniform(.8, 1.6) * effect.size
            life = rng.uniform(.18, .34)
            spread = rng.uniform(-.5, .5)
            if age >= life:
                continue
            t = age / life
            bx, by = ox + cx * along, oy + cy * along
            dx, dy = nx * sign + cx * spread, ny * sign + cy * spread
            head = (bx + dx * speed * t, by + dy * speed * t + 60 * t * t)
            tail = (bx + dx * speed * t * .55, by + dy * speed * t * .55)
            self._quad(out, tail, head, 2., self.colors["glow"], 1 - t, to_screen)

    def _cracks(self, out, effect, progress, to_screen):
        """중심에서 지그재그 금이 번지고 끝으로 갈수록 빛이 세진다."""
        rng = Random(effect.seed)
        ox, oy = effect.origin
        opacity = .45 + .55 * progress
        for branch in range(6):
            angle = tau * branch / 6 + rng.uniform(-.35, .35)
            points = [(ox, oy)]
            segments = 4
            for step in range(1, segments + 1):
                distance = effect.size * .95 * step / segments
                wobble = rng.uniform(-.45, .45)
                points.append((ox + cos(angle + wobble) * distance, oy + sin(angle + wobble) * distance * .8))
            shown = progress * segments
            for index in range(segments):
                if shown <= index:
                    break
                a, b = points[index], points[index + 1]
                part = min(1., shown - index)
                b = (a[0] + (b[0] - a[0]) * part, a[1] + (b[1] - a[1]) * part)
                width = 3.6 - .6 * index
                self._quad(out, a, b, width + 4., self.colors["glow"], .4 * opacity, to_screen)
                self._quad(out, a, b, width * .6, "#FFF6E0", opacity, to_screen)
        # 터지기 직전 중심이 하얗게 차오른다.
        core = progress ** 3
        if core > .02:
            self._fan(out, effect.origin, (effect.size * .45 * core, effect.size * .36 * core),
                      "#FFF6E0", .8 * core, to_screen, 10)

    def _scorch(self, out, effect, age, to_screen):
        fade = 1 - age / self.scorch_seconds
        if fade <= 0:
            return
        radius = effect.size * (1.25 if effect.style == "heavy" else 1.)
        self._fan(out, effect.ground, (radius, radius * .42), self.colors["scorch"], .42 * fade, to_screen, 16)

    def _smoke(self, out, effect, age, to_screen):
        """마지막으로 튕긴 뒤 잔해에서 피어오르는 연기."""
        rest = effect.ground
        start = self.bounce_seconds[-1]
        if age < start:
            return
        rng = Random(effect.seed)
        local = age - start
        span = self.smoke_seconds - start
        for puff in range(7):
            delay = puff * span / 9
            life = span * .55
            t = (local - delay) / life
            if not 0 <= t < 1:
                continue
            drift = rng.uniform(-.35, .35) * effect.size
            radius = effect.size * (.25 + .45 * t)
            center = (rest[0] + drift + t * effect.size * .3, rest[1] - effect.size * (.2 + 1.4 * t))
            opacity = .38 * sin(pi * t) * (1 - local / span * .6)
            self._fan(out, center, (radius, radius * .85), self.colors["smoke"], opacity, to_screen, 10)
