"""훈련장 로드아웃·필살기·스왑의 입력과 판정 회귀 검사."""

from dataclasses import replace
from pathlib import Path
from struct import Struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from ferrial_drive.combat.alternate_loadout import TonfaCombo
from ferrial_drive.combat.balance_csv import load_combat_balance_csv
from ferrial_drive.combat.config import CombatConfig
from ferrial_drive.combat.encounter_application import EncounterApplication
from ferrial_drive.combat.energy import EnergyAmount
from ferrial_drive.combat.geometry import Vec2
from ferrial_drive.combat.movement_application import MovementApplication
from ferrial_drive.combat.ranged_combat import RangedCombat, ShotPattern
from ferrial_drive.combat.sword_effects import SwordTarget
from ferrial_drive.combat.swap_actions import (
    MISSILE_BOOST_SECONDS, MISSILE_CONTACT_RADIUS_M, MISSILE_WAVE_DELAY_SECONDS, MissileImpact, SwapActions,
)
from ferrial_drive.combat.training_ground import GroundProjection
from ferrial_drive.combat.ultimate import (UltimateAttack, UltimateCast, UltimateCombat, UltimateLoadout,
                                            UltimateTiming, crowded_ultimate_direction)
from ferrial_drive.combat.weapon_animation import WeaponAnimation
from ferrial_drive.rendering.combat_action_effects import CombatActionEffects
from ferrial_drive.rendering.part_shadow_map import PartShadowMap
from ferrial_drive.rendering.pico_missile_effects import DUST, FIRE


ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "samples/sword_movement/movement_config.json"


