"""用虚拟时钟和模拟控制器验证乐土连招，不连接游戏。"""
import threading
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, call, patch

import numpy as np

from agent.custom.action.Role import CharacterCombat as combat
from agent.custom.utils.CoralieDragonVision import DragonHud


def job(ok=True):
    return NS(wait=lambda: NS(succeeded=ok))


class RotationTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.stop = threading.Event()
        self.controller = Mock()
        self.inputs = []
        self.desktop = True
        self.profile = {"requires_signet": "起始", "opening": [], "cycle": ["attack"],
                        "interval_ms": 100, "support_interval_s": 30}
        self.params = {"floor": 1, "character": "测试", "variant": "默认", "confirmed_signet": "起始"}
        self.args = NS(task_detail=NS(task_id=1), custom_action_param=self.params)
        self.ctx = NS(tasker=NS(stopping=False, controller=self.controller),
                      get_node_data=self.node, run_action=Mock(side_effect=self.act))
        self.engine = combat.CharacterCombat(self.stop)
        self.engine._battle_frame = Mock(return_value="hud")
        self.keys = {"branch": 75, "weapon": 69, "ultimate": 81}
        self.clock = NS(monotonic=lambda: self.now, sleep=self.advance)
        for name in ("post_key_down", "post_key_up", "post_touch_down", "post_touch_up"):
            getattr(self.controller, name).side_effect = self.record(name)
        for change in (
            patch.object(combat, "time", self.clock),
            patch.dict(combat.CHARACTER_PROFILES, {"测试": {"variants": {"默认": self.profile}}}),
            patch.dict(combat.MUMU_TOUCH_ACTIONS, attack=[101, 211], weapon=[102, 212], ultimate=[103, 213]),
        ):
            change.start()
            self.addCleanup(change.stop)

    def advance(self, seconds):
        self.now += seconds

    def record(self, name):
        def send(*args):
            self.inputs.append((name, args, round(1000 * self.now)))
            return job()
        return send

    def node(self, name):
        if name == "按下攻击_action":
            return {"action": "KeyDown", "key": 75}
        if not self.desktop:
            return None
        action = name.removeprefix("角色战斗-按键-")
        if action == "branch":
            return {"action": "LongPressKey", "key": self.keys[action], "duration": 520}
        return {"action": {"type": "ClickKey", "param": {"key": self.keys.get(action, 0)}}}

    def act(self, node, pipeline_override=None):
        self.inputs.append((node.removeprefix("角色战斗-按键-"), (), round(1000 * self.now)))
        return NS(success=True)

    def run_cycle(self):
        return self.engine.run(self.ctx, self.args)

    def peregrine(self, *frames, capacity=168, layout=True):
        self.keys.update(weapon=85, ultimate=73, attack=74, branch=74, dodge=75 if layout else 160)
        self.params.update(character="一客逍游", variant="elysian_peregrinesword",
                           confirmed_signet="逸兴", sp_capacity=capacity)
        self.ctx.run_recognition = Mock(return_value=NS(hit=False))
        key = (1, self.params["character"], self.params["variant"])
        self.engine.support_at[key] = self.engine.signet_check_at[key] = self.now
        sequence = iter(frames)
        self.engine._battle_frame.side_effect = lambda _: next(sequence, None)
        self.engine.peregrine_trace = Mock()
        with patch.object(combat, "peregrine_hud", side_effect=lambda image: image):
            self.assertTrue(self.run_cycle())
        return [name for name, _, _ in self.inputs]

    @staticmethod
    def sword(hp=.9, sp=.5, **icons):
        flags = dict(weapon=False, dodge=False, dodge_ready=False, ultimate=False, attack=False,
                     sword_stacks=None)
        flags.update(icons)
        return NS(hp=hp, sp=sp, **flags)

    def test_peregrine_dodge_refreshes_dark_weapon_then_reads_again(self):
        weapon = self.sword(weapon=True, dodge=True)
        dark = self.sword(dodge=True)
        self.assertEqual(self.peregrine(weapon, dark, dark, weapon), ["weapon", "dodge", "weapon"])

    def test_peregrine_incoming_damage_changes_defensive_priority(self):
        a = self.sword(hp=.86)
        b = self.sword(hp=.71, weapon=True, dodge=True)
        self.assertEqual(self.peregrine(a, b, b), ["dodge", "weapon"])

    def test_peregrine_uses_fresh_capacity_and_icon(self):
        low = self.sword(hp=.25, sp=.53, ultimate=True)
        ready = self.sword(hp=.25, sp=.55, ultimate=True)
        spent = self.sword(hp=.21, sp=.02)
        self.assertEqual(self.peregrine(low, self.sword(sp=1), ready, spent), ["ultimate"])
        self.assertEqual(self.engine.peregrine_trace.call_args_list[-1].args[0], "sp_drop")
        self.params["floor"] += 1
        self.inputs.clear()
        self.assertEqual(self.peregrine(ready, capacity=None), [])

    def test_peregrine_healthy_waits_until_high_energy(self):
        ready = self.sword(sp=1., ultimate=True)
        weapon = self.sword(sp=.65, ultimate=True, weapon=True)
        self.assertEqual(self.peregrine(weapon, *([ready] * 5), None), ["weapon", "ultimate"])
        self.assertEqual(self.engine.peregrine_trace.call_args_list[-1].args[0], "lost_hud")

    def test_peregrine_cast_once_when_dark_twice_and_does_not_borrow_old_frame(self):
        ready = self.sword(hp=.32, sp=1., ultimate=True)
        dark = self.sword(hp=.32, sp=1.)
        self.assertEqual(self.peregrine(ready, dark, dark), ["ultimate"])
        self.assertEqual(self.engine.peregrine_trace.call_args_list[-1].args[0], "dimmed")

    def test_peregrine_only_retries_once_without_consumption(self):
        lit = self.sword(hp=.33, sp=1., ultimate=True)
        self.assertEqual(self.peregrine(*([lit] * 9)), ["ultimate", "ultimate"])
        self.assertEqual(self.engine.peregrine_trace.call_args_list[-1].args[0], "unconfirmed")

    def test_peregrine_does_not_repeat_dodge_when_weapon_unavailable(self):
        danger = self.sword(hp=.20, dodge=True, dodge_ready=True)
        self.assertEqual(self.peregrine(*([danger] * 4)), ["dodge"])

    def test_peregrine_four_stacks_beat_full_sp_and_dodge(self):
        full = self.sword(hp=.17, sp=1., sword_stacks=4, attack=True, dodge=True, ultimate=True)
        spent = self.sword(hp=.17, sp=1., sword_stacks=0, weapon=True)
        self.assertEqual(self.peregrine(full, full, full, spent, spent),
                         ["post_key_down", "post_key_up", "weapon"])
        self.assertEqual(self.inputs[0][1], (74,))
        self.assertEqual(self.inputs[1][1], (74,))
        self.assertGreaterEqual(self.inputs[1][2], 400)
        self.assertLess(self.inputs[1][2], 1150)
        self.assertFalse(self.engine.pending_up)

    def test_peregrine_branch_does_not_require_sp_but_needs_four_lit_stacks_and_j(self):
        for n in (None, 0, 1, 2, 3):
            self.assertEqual(self.peregrine(self.sword(sp=1., sword_stacks=n, attack=True)), [])
        self.assertEqual(self.peregrine(self.sword(sp=1., sword_stacks=4)), [])
        full = self.sword(sp=.1, sword_stacks=4, attack=True)
        self.assertEqual(self.peregrine(full, None), ["post_key_down", "post_key_up"])
        self.assertFalse(self.engine.pending_up)

    def test_peregrine_maximum_hold_and_no_immediate_repeat(self):
        full = self.sword(sword_stacks=4, attack=True)
        self.assertEqual(self.peregrine(*([full] * 11)), ["post_key_down", "post_key_up"])
        self.assertEqual(self.inputs[-1][2] - self.inputs[0][2], 1150)

    def test_peregrine_no_second_ultimate_when_stacks_fill(self):
        ready = self.sword(hp=.2, sp=1., ultimate=True, sword_stacks=3)
        full = self.sword(hp=.2, sp=1., ultimate=True, sword_stacks=4, attack=True)
        self.assertEqual(self.peregrine(ready, ready, full), ["ultimate"])

    def test_peregrine_stops_before_input_on_refresh_gate(self):
        lit = self.sword(hp=.12, sp=1., ultimate=True, dodge=True)
        with patch.object(self.engine, "_refresh_gate", return_value=True):
            self.assertEqual(self.peregrine(lit), [])

    def test_peregrine_recovery_dodge_after_weapon_stays_dark(self):
        recovery = self.sword(attack=True, dodge=True)
        self.assertEqual(self.peregrine(recovery, recovery, recovery), ["dodge"])

    def test_peregrine_other_keyboard_layout_uses_configured_fallback(self):
        self.assertEqual(self.peregrine(*([self.sword()] * 9), layout=False),
                         ["weapon", "dodge", "weapon", "dodge", "weapon", "weapon"])

    def helia(self, *frames, off_layout=False, frame_delay=0):
        self.keys.update(weapon=85, ultimate=73, attack=74, branch=75 if off_layout else 74)
        self.params.update(character="位面武器·失序时空", variant="elysian_heliareborn", confirmed_signet="白矢")
        self.ctx.run_recognition = Mock(return_value=NS(hit=False))
        key = (1, self.params["character"], self.params["variant"])
        self.engine.support_at[key] = self.engine.signet_check_at[key] = self.now
        sequence = iter(frames)

        def capture(_):
            self.advance(frame_delay)
            return next(sequence, frames[-1])

        self.engine._battle_frame.side_effect = capture
        self.engine.helia_trace = Mock()
        with patch.object(combat, "helia_hud", side_effect=lambda image: image):
            return self.run_cycle()

    def test_helia_low_health_cast_then_hold_on_sp_drop(self):
        low = NS(hp=.28, sp=.48, ready=True)
        spent = NS(hp=.23, sp=.23, ready=False)
        self.assertTrue(self.helia(low, low, low, low, spent))
        self.assertEqual([i[0] for i in self.inputs], ["weapon"] * 3 + [
            "ultimate", "post_key_down", "post_key_up"])
        self.assertEqual(self.inputs[3][2] - self.inputs[2][2], 220)
        self.assertEqual(self.inputs[4][2] - self.inputs[3][2], 480)
        self.assertEqual(self.inputs[-1][1], (74,))
        self.assertEqual(self.inputs[-1][2] - self.inputs[-2][2], 1300)
        self.assertFalse(self.engine.pending_up)

    def test_helia_healthy_spillover_ult_without_heal(self):
        high = NS(hp=.92, sp=.95, ready=True)
        self.assertTrue(self.helia(high, high, high, high, high, NS(hp=.92, sp=.6, ready=False)))
        self.assertEqual([i[0] for i in self.inputs], ["weapon"] * 3 + ["ultimate"])
        self.assertEqual(self.inputs[3][2] - self.inputs[2][2], 550)

    def test_helia_checks_controls_again_at_end_of_weapon_animation(self):
        high = NS(hp=.92, sp=1., ready=True)
        for frame in (None, NS(hp=.92, sp=.76, ready=True), NS(hp=.92, sp=1., ready=False)):
            with self.subTest(frame=frame):
                self.params["floor"] += 1
                self.inputs.clear()
                self.assertTrue(self.helia(high, high, high, high, frame))
                self.assertEqual([i[0] for i in self.inputs], ["weapon"] * 3)
                self.assertEqual(self.engine.helia_weapons, 3)

    def test_helia_recharged_before_retry_counts_spent_from_second_press(self):
        # 第 12 层首按后仍在回能。补按后即使高于首按前的能量，也应立即接回血。
        first = NS(hp=.5417, sp=.5771, ready=True)
        retry = NS(hp=.5833, sp=.7375, ready=True)
        spent = NS(hp=.5208, sp=.5917, ready=True)
        self.assertTrue(self.helia(first, first, first, first, retry, retry, spent))
        self.assertEqual([i[0] for i in self.inputs], ["weapon"] * 3 + [
            "ultimate", "ultimate", "post_key_down", "post_key_up"])
        self.assertEqual(self.inputs[5][2] - self.inputs[4][2], 480)
        self.engine.helia_trace.assert_any_call("sp_drop", spent)
        self.assertFalse(self.engine.pending_up)

    def test_helia_healthy_retry_keeps_interval_and_checks_second_sp_drop(self):
        # 第 15 层：首按前 93.75%，补按前 100%，补按后 85.83%。
        first = NS(hp=.7292, sp=.9375, ready=True)
        retry = NS(hp=.7292, sp=1., ready=True)
        spent = NS(hp=.8104, sp=.8583, ready=True)
        self.assertTrue(self.helia(first, first, first, first, first, retry, retry, spent, frame_delay=.18))
        self.assertEqual([i[0] for i in self.inputs], ["weapon"] * 3 + ["ultimate"] * 2)
        self.assertEqual(self.inputs[3][2] - self.inputs[2][2], 730)
        self.assertEqual(self.inputs[4][2] - self.inputs[3][2], 940)
        self.engine.helia_trace.assert_any_call("sp_drop", spent)

    def test_helia_late_sp_drop_does_not_repeat_ultimate(self):
        low = NS(hp=.31, sp=1., ready=True)
        spent = NS(hp=.35, sp=.84, ready=True)
        self.assertTrue(self.helia(low, low, low, low, low, spent))
        self.assertEqual([i[0] for i in self.inputs], ["weapon"] * 3 + [
            "ultimate", "post_key_down", "post_key_up"])

    def test_helia_late_return_of_bright_hud_does_not_retry(self):
        low = NS(hp=.31, sp=1., ready=True)
        self.assertTrue(self.helia(low, low, low, low, *([None] * 7), low, low))
        self.assertEqual([i[0] for i in self.inputs], ["weapon"] * 3 + ["ultimate"])
        self.engine.helia_trace.assert_any_call("unconfirmed", low)

    def test_helia_stop_after_confirmed_retry_releases_attack(self):
        low = NS(hp=.43, sp=1., ready=True)
        spent = NS(hp=.45, sp=.84, ready=True)

        def stop_on_press(_):
            self.stop.set()
            return job()

        self.controller.post_key_down.side_effect = stop_on_press
        self.assertFalse(self.helia(low, low, low, low, low, low, spent))
        self.controller.post_key_down.assert_called_once_with(74)
        self.controller.post_key_up.assert_called_once_with(74)
        self.assertFalse(self.engine.pending_up)

    def test_helia_conserve_or_wait_on_dim_icon(self):
        for hp, sp, ready in ((.80, .63, True), (.15, .08, True), (.15, 1., False)):
            with self.subTest(hp=hp, sp=sp, ready=ready):
                self.inputs.clear()
                self.assertTrue(self.helia(NS(hp=hp, sp=sp, ready=ready)))
                self.assertEqual([i[0] for i in self.inputs], ["weapon"] * 3)

    def test_helia_armed_after_weapons_reacts_to_incoming_damage(self):
        self.assertTrue(self.helia(NS(hp=.82, sp=.72, ready=True)))
        low = NS(hp=.39, sp=.72, ready=True)
        dark = NS(hp=.39, sp=.72, ready=False)
        self.assertTrue(self.helia(low, dark, dark, NS(hp=.91, sp=.72, ready=False)))
        self.assertEqual([i[0] for i in self.inputs], ["weapon"] * 3 + [
            "ultimate", "post_key_down", "post_key_up"])
        self.assertLess(self.inputs[-1][2] - self.inputs[-2][2], 1300)

    def test_helia_retry_once_and_never_chain_on_unchanged_hud(self):
        self.assertTrue(self.helia(NS(hp=.21, sp=1., ready=True)))
        self.assertEqual([i[0] for i in self.inputs], ["weapon"] * 3 + ["ultimate"] * 2)
        self.assertFalse(self.engine.pending_up)

    def test_helia_no_input_after_hud_loss_and_no_borrowing_previous_floor(self):
        low = NS(hp=.28, sp=1., ready=True)
        self.assertTrue(self.helia(low, low, low, None))
        self.params["floor"] = 2
        self.assertTrue(self.helia(low, low, low, low, None))
        self.assertEqual([i[0] for i in self.inputs], ["weapon"] * 6 + ["ultimate"])

    def test_helia_hold_released_when_battle_ends(self):
        low = NS(hp=.22, sp=1., ready=True)
        self.assertTrue(self.helia(low, low, low, low, NS(hp=.22, sp=.5, ready=False), None))
        self.controller.post_key_up.assert_called_once_with(74)
        self.assertLess(self.inputs[-1][2] - self.inputs[-2][2], 1300)

    def test_helia_never_holds_alternate_binding(self):
        self.assertTrue(self.helia(NS(hp=.07, sp=1., ready=True), off_layout=True))
        self.assertEqual([i[0] for i in self.inputs], ["weapon"] * 3)

    def mei(self, *lights, weapon=True):
        self.keys.update(weapon=85, ultimate=73, attack=74)
        self.params.update(character="镇×偃月叩晓", variant="elysian_mei", confirmed_signet="悬光")
        self.ctx.run_recognition = Mock(return_value=NS(hit=False))
        key = (1, self.params["character"], self.params["variant"])
        self.engine.support_at[key] = self.engine.signet_check_at[key] = 0
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        frame[630:670, 1180:1220] = 255
        if weapon:
            frame[560:600, 1100:1140] = 255
        self.engine._battle_frame.side_effect = [frame] * ((5 if weapon else 4) + len(lights)) + [None]
        with patch.object(combat, "keyboard_ultimate_ready", side_effect=lights):
            self.assertTrue(self.run_cycle())
        return [name for name, _, _ in self.inputs]

    def test_mei_four_attacks_then_check_both_blades(self):
        self.assertEqual(self.mei(True, True), ["weapon"] + ["attack"] * 4 + ["ultimate"] * 2)

    def test_mei_continues_attacking_until_each_blade_lights(self):
        self.assertEqual(self.mei(False, True, False, True, weapon=False),
                         ["attack"] * 5 + ["ultimate", "attack", "ultimate"])

    def test_mei_no_second_blade_when_hud_is_gone(self):
        self.assertEqual(self.mei(True), ["weapon"] + ["attack"] * 4 + ["ultimate"])

    def dragon(self, *frames):
        self.keys.update(weapon=85, ultimate=73)
        self.params.update(character="逆命魔龙·降临！", variant="elysian_coraliedragon", confirmed_signet="狩焰")
        self.ctx.run_recognition = Mock(return_value=NS(hit=False))
        sequence = iter(frames)
        self.engine._battle_frame.side_effect = lambda _, confirm_hold=None: next(sequence, None)
        self.engine.support_at[(1, self.params["character"], self.params["variant"])] = 0
        self.engine.signet_check_at[(1, self.params["character"], self.params["variant"])] = 0
        with patch.object(combat, "read_dragon_hud", side_effect=lambda image: image):
            return self.run_cycle()

    def test_dragon_builds_to_three_then_waits_for_prompt_through_animation(self):
        self.assertTrue(self.dragon(
            DragonHud(1, False, False, True), DragonHud(2, False, False, False),
            DragonHud(2, False, False, True), DragonHud(3, True, False, True),
            None, DragonHud(None, False, False, False), DragonHud(3, False, True, False),
            DragonHud(2, False, True, False), DragonHud(1, False, True, False),
            DragonHud(0, False, False, True), DragonHud(0, False, False, True)))
        self.assertEqual([a[0] for a in self.inputs],
                         ["weapon", "weapon", "ultimate", "post_key_down", "post_key_up"])
        self.assertEqual(self.inputs[-2][1], (73,))
        self.assertLess(self.inputs[-1][-1] - self.inputs[-2][-1], 1000)
        self.assertFalse(self.engine.pending_up)

    def test_dragon_never_guesses_ultimate_from_one_signal_or_uses_a_blind_hold(self):
        self.assertTrue(self.dragon(
            DragonHud(1, True, False, False), DragonHud(None, True, False, False),
            DragonHud(3, False, False, False), DragonHud(3, True, False, False)))
        self.assertEqual([a[0] for a in self.inputs], ["ultimate"])

    def test_dragon_retries_bright_ultimate_once_with_a_delay(self):
        self.assertTrue(self.dragon(*([DragonHud(3, True, False, True)] * 80)))
        self.assertEqual([a[0] for a in self.inputs], ["ultimate", "ultimate"])
        self.assertGreaterEqual(self.inputs[1][-1] - self.inputs[0][-1], 1300)

    def test_dragon_releases_on_stop_during_prompt(self):
        def stop_on_press(*codes):
            self.stop.set()
            return job()
        self.controller.post_key_down.side_effect = stop_on_press
        self.assertFalse(self.dragon(DragonHud(2, False, True, False)))
        self.controller.post_key_up.assert_called_once_with(73)
        self.assertFalse(self.engine.pending_up)

    def test_dragon_does_not_press_on_gate_screen(self):
        with patch.object(self.engine, "_refresh_gate", return_value=True):
            self.assertTrue(self.dragon(DragonHud(3, True, False, True)))
        self.assertEqual(self.inputs, [])

    def test_dragon_caps_stuck_prompt_and_releases_on_lost_hud(self):
        hold = DragonHud(1, False, True, False)
        self.assertTrue(self.dragon(*([hold] * 100)))
        self.assertEqual([a[0] for a in self.inputs], ["post_key_down", "post_key_up"])
        self.assertLessEqual(self.now, combat.DRAGON_HOLD_LIMIT_S + .01)
        self.inputs.clear()
        self.assertTrue(self.dragon(hold, None))
        self.assertEqual(self.inputs[-1][:2], ("post_key_up", (73,)))

    def test_dragon_only_recovers_one_battle_hud_miss_during_confirmed_hold(self):
        # 第 12 层，战斗模板与生命 OCR 同时漏检。保留真实的战斗、禁用和刷新门检查。
        self.keys.update(weapon=85, ultimate=73)
        self.params.update(character="逆命魔龙·降临！", variant="elysian_coraliedragon", confirmed_signet="狩焰")
        hold = DragonHud(2, False, True, False)
        no_prompt = DragonHud(None, False, False, False)

        def recognize(name, image):
            return NS(hit={"战斗逻辑-战斗中": image in ("hold", "gone"),
                           "角色战斗-战后禁用": image == "disabled",
                           "乐土自动-刷新门": image == "gate"}.get(name, False))

        self.ctx.run_recognition = recognize
        for frames, release_ms in (
                (["miss"], None), (["gone", "miss"], None),
                (["hold", "hold", "miss", "hold", "gone", "gone"], 450),
                (["hold", "miss", "miss"], 180), (["hold", "miss", "hold", "miss"], 270),
                (["hold", "gone", "miss"], 180), (["hold", "weak"], 90),
                (["hold", "disabled"], 90), (["hold", "gate"], 90), (["hold", None], 90)):
            with self.subTest(frames=frames):
                self.now = 0
                self.inputs.clear()
                self.engine = combat.CharacterCombat(self.stop)
                self.engine.support_at[(1, self.params["character"], self.params["variant"])] = 0
                self.engine.signet_check_at[(1, self.params["character"], self.params["variant"])] = 0
                sequence = iter(frames)
                self.controller.post_screencap.return_value = NS(wait=lambda: NS(get=lambda: next(sequence)))
                with patch.object(combat, "read_dragon_hud",
                                  side_effect=lambda image: no_prompt if image in ("gone", "weak") else hold):
                    self.assertEqual(self.run_cycle(), frames[-1] is not None)
                expected = [] if release_ms is None else [
                    ("post_key_down", (73,), 0), ("post_key_up", (73,), release_ms)]
                self.assertEqual(self.inputs, expected)
                self.assertFalse(self.engine.pending_up)

    def test_desktop_duration_and_per_action_delay(self):
        self.profile.update(cycle=["branch", "hold_weapon", "hold_ultimate", "attack"],
                            branch_hold_ms=310, hold_weapon_ms=420, hold_ultimate_ms=530,
                            action_delay_ms={"branch": 10, "hold_ultimate": 0})
        self.assertTrue(self.run_cycle())
        self.assertEqual(self.inputs, [
            ("post_key_down", (75,), 0), ("post_key_up", (75,), 310),
            ("post_key_down", (69,), 320), ("post_key_up", (69,), 740),
            ("post_key_down", (81,), 840), ("post_key_up", (81,), 1370),
            ("attack", (), 1370),
        ])
        self.assertAlmostEqual(self.now, 1.47)

    def test_android_uses_actual_button_coordinates_and_releases_contact_zero(self):
        self.desktop = False
        self.profile.update(cycle=["branch", "hold_weapon", "hold_ultimate"], interval_ms=0,
                            branch_hold_ms=80, hold_weapon_ms=160, hold_ultimate_ms=340)
        self.assertTrue(self.run_cycle())
        self.assertEqual(self.inputs, [
            ("post_touch_down", (101, 211), 0), ("post_touch_up", (0,), 80),
            ("post_touch_down", (102, 212), 80), ("post_touch_up", (0,), 240),
            ("post_touch_down", (103, 213), 240), ("post_touch_up", (0,), 580),
        ])

    def test_stop_during_hold_releases_without_next_action(self):
        self.profile.update(cycle=["hold_weapon", "attack"], hold_weapon_ms=5000)
        for desktop in (True, False):
            self.inputs.clear()
            self.stop.clear()
            self.desktop = desktop
            self.args.task_detail.task_id += 1
            self.clock.sleep = lambda _: self.stop.set()
            self.assertFalse(self.run_cycle())
            self.assertEqual(len(self.inputs), 2)
            self.assertEqual(self.inputs[-1][:2], ("post_key_up", (69,)) if desktop
                             else ("post_touch_up", (0,)))
            self.assertFalse(self.engine.pending_up)

    def test_down_exception_releases_all_attempted_keys_and_retries_failed_up(self):
        self.keys["ultimate"] = [16, 81]
        self.profile["cycle"] = ["hold_ultimate"]
        self.controller.post_key_down.side_effect = [job(), RuntimeError("回执丢失")]
        self.controller.post_key_up.side_effect = [job(False), job(), job()]
        self.assertFalse(self.run_cycle())
        self.assertEqual(self.controller.post_key_up.call_args_list, [call(81), call(16), call(81)])
        self.assertFalse(self.engine.pending_up)

    def test_preempted_entry_resumes_then_runs_once_per_floor_and_task(self):
        self.profile.update(entry=["weapon", "jump"], action_delay_ms={"weapon": 600})
        self.engine._battle_frame.side_effect = ["hud", None]
        self.assertTrue(self.run_cycle())
        self.engine._battle_frame.side_effect = None
        for task, floor in [(1, "1"), (1, 1), (1, 2), (1, 1), (2, 1)]:
            self.args.task_detail.task_id = task
            self.params["floor"] = floor
            self.assertTrue(self.run_cycle())
        self.assertEqual([a for a, _, _ in self.inputs], [
            "weapon", "jump", "attack", "attack", "weapon", "jump", "attack", "attack",
            "weapon", "jump", "attack",
        ])

    def test_entry_before_sustained_attack(self):
        self.profile.update(entry=["weapon"], hold_attack=True)
        self.assertTrue(self.run_cycle())
        self.assertTrue(self.run_cycle())
        self.params["floor"] += 1
        self.assertTrue(self.run_cycle())
        self.assertTrue(self.engine.release(self.ctx))
        self.assertEqual([a for a, _, _ in self.inputs], [
            "weapon", "按下攻击_action", "松开攻击_action",
            "weapon", "按下攻击_action", "松开攻击_action",
        ])

    def test_signet_override_uses_exact_name_and_configuration_order(self):
        self.profile["cycle_by_signet"] = {"强化": ["weapon"], "补强": ["jump"]}
        for learned in ([], ["强化版"], ["补强"], ["补强", "强化"]):
            self.params["acquired"] = learned
            self.assertTrue(self.run_cycle())
        self.assertEqual([a for a, _, _ in self.inputs], ["attack", "attack", "jump", "weapon"])
        self.assertEqual(self.profile["cycle"], ["attack"])

    def test_inline_star_ring_cooldown_respects_position_and_failed_attempt(self):
        self.profile.update(cycle=["attack", "star_ring", "star_ring"], star_ring=True,
                            star_ring_interval_s=8)
        self.ctx.run_action.side_effect = [NS(success=True), NS(success=False)]
        self.assertFalse(self.run_cycle())
        self.assertFalse(self.engine.star_ring_at)
        self.ctx.run_action.side_effect = self.act
        self.assertTrue(self.run_cycle())
        self.assertTrue(self.run_cycle())
        self.advance(8)
        self.assertTrue(self.run_cycle())
        self.assertEqual([a for a, _, _ in self.inputs], ["attack", "star_ring", "attack",
                                                          "attack", "star_ring"])


if __name__ == "__main__":
    unittest.main()
