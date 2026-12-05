"""인간형의 전투 상태를 직접 재생할 glTF 자세에 연결한다."""

from math import atan2, degrees, hypot

from ferrial_drive.json_io import read_json
from ferrial_drive.settings import HUMANOID_MOTION_FPS
from ferrial_drive.rendering.pico_runtime_mesh import PicoRuntimeMesh
from .attack_telegraph import windup_progress
from .enemy_storage import EnemyView


ATTACK_PHASES = ("windup", "active", "recovery")
HELD_POSE_FRACTION = .45
# 카타나 피니셔의 맞물린 피해 동작. 메시 카탈로그에 있을 때만 쓴다.
HELD_MOTION = "assault_victim"
HELD_BLEND_SECONDS = .2


class HumanoidMesh:
    def __init__(self, pico, path, lighting, settings, timings, scale, *, bicubic_upscale=False):
        catalog = read_json(path)
        self.scale = scale
        self.bounds = tuple(value * scale for value in catalog["body_bounds_pixels"])
        self.yaw_offset = catalog["yaw_offset_degrees"]
        self.energy_color = tuple(catalog["energy_color"])
        self.muzzle_bone = catalog["muzzle"]["bone"]
        self.muzzle_offset_m = tuple(catalog["muzzle"]["offset_m"])
        self.transition_seconds = catalog["transition_seconds"]
        if not 0 < self.transition_seconds:
            raise ValueError("인간형 메시의 동작 전환 시간은 양수여야 한다.")
        self.mesh = PicoRuntimeMesh(pico, path, lighting, catalog["projection"], settings.texture_quality,
                                    timings, texture_size=catalog.get("material_texture_size", 256),
                                    upscale_aa=settings.upscale_aa, enemy=True, bicubic_upscale=bicubic_upscale)
        try:
            self.durations = {}
            for name in ("move", "attack", "fire", "hit", "death", "knockdown"):
                motion = self.mesh.motion(name, "enemy")
                if motion is None:
                    raise ValueError(f"인간형 메시 동작 누락 {name}")
                self.durations[name] = motion.duration_seconds
            if HELD_MOTION in catalog["motions"]:
                self.durations[HELD_MOTION] = self.mesh.motion(HELD_MOTION, "enemy").duration_seconds
            self.attack_cuts = {}
            for name in ("attack", "fire"):
                active, recovery = catalog["attack_cuts_seconds"][name]
                if not 0 < active < recovery < self.durations[name]:
                    raise ValueError(f"인간형 메시의 공격 구간이 동작 범위를 벗어났다. {name}")
                self.attack_cuts[name] = (0., active, recovery, self.durations[name])
            self.mesh.geometry.skeletons["enemy"].indices[self.muzzle_bone]
        except BaseException:
            self.mesh.close()
            raise
        self.poses = {}
        self.previous = {}
        self.elapsed_seconds = None
        self.motion_tick = None
        self.use_instances = False
        # 피니셔에 붙잡힌 적. 피해 동작이 있으면 그 시각을 재생하고, 없으면 피격 자세를 유지한다.
        self.held_enemy_id = None
        self.held_motion_seconds = None

    @property
    def death_seconds(self):
        return self.durations["death"]

    def begin_frame(self, elapsed_seconds):
        tick = int(elapsed_seconds * HUMANOID_MOTION_FPS + 1e-8)
        continuous = self.elapsed_seconds is not None and self.elapsed_seconds <= elapsed_seconds
        self.same_motion_tick = continuous and tick == self.motion_tick
        self.previous, self.poses = (self.poses if continuous else {}), {}
        self.elapsed_seconds = elapsed_seconds
        self.motion_tick = tick
        if self.mesh.instance_batch is not None:
            self.mesh.instance_batch.begin_frame()

    def prepare_all(self, enemies):
        requests = []
        histories = []
        for enemy in enemies:
            eid = enemy.eid
            previous = self.previous.get(eid)
            if self.same_motion_tick and previous is not None:
                self.poses[eid] = previous
                continue
            request, start = self._pose_request(enemy, previous)
            requests.append(request)
            histories.append((eid, start))
        if not requests:
            return
        for (eid, start), (motion, _, _, source, _), pose in zip(
                histories, requests, self.mesh.enemy_bodies(requests), strict=True):
            self.poses[eid] = self.elapsed_seconds, motion, pose, start, source

    def _pose_request(self, enemy, previous):
        motion, seconds, yaw = self.playback(enemy)
        now = self.elapsed_seconds
        start, source = now, None
        if previous is not None and 0 <= now - previous[0] <= self.transition_seconds:
            _, previous_motion, previous_pose, start, source = previous
            if motion != previous_motion:
                start, source = now, previous_pose.local_transforms
        weight = 1.
        if source is not None:
            duration = self.transition_seconds
            if motion == "hit":
                duration = min(duration, .4 * enemy.knockback_duration_seconds)
            elif motion == HELD_MOTION:
                # 누운 제압 자세에서 꿇은 자세로 튀지 않게 길게 섞는다.
                duration = HELD_BLEND_SECONDS
            t = (now - start) / duration
            if t < 1:
                weight = t * t * (3 - 2 * t)
            else:
                source = None
        return (motion, seconds, yaw, source, weight), start

    def playback(self, enemy):
        if isinstance(enemy, EnemyView):
            fx, fy = enemy.facing_xy
            mx, my = enemy.locomotion_xy
        else:
            fx, fy = enemy.facing.x, enemy.facing.y
            mx, my = enemy.locomotion_step_m.x, enemy.locomotion_step_m.y
        yaw = self.yaw_offset + degrees(atan2(fy, fx))
        phase = enemy.phase
        if (self.held_motion_seconds is not None and enemy.enemy_id == self.held_enemy_id
                and HELD_MOTION in self.durations):
            # 맞물린 피해 동작은 처치된 뒤에도 연출이 끝날 때까지 이어진다. 사망 동작은 선 자세에서 시작한다.
            return HELD_MOTION, min(self.held_motion_seconds, self.durations[HELD_MOTION]), yaw
        if not enemy.alive:
            return "death", max(0., self.death_seconds - enemy.death_remaining_seconds), yaw
        if self.held_enemy_id is not None and enemy.enemy_id == self.held_enemy_id:
            return "hit", self.durations["hit"] * HELD_POSE_FRACTION, yaw
        if phase == "break":
            elapsed = max(0., enemy.break_duration_seconds - enemy.remaining_seconds)
            return "knockdown", elapsed, yaw
        if enemy.knockback_remaining_seconds > 0:
            ratio = 1 - enemy.knockback_remaining_seconds / enemy.knockback_duration_seconds
            return "hit", max(0., ratio) * self.durations["hit"], yaw
        moving = hypot(mx, my) > 1e-6
        walking_recovery = (phase == "recovery" and enemy.attack_kind == "ranged" and moving
                            and enemy.profile.recovery_seconds - enemy.remaining_seconds >= .12)
        if phase in ATTACK_PHASES and not walking_recovery:
            motion = "fire" if enemy.attack_kind == "ranged" else "attack"
            index = ATTACK_PHASES.index(phase)
            first, last = self.attack_cuts[motion][index:index + 2]
            if phase == "windup":
                progress = windup_progress(enemy.profile, enemy.attack_kind, enemy.remaining_seconds)
            else:
                progress = 1 - enemy.remaining_seconds / getattr(enemy.profile, f"{phase}_seconds")
            ratio = min(1., max(0., progress))
            return motion, first + (last - first) * ratio, yaw
        backwards = mx * fx + my * fy < -1e-6
        if moving and not backwards:
            yaw = self.yaw_offset + degrees(atan2(my, mx))
        stride_seconds = enemy.locomotion_m / max(1e-6, enemy.profile.speed_mps)
        return "move", -stride_seconds if backwards else stride_seconds, yaw

    def draw_shadow(self, enemy, x, foot, zoom, opacity, softness):
        pose = self.poses[enemy.eid][2]
        self.mesh.draw_shadow(pose, x, foot, self.scale * zoom, opacity, softness, reuse_for_body=False)

    def draw_body(self, enemy, x, foot, zoom, *, paint=True):
        _, motion, pose, _, _ = self.poses[enemy.eid]
        scale = self.scale * zoom
        if paint:
            self.mesh.paint(pose, x, foot, scale, energy_color=self.energy_color)
        muzzles = ()
        if enemy.alive and enemy.phase == "active" and motion == "fire":
            dx, dy = self.mesh.enemy_anchor(pose, self.muzzle_bone, self.muzzle_offset_m)
            muzzles = ((x + dx * scale, foot + dy * scale),)
        return motion, muzzles

    def draw_flash(self, enemy, x, foot, zoom, level):
        """맞은 기체의 같은 자세를 흰 틴트로 덧그린다."""
        self.mesh.paint(self.poses[enemy.eid][2], x, foot, self.scale * zoom, energy_color=self.energy_color,
                        tint=(1., 1., 1.), tint_mix=.12, brightness=2.5, opacity=.8 * level)

    def _instance_rows(self, rows):
        return [(self.poses[enemy.eid][2], x, foot) for foot, x, enemy, *_ in rows]

    def _instances(self):
        if self.mesh.instance_batch is None:
            from ferrial_drive.rendering.runtime_mesh_instances import RuntimeMeshInstances

            self.mesh.instance_batch = RuntimeMeshInstances(self.mesh)
            self.mesh.instance_batch.begin_frame()
        return self.mesh.instance_batch

    def prepare_instances(self):
        """인스턴스 본체·그림자 자원을 로딩에서 만든다."""
        self._instances().prepare_shadows()

    def draw_bodies(self, rows, zoom):
        self._instances().draw_bodies(self._instance_rows(rows), self.scale * zoom, self.energy_color)

    def draw_shadows(self, rows, zoom, opacity, softness):
        if len(rows) == 1:
            foot, x, enemy, *_ = rows[0]
            self.draw_shadow(enemy, x, foot, zoom, opacity, softness)
            return
        self._instances().draw_shadows(self._instance_rows(rows), self.scale * zoom, opacity, softness)

    def close(self):
        self.mesh.close()