class NewCombatActionsTests(unittest.TestCase):
    def test_encounter_reuses_stationary_targets_and_refreshes_changed_bounds(self):
        encounter = ROOT / "samples/combat_test_v1_5/encounter.json"
        app = EncounterApplication(CONFIG, encounter_path=encounter, enemy_count=2, demo=True, mute=True)
        hud_config = ROOT / "samples/ui_unit_test_v2"
        app.hud = app.hud_type(hud_config / "ui_config.json", hud_config / "hud_sample.json")
        app.bind_hud_world()
        unchanged = app.sword_targets
        enemy = next(iter(app.encounter.enemies.values()))
        target = app.find_sword_target(enemy.enemy_id)
        app.bind_hud_world()
        self.assertIs(app.sword_targets, unchanged)
        bounds = app.hud.target_bounds(enemy.enemy_id)
        app.enemy_sprite_bounds = {enemy.profile.kind: (-5, -10, 10, 14)}
        app.bind_hud_world()
        self.assertIs(app.find_sword_target(enemy.enemy_id), target)
        self.assertNotEqual(app.hud.target_bounds(enemy.enemy_id), bounds)
        bounds = app.hud.target_bounds(enemy.enemy_id)
        app.enemy_sprite_bounds[enemy.profile.kind] = (-8, -12, 16, 20)
        app.bind_hud_world()
        self.assertNotEqual(app.hud.target_bounds(enemy.enemy_id), bounds)
        center = app.targets_by_id[enemy.enemy_id].center_xy
        enemy.profile = replace(enemy.profile, height_pixels=enemy.profile.height_pixels + 3)
        app.bind_hud_world()
        self.assertNotEqual(app.targets_by_id[enemy.enemy_id].center_xy, center)
        enemy.position_m += Vec2(1, 2)
        app.bind_hud_world()
        self.assertIs(app.sword_targets, unchanged)
        self.assertNotEqual(target.position_m, enemy.position_xy)
        self.assertEqual(app.find_sword_target(enemy.enemy_id).position_m, enemy.position_xy)
        live = app.targets_by_id[enemy.enemy_id]
        self.assertEqual(app.hud.target_position(enemy.enemy_id), live.center_xy)
        self.assertEqual(app.hud.target_position_m(enemy.enemy_id), live.position_m)
        previous_center = live.center
        for _ in range(3):
            enemy.position_m += Vec2(2, -1)
            app.bind_hud_world()
            self.assertIs(app.targets_by_id[enemy.enemy_id], live)
            self.assertIs(app.sword_targets, unchanged)
        self.assertNotEqual(previous_center, live.center)
        missiles = app.missile_targets()
        self.assertEqual(missiles.get(enemy.enemy_id), enemy.position_m)
        self.assertEqual(dict(missiles.items())[enemy.enemy_id], enemy.position_m)
        enemy.health = 0
        app.bind_hud_world()
        self.assertIsNone(app.find_sword_target(enemy.enemy_id))
        app.encounter.reset()
        app.bind_hud_world()
        self.assertIsNotNone(app.find_sword_target(enemy.enemy_id))
        self.assertIsNot(app.targets_by_id[enemy.enemy_id], live)
        self.assertEqual([t.target_id for t in app.sword_targets], list(app.encounter.enemies))

    def test_moving_attack_shadow_joins_waists_and_omits_scabbard(self):
        def pose(x, y, z):
            return (x, y, z, 0, 0, 0, 1)

        base = PartShadowMap.__new__(PartShadowMap)
        base.waist = 1
        base.bone_indices = {"leg": 0, "waist": 1}
        base.tracks = {"dash": (24, ((pose(8, 1, 0), pose(10, 0, 20)),), (False, True))}
        action = PartShadowMap.__new__(PartShadowMap)
        action.waist = 0
        action.bone_indices = {"waist": 0, "hand": 1, "leg": 2, "scabbard": 3}
        action.caster_bones = ("hand", "leg", "scabbard")
        action.caster_indices = (1, 2, 3)
        action.corners = (((0, 0, 0),) * 8,) * 3
        action.ground_axes = ((1, 0, 0), (0, 1, 0))
        action.light_matrix = ((1, 0, 0), (0, 1, 0), (0, 0, 1))
        action.light_origin = (0, 0, 0)
        action.surface_light_position = None
        action.pivot = (0, 0)
        action.vertex_data = Struct("=72f")
        sample = (pose(3, 0, 4), pose(8, 1, 6), pose(-4, 0, 0), pose(999, 999, 0))
        vertices, bounds = action.project_pose(sample, sample, 0, (True, True, False, False), (0, 0),
                                               (base, ("dash", 0, (90, 90))), ("scabbard",))
        positions = action.vertex_data.unpack(vertices)
        self.assertEqual(positions[:3], (5, 11, 22))
        self.assertEqual(positions[24:27], (-1, 8, 0))
        self.assertEqual(positions[48:], (0,) * 24)
        self.assertLess(bounds[2], 20)

    def test_tonfa_ribbon_ends_at_current_hand_and_sector_draws_only_lines(self):
        effects = CombatActionEffects()
        renderer = Mock()

        def hand_at(phase):
            return Vec2(phase * 100, phase ** 2 * 100)

        effects.draw_tonfa_ribbon(renderer, hand_at, .5, 1., "#50B8F2")
        renderer.triangles.assert_called_once()
        renderer.filled_triangle.assert_not_called()
        self.assertEqual(renderer.line.call_count, 8)
        triangles = renderer.triangles.call_args.args[0]
        self.assertEqual(len(triangles), 16)
        last = triangles[-1]
        center = (Vec2(*last[1]) + Vec2(*last[2])) * .5
        self.assertEqual(center, hand_at(.5))

        renderer.reset_mock()
        camera = Mock(zoom=1)
        camera.world_to_screen.side_effect = lambda point: point
        effects.emit_tonfa(Vec2(), (Vec2(50, -5), Vec2(50, 5)), "#50B8F2")
        effects.draw(renderer, camera)
        self.assertEqual(renderer.line.call_count, 3)
        renderer.filled_triangle.assert_not_called()

    def test_balance_csv_changes_only_the_requested_training_value(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "balance.csv"
            path.write_text("key,value,description\ntonfa.damage,73,톤파 피해\n", encoding="utf-8")
            overrides = load_combat_balance_csv(path)
        normal = MovementApplication(CONFIG, demo=True, mute=True)
        edited = MovementApplication(CONFIG, demo=True, mute=True, balance_overrides=overrides)
        expected = normal.config | {"tonfa": normal.config["tonfa"] | {"damage": 73}}
        self.assertEqual(edited.config, expected)
        self.assertEqual(edited.tonfa.damage, 73)

    def test_shotgun_uses_one_shell_for_multiple_pellets_and_recovers_in_steps(self):
        gun = RangedCombat(CombatConfig(magazine_rounds=2, shot_interval_seconds=.1, ammo_recovery_delay_seconds=.5),
                           range_m=100, projection=GroundProjection(1, 1), recovery_interval_seconds=.25)
        pattern = ShotPattern(5, 2, 100)
        gun.update(.01, Vec2(), Vec2(100, 0), firing=True, pattern=pattern)
        self.assertEqual((gun.shots_fired, len(gun.projectiles), gun.ammo), (1, 5, 1))
        gun.update(.7, Vec2(), Vec2(100, 0))
        self.assertEqual(gun.ammo, 1)
        gun.update(.04, Vec2(), Vec2(100, 0))
        self.assertEqual((gun.ammo, gun.reloaded_rounds), (2, 1))

    def test_shotgun_energy_and_overdrive_allow_empty_magazine_and_extra_contact(self):
        app = MovementApplication(CONFIG, demo=True, mute=True)
        self.assertEqual(list(app.shotgun_damage), [11, 15, 19])
        self.assertEqual([pattern.pellet_count for pattern in app.shotgun_patterns["hip"]], [8, 12, 15])
        pattern = replace(app.shotgun_patterns["overdrive"][2], spread_degrees=0)
        self.assertGreater(pattern.range_m, app.shotgun_patterns["hip"][2].range_m)
        gun = RangedCombat(CombatConfig(magazine_rounds=1, bullet_speed_units_per_second=500),
                           range_m=68, projection=GroundProjection(1, 1))
        targets = (SwordTarget("near", Vec2(45, 0), 4), SwordTarget("far", Vec2(120, 0), 4))
        gun.ammo = 0
        gun.update(.06, Vec2(), Vec2(170, 0), targets, firing=True, max_shots=1,
                   pattern=pattern, damage=app.shotgun_damage[2], consume_ammo=False,
                   penetration_count=app.shotgun["overdrive_penetration_count"])
        gun.update(.2, Vec2(), Vec2(170, 0), targets)
        self.assertEqual(gun.ammo, 0)
        self.assertEqual(gun.shots_fired, 1)
        self.assertCountEqual([(target_id, impact.damage) for _, target_id, impact in gun.impact_events],
                              [("near", 19)] * pattern.pellet_count + [("far", 19)] * pattern.pellet_count)

    def test_right_click_aiming_does_not_survive_a_melee_swap(self):
        animator = WeaponAnimation()
        animator.update(.1, {}, aiming=True)
        self.assertFalse(animator.aiming)
        animator.request("ranged")
        animator.update(1.1, {}, aiming=True)
        self.assertTrue(animator.aiming)
        animator.request("melee")
        animator.update(1.1, {}, aiming=True)
        self.assertEqual(animator.kind, "melee")
        self.assertFalse(animator.aiming)
        self.assertIsNone(animator.aim_transition)

    def test_tonfa_six_alternating_hooks_and_opposite_overdrive_shots(self):
        tonfa = TonfaCombo(damage=48, shotgun_damage=60, reach_m=19, half_angle_degrees=10, hit_interval_seconds=.25)
        self.assertTrue(tonfa.touches(Vec2(), Vec2(1, 0), Vec2(15, 2)))
        self.assertFalse(tonfa.touches(Vec2(), Vec2(1, 0), Vec2(15, 3)))
        normal = tonfa.update(1.5, Vec2(1, 0), held=True, overdrive=False)
        self.assertEqual([hit.attack_hand for hit in normal], ["r", "l"] * 3)
        self.assertTrue(all(hit.shotgun_hand is None for hit in normal))
        tonfa.reset()
        strikes = tonfa.update(.75, Vec2(1, 0), held=True, overdrive=True)
        self.assertEqual([(hit.attack_hand, hit.shotgun_hand) for hit in strikes], [("r", "l"), ("l", "r")] * 3)
        for index, hit in enumerate(strikes):
            self.assertAlmostEqual(hit.offset_seconds, (.46 + index) * .125)

    def test_tonfa_followup_hits_a_ranged_target_via_projectile_contacts(self):
        gun = RangedCombat(CombatConfig(magazine_rounds=2, bullet_speed_units_per_second=100),
                           range_m=68, projection=GroundProjection(1, 1))
        target = SwordTarget("far", Vec2(80, 0), 4)
        gun.update(.1, Vec2(), target.center, (target,))
        gun.fire_followup(Vec2(1, 0), Vec2(1, 0), (target,), range_m=100, damage=60, seconds=.03)
        self.assertEqual((gun.ammo, gun.shots_fired), (2, 1))
        self.assertEqual(gun.shot_events, [(Vec2(1, 0), Vec2(1, 0))])
        self.assertEqual(gun.impact_events, [])
        self.assertEqual(next(iter(gun.projectiles)).position, Vec2(4, 0))
        gun.update(.8, Vec2(), target.center, (target,))
        self.assertEqual([(label, impact.damage) for _, label, impact in gun.impact_events], [("far", 60)])

    def test_tonfa_sector_and_hit_use_the_position_after_the_step(self):
        tonfa = TonfaCombo(damage=76, shotgun_damage=60, reach_m=50, half_angle_degrees=15,
                           hit_interval_seconds=.16, step_distance_m=1.4)
        position = Vec2()
        direction = Vec2(1, 0)

        def advance(aim, distance):
            nonlocal position
            position += aim * distance
            return position

        hits = tonfa.update(.16, direction, held=True, overdrive=False, advance=advance)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].origin_m, Vec2(1.4, 0))
        self.assertEqual(position, hits[0].origin_m)
        edge = tonfa.sector_edge(position, direction)
        self.assertEqual(edge[len(edge) // 2], Vec2(51.4, 0))
        for endpoint in (edge[0], edge[-1]):
            radial = endpoint - position
            self.assertAlmostEqual(radial.length, 50)
            self.assertAlmostEqual(radial.x / radial.length, tonfa.dot_limit)

    def test_capsule_and_multihit_final_position(self):
        cast = UltimateCast(UltimateAttack(100, 25, 70, 5, 100), UltimateTiming(.24, .10, .40, .24),
                            Vec2(), Vec2(1, 0))
        self.assertTrue(cast.touches_target(Vec2(110, 20), 0))
        self.assertFalse(cast.touches_target(Vec2(50, 26), 0))
        self.assertEqual(sum(cast.update(1 / 144) for _ in range(200)), 5)
        self.assertEqual(cast.position, Vec2(100, 0))

    def test_ultimate_prefers_largest_reachable_group_and_falls_back_to_lock(self):
        fallback = Vec2(-1, 0)
        south = [(Vec2(x, 54 + x / 2), 1) for x in (-4, -2, 0, 2, 4)]
        east = [(Vec2(75 + y, y), 1) for y in (-5, -3, -1, 1, 3, 5)]
        unreachable = [(Vec2(-360, -i), 1) for i in range(12)]
        for attack in (UltimateAttack(100, 25, 70, 5, 100), UltimateAttack(250, 5, 360, 1)):
            with self.subTest(attack=attack):
                best = crowded_ultimate_direction(attack, Vec2(), fallback, south + east + unreachable)
                cast = UltimateCast(attack, UltimateTiming(.24, .10, .4, .24), Vec2(), best)
                self.assertEqual(sum(cast.touches_target(position, radius) for position, radius in east), 6)
                self.assertEqual(crowded_ultimate_direction(attack, Vec2(), fallback, east[:4] + unreachable),
                                 fallback)
                edge = [(Vec2(attack.range_m + attack.radius_m + 1, 0), 1)] * 5
                direction = crowded_ultimate_direction(attack, Vec2(), fallback, edge)
                self.assertAlmostEqual(direction.x, 1)
                self.assertAlmostEqual(direction.y, 0)

    def test_sword_ultimate_delays_hits_until_after_travel_and_cut(self):
        sword = MovementApplication(CONFIG, demo=True, mute=True).ultimate.loadouts[0]
        timing = sword.timing
        self.assertAlmostEqual(timing.impact_start_seconds - timing.action_end_seconds, .80)
        self.assertAlmostEqual(timing.sheath_start_seconds - timing.action_end_seconds, .30)
        self.assertAlmostEqual(timing.impact_start_seconds - timing.sheath_start_seconds, .50)
        self.assertAlmostEqual(timing.impact_end_seconds - timing.impact_start_seconds, .12)
        for level, overdrive, total, count in ((1, False, 460, 5), (2, False, 840, 7), (3, False, 1320, 12),
                                                (1, True, 836, 8), (2, True, 1527, 11), (3, True, 2400, 18)):
            with self.subTest(level=level, overdrive=overdrive):
                attack = sword.attack_for(level, overdrive=overdrive)
                self.assertEqual(attack.hit_count, count)
                self.assertEqual(sum(attack.damage_at(index) for index in range(count)), total)
                cast = UltimateCast(attack, timing, Vec2(), Vec2(1, 0))
                self.assertEqual(cast.update(timing.action_end_seconds), 0)
                self.assertEqual(cast.position, Vec2(attack.travel_m, 0))
                self.assertEqual(cast.update(.79), 0)
                self.assertEqual(cast.update(.01), 1)
                self.assertEqual(cast.update(.119), count - 2)
                self.assertEqual(cast.update(.001), 1)

    def test_sword_ultimate_holds_the_extended_pose_then_sheathes_before_flash(self):
        app = MovementApplication(CONFIG, demo=True, mute=True)
        app.weapon_durations.update(sword_draw=.5, sword_sheath=.5)
        self.assertTrue(app.ultimate.start(0, EnergyAmount(450, 80), Vec2(), Vec2(-1, 0)))
        cast = app.ultimate.cast
        timing = cast.timing
        self.assertEqual(app.current_weapon_motion().name, "sword_draw")

        app.attack_resources["sword_combo_03/w"] = Mock()
        for time, source_frame in ((0, 0), (timing.action_start_seconds, 2),
                                   (timing.action_start_seconds + timing.attack_seconds / 2, 3),
                                   (timing.action_end_seconds, 4), (timing.sheath_start_seconds - .01, 4)):
            cast.elapsed_seconds = time
            motion = app.current_weapon_motion()
            self.assertEqual(motion.clip_name, "sword_combo_03/w")
            self.assertAlmostEqual(motion.elapsed_seconds, source_frame / 12)
            self.assertEqual(app.part_render_angles(motion.name), (180, 180))

        for progress in (0, .5):
            cast.elapsed_seconds = timing.sheath_start_seconds + timing.sheath_seconds * progress
            sheath = app.current_weapon_motion()
            self.assertEqual(sheath.clip_name, "sword_sheath/w")
            self.assertAlmostEqual(sheath.elapsed_seconds, progress * .5)
            self.assertEqual(app.ultimate_screen_flash_opacity(), 0)
        cast.elapsed_seconds = timing.impact_start_seconds - .001
        self.assertEqual(cast.update(.001), 1)
        self.assertEqual(app.current_weapon_motion().elapsed_seconds, .5)
        self.assertEqual(app.ultimate_screen_flash_opacity(), 1)
        self.assertFalse(cast.killed)

    def test_sword_ultimate_short_impact_delay_reserves_the_full_sheath(self):
        sword = MovementApplication(CONFIG, demo=True, mute=True).ultimate.loadouts[0]
        for seconds in (.24, .36):
            timing = replace(sword.timing, impact_delay_seconds=.08, sheath_seconds=seconds)
            self.assertAlmostEqual(timing.sheath_start_seconds, timing.action_end_seconds)
            self.assertAlmostEqual(timing.impact_start_seconds - timing.action_end_seconds, seconds)

    def test_sword_ultimate_colors_cut_rings_and_orbs_at_cast_time(self):
        hud_config = ROOT / "samples/ui_unit_test_v2"
        for overdrive in (False, True):
            with self.subTest(overdrive=overdrive):
                app = MovementApplication(CONFIG, demo=True, mute=True)
                app.hud = app.hud_type(hud_config / "ui_config.json", hud_config / "hud_sample.json")
                app.aim = Mock(return_value=(1, 0))
                x, y = app.controller.position_m
                position = (x + 40, y)
                app.sword_targets = [SwordTarget("A", Vec2(*app.projection.project(position)), 20, position_m=position)]
                app.target_hits = {"A": 0}
                app.bind_hud_world()
                app.set_energy_level(3)
                app.hud.set_energy_amount(app.hud.energy_amount.recover(100))
                expected = app.ultimate_colors[0]
                if overdrive:
                    app.hud.config.data["v2"]["style"]["overdrive_red"] = [240, 57, 50]
                    expected = "#F03932"
                    app.hud.perform("overdrive")
                self.assertTrue(app.start_ultimate())
                if overdrive:
                    app.hud.perform("overdrive")

                app.ultimate_effects = Mock()
                app.ultimate_effects.emit_hit.return_value = .25
                app.apply_ultimate_hits(app.move_ultimate(app.ultimate.cast.timing.impact_start_seconds))
                app.draw_ultimate_effects(0, 1)
                rgb = tuple(bytes.fromhex(expected[1:]))
                self.assertEqual(app.ultimate_effects.draw.call_args.kwargs["cut"][-1], rgb)
                self.assertEqual({wave.color for wave in app.hit_shockwaves.waves}, {expected})
                self.assertEqual({orb.color for orb in app.hit_shockwaves.particles}, {expected})

    def test_ultimate_hits_damage_targets_without_recovering_energy(self):
        hud_config = ROOT / "samples/ui_unit_test_v2"
        app = MovementApplication(CONFIG, demo=True, mute=True)
        app.hud = app.hud_type(hud_config / "ui_config.json", hud_config / "hud_sample.json")
        app.aim = Mock(return_value=(1, 0))
        x, y = app.controller.position_m
        position = (x + 40, y)
        app.sword_targets = [SwordTarget("A", Vec2(*app.projection.project(position)), 20, position_m=position)]
        app.target_hits = {"A": 0}
        app.bind_hud_world()
        app.set_energy_level(3)
        app.hud.set_energy_amount(replace(app.hud.energy_amount, amount=500))
        self.assertTrue(app.start_ultimate())
        health_before = app.hud.enemies["A"]["health"].current

        app.apply_ultimate_hits(app.move_ultimate(app.ultimate.cast.timing.impact_start_seconds))

        self.assertLess(app.hud.enemies["A"]["health"].current, health_before)
        self.assertEqual(app.hud.pending_recovery, [])
        self.assertEqual(app.hud.collecting_orbs, [])
        self.assertEqual(app.hud.energy_amount.amount, 500)

    def test_sword_ultimate_eases_travel_and_overdrive_expands_only_the_capsule(self):
        sword = MovementApplication(CONFIG, demo=True, mute=True).ultimate.loadouts[0]
        base = sword.attack_for(1)
        boosted = sword.attack_for(1, overdrive=True)
        self.assertEqual(boosted.travel_m, base.travel_m)
        normal_cast = UltimateCast(base, sword.timing, Vec2(), Vec2(1, 0))
        boosted_cast = UltimateCast(boosted, sword.timing, Vec2(), Vec2(1, 0))
        quarter_seconds = sword.timing.attack_seconds / 4
        for cast in (normal_cast, boosted_cast):
            cast.update(sword.timing.action_start_seconds + quarter_seconds)
            self.assertAlmostEqual(cast.position.x, 1.5625)
            for distance_m in (50, 98.4375, 100):
                cast.update(quarter_seconds)
                self.assertAlmostEqual(cast.position.x, distance_m)
        for position in (Vec2(40, 20), Vec2(140, 0)):
            self.assertFalse(normal_cast.touches_target(position, 0))
            self.assertTrue(boosted_cast.touches_target(position, 0))

    def test_sword_ultimate_flashes_follow_axis_depth_and_blackout_waits(self):
        sword, rail = MovementApplication(CONFIG, demo=True, mute=True).ultimate.loadouts
        cast = UltimateCast(sword.attack_for(1), sword.timing, Vec2(20, 40), Vec2(1, 0))
        cast.capture_hit_targets([("far", Vec2(100, 40)), ("near", Vec2(40, 40)),
                                  ("middle", Vec2(55, 20)), ("same_depth", Vec2(55, 50))])
        self.assertAlmostEqual(cast.hit_effect_delays["near"], 0)
        self.assertAlmostEqual(cast.hit_effect_delays["middle"], .09)
        self.assertAlmostEqual(cast.hit_effect_delays["same_depth"], .09)
        self.assertAlmostEqual(cast.hit_effect_delays["far"], .36)
        cast.update(sword.timing.impact_start_seconds)
        self.assertEqual(cast.take_target_hits(), [(1, "near", 0)])
        cast.update(.12)
        hits = cast.take_target_hits()
        self.assertEqual([hit for hit in hits if hit[1] == "near"], [(1, "near", i) for i in range(1, 5)])
        self.assertEqual([hit for hit in hits if hit[1] != "near"],
                         [(2, "middle", 0), (3, "same_depth", 0), (2, "middle", 1), (3, "same_depth", 1)])
        cast.update(.24)
        self.assertEqual(cast.take_target_hits()[-1], (0, "far", 0))
        cast.update(.12)
        self.assertEqual(cast.take_target_hits(), [(0, "far", i) for i in range(1, 5)])
        self.assertAlmostEqual(cast.elapsed_seconds, cast.impact_end_seconds)
        cast.hit_effect_end_seconds = cast.impact_end_seconds + .33
        self.assertEqual(cast.fade_out_start_seconds, cast.hit_effect_end_seconds)
        self.assertAlmostEqual(cast.duration_seconds, cast.fade_out_start_seconds + .12)
        cast.killed = True
        self.assertEqual(cast.fade_out_start_seconds, cast.hit_effect_end_seconds)
        self.assertAlmostEqual(cast.duration_seconds, cast.fade_out_start_seconds + .12)
        cast.hit_effect_end_seconds = cast.recovery_end_seconds + .01
        self.assertEqual(cast.fade_out_start_seconds, cast.hit_effect_end_seconds)
        rail_cast = UltimateCast(rail.attack_for(1), rail.timing, Vec2(), Vec2(1, 0))
        self.assertEqual(rail_cast.duration_seconds, rail.timing.duration_seconds)

    def test_level_and_pity_survive_relaunch_per_loadout(self):
        app = MovementApplication(CONFIG, demo=True, mute=True)
        rows = app.ultimate.loadouts
        with TemporaryDirectory() as directory:
            path = Path(directory) / "growth.json"
            system = UltimateCombat(rows, roll=lambda: 0, save_path=path)
            energy = EnergyAmount(450, 80)
            self.assertTrue(system.start(0, energy, Vec2(), Vec2(1, 0)))
            system.cast.update(3)
            result = system.settle(energy)
            self.assertEqual(result.energy, energy)
            loaded = UltimateCombat(rows, roll=lambda: 1, save_path=path)
            self.assertEqual((loaded.level(0), loaded.level(1)), (2, 1))
            self.assertTrue(loaded.start(1, energy, Vec2(), Vec2(1, 0)))
            loaded.cast.update(3)
            result = loaded.settle(energy)
            self.assertEqual(result.progress.failed_casts, 1)
            self.assertEqual(result.energy.overdrive_amount, 80)
            self.assertEqual(UltimateCombat(rows, save_path=path).progress["rail"].failed_casts, 1)

    def test_counter_requires_a_frontal_attack_and_spends_cooldown_once(self):
        app = MovementApplication(CONFIG, demo=True, mute=True)
        swap = SwapActions(app.swap_actions.settings)
        swap.swapped(0, sword_transition=True, back_weapon_equipped=False)
        hull = (Vec2(-2, -2), Vec2(2, -2), Vec2(2, 2), Vec2(-2, 2))
        swap.blade_swept(hull, "sword_sheath")
        self.assertFalse(swap.counter(Vec2(-3, 0), Vec2(1, 0)))
        self.assertTrue(swap.counter(Vec2(3, 0), Vec2(1, 0)))
        self.assertEqual((swap.cooldown, swap.counter_motion), (3, "counter_success_sheath"))
        swap.swapped(0, sword_transition=True, back_weapon_equipped=False)
        swap.blade_swept(hull, "sword_sheath")
        self.assertFalse(swap.counter(Vec2(3, 0), Vec2(1, 0)))


    def test_missiles_launch_before_the_slot_extends_then_cools_and_stows(self):
        swap = MovementApplication(CONFIG, demo=True, mute=True).swap_actions
        origin, facing = Vec2(), Vec2(1, 0)
        targets = {"enemy": Vec2(100, 0)}
        swap.swapped(0, sword_transition=True, back_weapon_equipped=True)
        self.assertEqual(swap.back.phase, 0)
        first_wave = swap.launch(origin, facing, targets.items(), energy_level=2)
        self.assertEqual(len(first_wave), 3)
        self.assertEqual((swap.back_stage, swap.back.phase, swap.missile_cooldown), ("launching", 0, 5))
        slice_seconds = MISSILE_WAVE_DELAY_SECONDS / 2
        swap.update(slice_seconds)
        self.assertFalse(swap.launch(origin, facing, targets.items(), seconds=slice_seconds))
        self.assertEqual(swap.back.phase, 0)
        swap.update(slice_seconds)
        second_wave = swap.launch(origin, facing, targets.items(), seconds=slice_seconds, overdrive=True)
        self.assertEqual(len(second_wave), 3)
        self.assertEqual(len({missile.trail_id for missile in first_wave + second_wave}), 6)
        self.assertTrue(all(missile.damage == 100 for missile in first_wave + second_wave))
        self.assertEqual((swap.back_stage, swap.back.phase), ("extending", 0))
        swap.update(.2, animation_rate=2)
        self.assertAlmostEqual(swap.back.phase, .8)
        swap.swapped(0, sword_transition=True, back_weapon_equipped=False)
        swap.update(.1)
        self.assertEqual((swap.back_stage, swap.back.phase), ("cooling", 1))
        swap.update(.55)
        self.assertEqual((swap.back_stage, swap.back.phase), ("cooling", 1))
        swap.update(.12)
        self.assertEqual(swap.back_stage, "retracting")
        self.assertGreater(swap.back.phase, 0)
        swap.update(.5)
        self.assertEqual((swap.back_stage, swap.back.phase), ("stowed", 0))
        swap.swapped(0, sword_transition=True, back_weapon_equipped=True)
        self.assertFalse(swap.launch(origin, facing, targets.items()))

    def test_missile_hit_damage_uses_energy_or_overdrive_at_launch(self):
        for level, overdrive, damage in ((1, False, 75), (2, False, 100), (3, False, 150), (1, True, 200)):
            with self.subTest(level=level, overdrive=overdrive):
                swap = MovementApplication(CONFIG, demo=True, mute=True).swap_actions
                swap.swapped(0, sword_transition=False, back_weapon_equipped=True)
                missiles = swap.launch(Vec2(), Vec2(1, 0), (("enemy", Vec2(18, 0)),),
                                       energy_level=level, overdrive=overdrive)
                self.assertEqual([missile.damage for missile in missiles], [damage] * 3)

    def test_missile_salvo_prefers_in_range_lock_and_falls_back_to_nearest(self):
        targets = {"near": Vec2(9, 0), "farther": Vec2(21, 0), "locked": Vec2(38, 0), "out": Vec2(200, 0)}
        for lock_id, expected in (("locked", ["locked"] * 3),
                                  ("out", ["near", "farther", "locked"]),
                                  (None, ["near", "farther", "locked"])):
            with self.subTest(lock=lock_id):
                swap = MovementApplication(CONFIG, demo=True, mute=True).swap_actions
                swap.swapped(0, sword_transition=False, back_weapon_equipped=True)
                args = Vec2(), Vec2(1, 0), targets.items()
                first = swap.launch(*args, locked_target_id=lock_id)
                second = swap.launch(*args, seconds=MISSILE_WAVE_DELAY_SECONDS, locked_target_id="near")
                self.assertEqual([missile.target_id for missile in first], expected)
                self.assertEqual([missile.target_id for missile in second], expected)
                if lock_id == "locked":
                    impacts = []
                    for _ in range(90):
                        hits, _ = swap.steer(1 / 60, {})
                        impacts.extend(hits)
                        if not swap.missiles:
                            break
                    self.assertEqual(len(impacts), 6)
                    for impact in impacts:
                        self.assertAlmostEqual((impact.position - targets["locked"]).length, MISSILE_CONTACT_RADIUS_M)

    def test_airborne_missiles_replace_a_lost_target_with_their_own_nearest_enemy(self):
        swap = MovementApplication(CONFIG, demo=True, mute=True).swap_actions
        targets = {"locked": Vec2(60, 0), "upper": Vec2(28, -22), "lower": Vec2(28, 22), "near_player": Vec2(-2, 0)}
        swap.swapped(0, sword_transition=False, back_weapon_equipped=True)
        upper, _, lower = swap.launch(Vec2(), Vec2(1, 0), targets.items(), locked_target_id="locked")
        swap.missiles = [upper, lower]
        swap.steer(.20, targets)
        self.assertEqual([missile.target_id for missile in swap.missiles], ["locked", "locked"])
        del targets["locked"]

        impacts, _ = swap.steer(1 / 60, targets)
        self.assertFalse(impacts)
        self.assertEqual([missile.target_id for missile in swap.missiles], ["upper", "lower"])
        self.assertTrue(all(not missile.flyby_offsets for missile in swap.missiles))
        for _ in range(60):
            hits, _ = swap.steer(1 / 60, targets)
            impacts.extend(hits)
            if not swap.missiles:
                break
        self.assertEqual(len(impacts), 2)
        for name in ("upper", "lower"):
            self.assertAlmostEqual(min((impact.position - targets[name]).length for impact in impacts),
                                   MISSILE_CONTACT_RADIUS_M)

    def test_airborne_missile_ignores_replacement_beyond_remaining_distance(self):
        swap = MovementApplication(CONFIG, demo=True, mute=True).swap_actions
        origin, facing = Vec2(), Vec2(1, 0)
        swap.swapped(0, sword_transition=False, back_weapon_equipped=True)
        missile, *_ = swap.launch(origin, facing, (("locked", Vec2(18, 0)),))
        swap.missiles = [missile]
        missile.remaining_m = 10
        swap.steer(.01, {"outside": Vec2(50, 0)})
        self.assertEqual(missile.target_id, "locked")
        self.assertEqual(missile.target_position, Vec2(18, 0))

    def test_airborne_salvo_spreads_across_nearby_enemies_that_share_the_same_nearest(self):
        swap = MovementApplication(CONFIG, demo=True, mute=True).swap_actions
        swap.swapped(0, sword_transition=False, back_weapon_equipped=True)
        launch_args = Vec2(), Vec2(1, 0), (("locked", Vec2(45, 0)),)
        first_wave = swap.launch(*launch_args)
        second_wave = swap.launch(*launch_args, seconds=MISSILE_WAVE_DELAY_SECONDS)
        targets = {"nearest": Vec2(18, 0), "middle": Vec2(24, 0), "side": Vec2(27, -8), "distant": Vec2(60, 0)}

        swap.steer(1 / 60, targets)

        self.assertEqual([missile.target_id for missile in first_wave + second_wave],
                         ["nearest", "middle", "side"] * 2)

    def test_airborne_missile_spreads_away_from_an_existing_target_assignment(self):
        swap = MovementApplication(CONFIG, demo=True, mute=True).swap_actions
        swap.swapped(0, sword_transition=False, back_weapon_equipped=True)
        first, second, _ = swap.launch(Vec2(), Vec2(1, 0), (("locked", Vec2(45, 0)),))
        first.target_id = "near"
        swap.missiles = [second, first]

        swap.steer(1 / 60, {"near": Vec2(18, 0), "side": Vec2(24, 0)})

        self.assertEqual(second.target_id, "side")
        self.assertEqual(first.target_id, "near")

    def test_empty_acquisition_runs_the_slot_cycle_without_missiles_or_cooldown(self):
        swap = MovementApplication(CONFIG, demo=True, mute=True).swap_actions
        swap.swapped(1, sword_transition=False, back_weapon_equipped=True)
        self.assertFalse(swap.launch(Vec2(), Vec2(1, 0), (("far", Vec2(200, 0)),)))
        self.assertEqual((swap.back_stage, swap.missile_cooldown), ("extending", 0))
        swap.update(2)
        self.assertEqual((swap.back_stage, swap.back.phase, swap.missiles), ("stowed", 0, []))

    def test_missile_smoke_samples_along_the_segment_in_a_slow_frame(self):
        swap = MovementApplication(CONFIG, demo=True, mute=True).swap_actions
        targets = {"enemy": Vec2(80, 15)}
        swap.swapped(0, sword_transition=True, back_weapon_equipped=True)
        missile, *_ = swap.launch(Vec2(), Vec2(1, 0), targets.items())
        swap.missiles = [missile]
        start = missile.position
        hits, samples = swap.steer(.05, targets)
        self.assertFalse(hits)
        self.assertEqual(len(samples), 6)
        self.assertTrue(all(sample.direction == missile.direction for sample in samples))
        for index, sample in enumerate(samples, 1):
            distance = (sample.position - start).length
            self.assertAlmostEqual(distance, (missile.position - start).length * (index * .0075 / .05))
            self.assertAlmostEqual(sample.age_seconds, .05 - index * .0075)
            self.assertAlmostEqual(sample.flight_seconds, index * .0075)

    def test_missile_smoke_starts_at_the_flame_tail(self):
        effects = CombatActionEffects()
        nozzle, axis = Vec2(100, 50), Vec2(-.6, .8)
        for flight_seconds in (0, .075, .3):
            outer, _ = effects.missile_flame(nozzle, axis, flight_seconds)
            effects.emit_missile_smoke(0, nozzle, axis, flight_seconds=flight_seconds)
            smoke = effects.missile_trails[0][-1].position
            tail = Vec2(*outer.position) - axis * (outer.size[0] / 2)
            self.assertAlmostEqual((smoke - tail).length, outer.size[0] * .09)
            self.assertAlmostEqual((nozzle - smoke).length, outer.size[0] * .85)

    def test_missiles_leave_visible_smoke_before_the_target_hit(self):
        for position, passes in ((Vec2(18, 0), 1), (Vec2(80, 15), 2)):
            with self.subTest(passes=passes):
                swap = MovementApplication(CONFIG, demo=True, mute=True).swap_actions
                targets = {"enemy": position}
                swap.swapped(0, sword_transition=True, back_weapon_equipped=True)
                salvo = swap.launch(Vec2(), Vec2(1, 0), targets.items())
                impacts = []
                smoke = []
                for _ in range(90):
                    hit, trail = swap.steer(1 / 60, targets)
                    for missile in salvo:
                        if missile not in swap.missiles:
                            self.assertEqual(missile.flybys_completed, passes)
                    impacts.extend(hit)
                    smoke.extend(trail)
                    if not swap.missiles:
                        break
                self.assertEqual(len(impacts), 3)
                for impact in impacts:
                    self.assertAlmostEqual((impact.position - position).length, MISSILE_CONTACT_RADIUS_M)
                self.assertGreater(len(smoke), 3)
                self.assertFalse(swap.missiles)

    def test_missile_keeps_launch_heading_before_steering(self):
        swap = MovementApplication(CONFIG, demo=True, mute=True).swap_actions
        targets = {"enemy": Vec2(23, 24)}
        swap.swapped(0, sword_transition=False, back_weapon_equipped=True)
        _, missile, _ = swap.launch(Vec2(), Vec2(1, 0), targets.items())
        heading = missile.direction
        for _ in range(8):
            swap.steer(MISSILE_BOOST_SECONDS / 8, targets)
        self.assertEqual(missile.direction, heading)
        hits, _ = swap.steer(.025, targets)
        self.assertFalse(hits)
        self.assertGreater(missile.direction.y, heading.y)

    def test_missile_blast_applies_three_hits_to_each_target_inside_csv_radius(self):
        with TemporaryDirectory() as directory:
            csv_path = Path(directory) / "balance.csv"
            csv_path.write_text("key,value,description\nmissile.blast_radius_m,9,반경\n", encoding="utf-8")
            overrides = load_combat_balance_csv(csv_path)
        app = MovementApplication(CONFIG, demo=True, mute=True, balance_overrides=overrides)
        center = Vec2(14, 0)
        positions = {"direct": (14, 0), "edge": (14, 9), "outside": (14, 9.01)}
        app.sword_targets = [SwordTarget(name, Vec2(), 1, position_m=point)
                             for name, point in positions.items()]
        app.hud = Mock(enemies={name: {"health": Mock(current=100)} for name in positions})
        app.swap_actions.pending_missile = True
        app.swap_actions.steer = Mock(side_effect=[([MissileImpact(center, .01, 75)], []), ([], []), ([], []), ([], [])])
        app.swap_actions.launch = Mock(return_value=())
        app.apply_action_hit = Mock()
        app.apply_break_impact = Mock()
        self.assertIsNotNone(app.update_back_weapon(1 / 60))
        self.assertIsNone(app.update_back_weapon(.03))
        self.assertIsNotNone(app.update_back_weapon(.03))
        self.assertIsNotNone(app.update_back_weapon(.07))
        self.assertEqual([call.args for call in app.apply_action_hit.call_args_list],
                         [("direct", 75), ("edge", 75)] * 3)
        self.assertEqual([call.args[0] for call in app.apply_break_impact.call_args_list], ["direct", "edge"] * 3)
        self.assertFalse(app.swap_actions.blast_hits)
        blast, = app.action_effects.missile_blasts
        self.assertEqual(blast.radius_pixels, 9 * app.projection.pixels_per_meter)
        self.assertEqual(blast.age_seconds, .01)

    def test_missile_explosion_clears_from_center_with_broader_dust(self):
        for layer in (DUST, FIRE):
            first_scale, first_hole, _ = layer.sample(0)
            expanded, hole, opacity = layer.sample(layer.lifetime_seconds * .55)
            self.assertEqual(first_hole, 0)
            self.assertGreater(expanded, first_scale)
            self.assertGreater(hole, 0)
            self.assertGreater(opacity, 0)
            self.assertEqual(layer.sample(layer.lifetime_seconds)[1:], (1, 0))
        self.assertGreater(DUST.sample(.2)[0], FIRE.sample(.2)[0])


if __name__ == "__main__":
    unittest.main()
