"""직접 조작 보고서의 전투·HUD 단서로 입력을 복원하고 같은 입력 열을 재생한다."""

from bisect import bisect_left
from hashlib import sha256
import json
from math import cos, isfinite, sin
from random import Random
import re


TAPE_FORMAT = "fdrive-combat-input-v1"


class ReportReplay:
    def __init__(self, path):
        doc = json.loads(path.read_bytes())
        self.actions = []
        self.seen = set()
        self.tape = []
        self.finished_frame = None
        self.seed = 318
        if doc.get("format") == TAPE_FORMAT:
            self.source = doc["source"]
            self.inputs = doc["inputs"]
            self.deltas = doc["update_seconds"]
            self.seed = doc["seed"]
            if not self.inputs or len(self.inputs) != len(self.deltas):
                raise ValueError("입력과 시간 표본 수가 맞지 않는다.")
            if not all(isfinite(dt) and dt >= 0 for dt in self.deltas):
                raise ValueError("입력 재생 간격은 0 이상 유한한 초여야 한다.")
            for command in self.inputs:
                if (len(command["mouse"]) != 2 or not all(map(isfinite, command["mouse"]))
                        or not set(command["keys"]) <= {"w", "a", "s", "d", "left_shift"}
                        or any(type(command[field]) is not bool for field in
                               ("loadout", "swap", "boost", "overdrive", "held", "primary", "ultimate"))):
                    raise ValueError("입력 재생의 키·좌표·동작 형식 오류")
            return
        if doc.get("input_mode") != "interactive" or doc.get("scenario") != "combat":
            raise ValueError("직접 조작 combat 보고서 또는 복원된 입력 파일이 필요하다.")
        self.source = str(path)
        self.inputs = None
        frames = doc["benchmark"]["frames"]
        if not frames:
            raise ValueError("직접 조작 보고서에 표본이 없다.")
        self.times = [frame["session_ms"] / 1000 for frame in frames]
        if (not all(map(isfinite, self.times)) or
                any(later < earlier for earlier, later in zip(self.times, self.times[1:]))):
            raise ValueError("직접 조작 프레임 시각은 유한하고 시간순이어야 한다.")
        self.deltas = [1 / 60, *(b - a for a, b in zip(self.times, self.times[1:]))]
        self.hints = []
        self.equipment_changes = []
        self.regular_shots, self.followups = [], []
        self.overdrive_labels = set()
        self.last_overdrive = float("-inf")
        self.desired_loadout = 1
        self.last_motion = None
        self.pending_cast = False
        motion, target, weapon, casting = None, None, "melee", False
        for i, frame in enumerate(frames):
            for event in frame.get("hud_atlas_uploads", ()):
                label = event["text"]
                if event["role"] == "small" and "m/s" in label:
                    motion = label.split(" · ", 1)[0]
                elif event["role"] == "target_name" and (match := re.search(r"crowd\d+", label)):
                    target = match.group()
                elif event["role"] == "v2_overdrive" and label == "O":
                    self.overdrive_labels.add(i)
            state = frame.get("combat_state", {})
            desired = state.get("weapon_kind", weapon)
            loadout = any(e["type"] == "loadout_transition_start" for e in frame.get("combat_events", ()))
            if loadout or desired != weapon:
                self.equipment_changes.append(self.times[i])
            weapon = desired
            for event in frame.get("combat_events", ()):
                if event["type"] == "gun_fire":
                    (self.followups if event.get("followup") else self.regular_shots).append(self.times[i])
            scopes = frame.get("function_timings_ns")
            cast_start = False
            if scopes is not None:
                active = "update.ultimate_move" in scopes
                cast_start, casting = active and not casting, active
            self.hints.append((motion, target, weapon, loadout, bool(state.get("loadout_transition")), cast_start, casting))

    @staticmethod
    def _near(samples, now, before, after):
        index = bisect_left(samples, now - before)
        return index < len(samples) and samples[index] <= now + after

    def _reconstruct(self, app, i):
        motion, target, weapon, loadout, fading, cast, casting = self.hints[i]
        self.pending_cast = casting and (cast or self.pending_cast)
        now = self.times[i]
        hud = app.hud.state.hud
        if loadout:
            self.desired_loadout = 3 - self.desired_loadout
        change_loadout = hud.active_loadout_index + 1 != self.desired_loadout and app.loadout_fade_seconds <= 0
        swap = not change_loadout and not fading and hud.active_weapon_kind != weapon
        w, h = app.window_size
        mouse = (w * (.5 + .25 * cos(i * .018)), h * (.5 + .2 * sin(i * .018)))
        entry = app.hud.enemies.get(target)
        if entry is not None and app.hud.target_is_active(entry):
            x, y = app.camera.world_to_screen(app.hud.target_position(target), include_feedback=False)
            mouse = max(0, min(w - 1, round(x))), max(0, min(h - 1, round(y)))
        keys = []
        if motion in ("약출력 대시", "강출력 대시", "부스트"):
            # 이동 방향은 로그에 없어 마지막 표시 표적을 향하는 화면 방향으로 보완한다.
            dx, dy = mouse[0] - w / 2, mouse[1] - h / 2
            if abs(dx) >= abs(dy) * .5:
                keys.append("d" if dx >= 0 else "a")
            if abs(dy) >= abs(dx) * .5:
                keys.append("s" if dy >= 0 else "w")
            if motion == "강출력 대시":
                keys.append("left_shift")
        boost = motion == "부스트" and self.last_motion != motion
        if i == 0 and not any(h[0] == "부스트" for h in self.hints):
            # 부스트가 표시된 표본이 없으면 별도 동작 검증을 한 번 포함한다.
            boost = True
        self.last_motion = motion
        overdrive = i in self.overdrive_labels and now - self.last_overdrive >= app.overdrive_settings.duration_seconds
        if overdrive:
            self.last_overdrive = now
        firing = self._near(self.regular_shots, now, .035, .015)
        melee = (motion == "공격" or self._near(self.followups, now, .09, .18))
        held = firing if weapon == "ranged" else melee and not self._near(self.equipment_changes, now, 0, .5)
        primary = held and (not app.attack_held or weapon == "ranged" or
                            (app.tonfa.combo.waiting_for_input if app.second_loadout and app.tonfa else False))
        return dict(keys=keys, mouse=mouse, loadout=change_loadout, swap=swap, boost=boost,
                    overdrive=overdrive, held=held, primary=primary, ultimate=self.pending_cast)

    def step(self, app, index):
        if index < 0:
            return
        if self.finished_frame is None and app.encounter.result != "running":
            self.finished_frame = index
        if index == 0:
            app.set_energy_level(3)
            for obj, attr in ((app.hud.damage_numbers, "random"), (app.hud.absorption, "random"),
                              (app.hit_shockwaves, "particle_random")):
                getattr(obj, attr).seed(self.seed)
            app.ultimate.roll = Random(self.seed).random
        command = self.inputs[index] if self.inputs is not None else self._reconstruct(app, index)
        self.tape.append(command)
        app.keys.difference_update(("a", "d", "s", "w", "left_shift"))
        app.keys.update(command["keys"])
        app.mouse = tuple(command["mouse"])
        for key in ("loadout", "swap"):
            if command[key]:
                app.release_attack()
                app.perform_hud_action(key)
        if command["overdrive"] and not app.hud.state.overdrive:
            app.perform_hud_action("overdrive")
        if command["boost"]:
            (app.combat or app.controller).request_boost(app.movement(), app.aim())
        if not command["held"] and app.attack_held:
            app.release_attack()
        app.attack_held = command["held"]
        if command["primary"]:
            app.request_primary_attack()
        if command["ultimate"]:
            if not app.ultimate.can_cast(app.hud.state.hud.active_loadout_index, app.hud.energy_amount):
                app.set_energy_level(3)
                cost = app.ultimate.loadouts[app.hud.state.hud.active_loadout_index].growth.energy_cost
                energy = app.hud.energy_amount
                app.hud.set_energy_amount(energy.recover(max(0, cost - energy.amount)))
            accepted = bool(app.start_ultimate())
            self.actions.append([index + 1, "ultimate", accepted])
            if accepted:
                self.pending_cast = False
        hud = app.hud.state.hud
        self.seen.add((hud.active_loadout_index + 1, hud.active_weapon_kind))

    def save(self, path):
        document = dict(format=TAPE_FORMAT, source=self.source, seed=self.seed,
                        update_seconds=self.deltas[:len(self.tape)], inputs=self.tape)
        payload = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode()
        path.write_bytes(payload)
        return sha256(payload).hexdigest()
