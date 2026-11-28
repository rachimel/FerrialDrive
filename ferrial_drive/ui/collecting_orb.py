"""피격 오브의 월드 확산과 화면 게이지 회수를 연속적으로 연결한다."""

from dataclasses import dataclass
from math import hypot

from ferrial_drive.combat.hit_shockwaves import EnergyParticle
from .effects import sample_absorption_curve


@dataclass
class CollectingOrb:
    particle: EnergyParticle
    gain: float
    delay: float
    duration: float
    waypoint: tuple
    destination: tuple
    side: int
    offsets: tuple
    elapsed: float = 0.
    start: tuple | None = None
    scale: float = 1.

    @property
    def arrived(self):
        return self.elapsed >= self.delay + self.duration

    def scatter(self, camera, seconds):
        p = self.particle
        u = seconds / p.lifetime
        spread = 1 - (1 - u)**2
        return camera.world_to_screen(tuple(c + d * spread for c, d in zip(p.origin, p.travel)))

    def advance(self, seconds, camera):
        if self.arrived:
            return False
        self.elapsed += seconds
        if self.start is None and self.elapsed >= self.delay:
            self.start = self.scatter(camera, self.delay)
            self.scale = camera.zoom
            # 첫 베지에 제어점을 확산 속도에 맞춰 경로 전환 시 접선을 보존한다.
            p = self.particle
            factor = 2 * (1 - self.delay/p.lifetime) / p.lifetime * self.scale * (.72*self.duration/3)
            vx, vy = p.travel
            self.offsets = (self.offsets[0], (vx*factor + self.side*90, vy*factor - 100), *self.offsets[2:])
        return self.arrived

    def pose(self, camera):
        p = self.particle
        if self.start is None:
            return (*self.scatter(camera, self.elapsed), p.radius*camera.zoom*(1-.25*self.elapsed/p.lifetime), 1., 0., 1.)
        u = min(1., (self.elapsed-self.delay)/self.duration)
        def point(t):
            return sample_absorption_curve(t, self.start, self.waypoint, self.destination, self.side, self.offsets)
        x, y = point(u)
        step = .001 if u < .999 else -.001
        nx, ny = point(u + step)
        vx, vy = (nx-x)/step, (ny-y)/step
        length = hypot(vx, vy)
        stretch = 1 + min(2.8, length/self.duration/600) * min(1., u/.09)
        radius = p.radius*self.scale*(1-.25*self.delay/p.lifetime)
        if length < 1e-6:
            return x, y, radius, 1., 0., 1.
        return x, y, radius, vx/length, vy/length, stretch
