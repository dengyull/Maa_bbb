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
