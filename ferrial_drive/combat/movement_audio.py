"""공격 활성 구간·실제 명중·부스트 시작을 효과음에 연결한다."""

from ferrial_drive.rendering.motion_vectors import target_phase
from math import floor
from random import Random


class MovementSoundCues:
    def __init__(self, player, active_windows, *, easing="accelerate", motion=None):
        self.player = player
        # 타격마다 [시작, 끝] 하나 또는 그 목록. 구간마다 휘두르는 소리를 낸다.
        self.active_windows = [[tuple(w)] if not isinstance(w[0], (list, tuple)) else [tuple(x) for x in w]
                               for w in active_windows]
        self.easing = easing
        self.motion = motion or {"pebble_interval_seconds": [0.1, 0.24], "run_steps_per_cycle": 2}
        bank = getattr(player, "bank", {})
        self.metal_replaces_hit = bank.get("hit_metal", {}).get("replaces_hit") is True
        # 콤보 금속 명중 전용 구성: 써는 소리(약·강) 뒤에 찢김과 지연된 금속 피격음이 이어진다. 없으면 hit_metal을 쓴다.
        self.combo_metal = isinstance(bank, dict) and all(
            name in bank for name in ("hit_metal_combo", "hit_cut_light", "hit_cut_heavy"))
        self.random = Random(61)
        self.reset()

    def reset(self):
        self.last_strike_id = (-1, -1)
        self.last_attack_step_id = -1
        self.boost_active = False
        self.dash_active = False
        self.run_step = None
        self.pebble_remaining_seconds = 0
        self.player.reset()

    def stop_loops(self):
        """대시 분사·마찰 반복음을 페이드아웃한다. `update`를 거르는 정지·장면 전환 전에 부른다.

        반복음은 `update`가 매 프레임 켜고 끄므로, 부르지 않고 갱신을 멈추면 마지막 상태로 계속 울린다.
        """
        self.player.set_loop("dash_jet", False)
        self.player.set_loop("scrape", False)
        self.dash_active = False
        self.pebble_remaining_seconds = 0

    def play_sword_impact(self, energy_level, *, metal_hit, gain=1, attack_index=None):
        """gain은 전용 타격층이 겹치는 연출(Break Assault)에서 기본 피격음을 낮출 때 쓴다.

        attack_index는 콤보 타격 번호(0부터)다. 콤보 금속 명중이면 마지막 타격(4타)은 강한 써는 소리를 쓴다.
        """
        options = {"energy_level": energy_level} | ({"gain": gain} if gain != 1 else {})
        if metal_hit and attack_index is not None and self.combo_metal:
            self.player.play("hit_cut_heavy" if attack_index >= 3 else "hit_cut_light", **options)
            self.player.play("hit_metal_combo", **options)
            return
        if not (metal_hit and self.metal_replaces_hit):
            self.player.play("hit", **options)
        if metal_hit:
            self.player.play("hit_metal", **options)

    def update(self, delta_seconds, controller, steps, hits, *, prepare_before_seconds=0,
               energy_level=1, run_phase=None, scraping=False, dashing=False, dash_output=1, hit_materials=None):
        self.player.update(delta_seconds)
        boost_active = controller.boost_remaining_seconds > 0
        # 한 프레임에 준비와 분사가 모두 끝나도 시작음을 놓치지 않는다.
        if (boost_active and not self.boost_active) or 0 < prepare_before_seconds <= delta_seconds:
            self.player.play("boost")
        self.boost_active = boost_active
        for step in steps:
            attack_index = int(step.clip_name[6:8]) - 1
            phase = target_phase(step.end_seconds / step.duration_seconds, easing=self.easing)
            contact_phases = self.motion.get("attack_step_phases")
            if (contact_phases and step.strike_id > self.last_attack_step_id
                    and phase >= contact_phases[attack_index]):
                # 접지 시연은 타격마다 한 번만 처리한다. 활주·부스트에서 늦게 따라 재생하지 않는다.
                if not step.dash and not step.boosting:
                    self.player.play("step", gain=self.motion.get("attack_step_gain", 0.3))
                self.last_attack_step_id = step.strike_id
            for window_index, (start, _) in enumerate(self.active_windows[attack_index]):
                key = step.strike_id, window_index
                if key > self.last_strike_id and phase >= start:
                    self.player.play(f"swing_{attack_index + 1}", energy_level=energy_level)
                    self.last_strike_id = key
        if hits:
            metal_hit = any((hit_materials or {}).get(target_id) == "metal" for _, target_id in hits)
            # 같은 프레임의 타격 단계에서 명중한 타격 번호를 찾는다. 여러 개면 가장 뒤 타격을 쓴다.
            attack_indices = {step.strike_id: int(step.clip_name[6:8]) - 1 for step in steps}
            found = [attack_indices[strike_id] for strike_id, _ in hits if strike_id in attack_indices]
            self.play_sword_impact(energy_level, metal_hit=metal_hit, attack_index=max(found) if found else None)
        dash_active = dashing and not boost_active and prepare_before_seconds <= 0
        if dash_active and not self.dash_active:
            self.player.play("dash_ignite")
        self.player.set_loop("dash_jet", dash_active, gain=dash_output)
        self.dash_active = dash_active
        self.player.set_loop("scrape", scraping,
                             gain=self.motion.get("dash_scrape_gain", 1) if dash_active else 1)
        if scraping:
            self.pebble_remaining_seconds -= delta_seconds
            if self.pebble_remaining_seconds <= 0:
                self.player.play("pebble")
                self.pebble_remaining_seconds = self.random.uniform(*self.motion["pebble_interval_seconds"])
        else:
            self.pebble_remaining_seconds = 0
        step = floor(run_phase * self.motion["run_steps_per_cycle"]) if run_phase is not None else None
        if step is not None and step != self.run_step:
            self.player.play("step")
        self.run_step = step
