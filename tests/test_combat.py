"""离线验证战斗输入和中止逻辑，不加载 Maa 原生库，不连接游戏。"""
import sys
import threading
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image, ImageDraw

with patch.dict(sys.modules, {
    "maa.custom_action": NS(CustomAction=object),
    "maa.context": NS(Context=object),
    "maa.define": NS(OCRResult=NS),
}):
    from agent.custom.action.Role import CharacterCombat as role
    from agent.custom.utils import BattleCore as core


def args(character="真我·人之律者", variant="elysian_cjcn", signet="初念", task=1):
    return NS(task_detail=NS(task_id=task), custom_action_param={
        "character": character, "variant": variant, "confirmed_signet": signet,
    })


class Context:
    def __init__(self):
        self.tasker = NS(stopping=False, controller=self)
        self.desktop = True
        self.frames = ["active"]
        self.actions = []
        self.fail = None
        self.clock = 0.0
        self.key = 74
        self.support_key = 70

    def sleep(self, seconds):
        self.clock += seconds

    def post_screencap(self):
        frame = self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]
        return NS(wait=lambda: NS(get=lambda: frame))

    def get_node_data(self, name):
        if name == "按下攻击_action":
            if self.desktop:
                return {"action": {"type": "KeyDown", "param": {"key": self.key}}}
            return {"action": "TouchDown"}
        if self.desktop and name == "角色战斗-按键-elysian_support":
            return {"action": {"type": "ClickKey", "param": {"key": self.support_key}}}
        if self.desktop and name.startswith(("桌面-", "角色战斗-按键-")):
            return {"action": "ClickKey"}

    def run_recognition(self, name, image, pipeline_override=None):
        hit = {
            "战斗逻辑-战斗中": image == "active",
            "角色战斗-生命HUD": image in ("active", "disabled", "hp"),
            "角色战斗-战后禁用": image == "disabled",
        }
        return NS(hit=hit.get(name, False))

    def run_action(self, name, pipeline_override=None):
        params = (pipeline_override or {}).get(name, {}).get("action", {}).get("param")
        self.actions.append((name, params))
        return NS(success=name != self.fail)


class CombatTests(unittest.TestCase):
    def test_support_readings_on_desktop(self):
        for reading in ("600/600", "600/G00", "G00/600", "6004600", "6007600", "1000／1000"):
            self.assertTrue(role.support_charged(reading), reading)
        for reading in ("0/600", "00/00", "3604600", "480/600", "G0O/AGOO", "600", "1600/600"):
            self.assertFalse(role.support_charged(reading), reading)

    def setUp(self):
        self.ctx = Context()
        self.stop = threading.Event()
        self.engine = role.CharacterCombat(self.stop)
        clock = NS(monotonic=lambda: self.ctx.clock, sleep=self.ctx.sleep)
        for module in (role, core):
            mock = patch.object(module, "time", clock)
            mock.start()
            self.addCleanup(mock.stop)
        self.core = core.CombatActions.__new__(core.CombatActions)
        self.core.context = self.ctx

    def test_no_attack_before_confirming_hud(self):
        for status in ("disabled", "menu", None):
            self.ctx.frames = [status]
            self.engine.run(self.ctx, args())
            self.assertEqual(self.ctx.actions, [])
            self.assertFalse(self.engine.recent_actions)

    def test_peregrinesword_requires_yixing_then_weaves_weapon_and_dodge(self):
        params = args("一客逍游", "elysian_peregrinesword", "乘风")
        self.assertFalse(self.engine.run(self.ctx, params))
        self.assertFalse(self.ctx.actions)
        params.custom_action_param["confirmed_signet"] = "逸兴"
        self.assertTrue(self.engine.run(self.ctx, params))
        self.assertTrue(self.engine.run(self.ctx, params))
        rotation = ["weapon", "dodge", "weapon", "dodge", "weapon", "weapon"]
        self.assertEqual([node.removeprefix("角色战斗-按键-") for node, _ in self.ctx.actions],
                         ["support_1", "support_2"] + rotation * 2)
        self.assertEqual(self.engine.recent_actions.maxlen, 10)
        self.assertEqual(list(self.engine.recent_actions), (rotation * 2)[-10:])

    def test_peregrinesword_stops_mid_cycle_when_reward_page_appears(self):
        params = args("一客逍游", "elysian_peregrinesword", "逸兴")
        self.ctx.frames = ["active", "active", "disabled"]
        self.assertTrue(self.engine.run(self.ctx, params))
        self.assertEqual([node.removeprefix("角色战斗-按键-") for node, _ in self.ctx.actions],
                         ["support_1", "support_2", "weapon", "dodge", "weapon"])

    def test_bianli_uses_weapon_and_spaces_desktop_ultimates(self):
        params = args("时序之律者", "elysian_bianli", "遍历")
        node = self.ctx.get_node_data
        keys = {"角色战斗-按键-weapon": 85, "角色战斗-按键-ultimate": [73]}
        self.ctx.get_node_data = lambda name: (
            {"action": {"type": "ClickKey", "param": {"key": keys[name]}}} if name in keys else node(name)
        )
        self.assertTrue(self.engine.weapon_ultimate_keyboard(self.ctx))
        self.ctx.run_recognition = Mock(return_value=NS(hit=False))
        ready = np.zeros((720, 1280, 3), dtype=np.uint8)
        ready[518:591, 1170:1243] = 255
        ready[530:578, 1182:1230] = (55, 180, 250)
        ready[547:561, 1199:1213] = 255
        self.assertFalse(role.keyboard_ultimate_ready(ready))
        ready[572:592, 1108:1128] = 245
        dark = np.zeros_like(ready)
        glare = ready.copy()
        glare[596:601, 1200:1216] = 240
        self.assertFalse(role.keyboard_ultimate_ready(glare))
        self.assertFalse(role.keyboard_ultimate_ready(ready[:680]))
        # 时序补按必须同时读到 I 键帽和能量，不能只用发亮的图标。
        for image in (ready, dark):
            image[595:600, 1207:1209] = 170
            image[643:658, 365:449:2] = 240
            image[695:708, 804:846:2] = 165
            image[686:693, 366:606] = (53, 152, 238)
        ready[686:693, 606:846] = (53, 152, 238)
        for at, frame, extra in ((0, ready, ["support_1", "support_2", "ultimate"]),
                                 (2, ready, []), (16, dark, []), (18, ready, ["ultimate"])):
            def current_frame(_):
                return dark if any(name.endswith("-ultimate") for name, _ in self.ctx.actions) else frame
            self.engine._battle_frame = Mock(side_effect=current_frame)
            self.ctx.actions.clear()
            self.ctx.clock = at
            self.assertTrue(self.engine.run(self.ctx, params))
            self.assertEqual([node.removeprefix("角色战斗-按键-") for node, _ in self.ctx.actions],
                             extra + ["weapon"] * 4)

        self.ctx.actions.clear()
        self.ctx.clock = 35
        self.engine._battle_frame = Mock(return_value=ready)
        self.assertTrue(self.engine.run(self.ctx, params))
        moves = [node.removeprefix("角色战斗-按键-") for node, _ in self.ctx.actions]
        self.assertEqual(moves, ["support_1", "support_2", "ultimate", "ultimate"] + ["weapon"] * 4)
        self.assertEqual(list(self.engine.recent_actions)[-len(moves):], moves)
        keys["角色战斗-按键-ultimate"] = 81
        self.assertFalse(self.engine.weapon_ultimate_keyboard(self.ctx))

    def test_huashang_waits_for_sp_and_icon_and_limits_ultimate_per_floor(self):
        params = args("窈窕谍影", "elysian_huashang", "华裳")
        node = self.ctx.get_node_data
        keys = {"角色战斗-按键-weapon": 85, "角色战斗-按键-ultimate": 73}
        self.ctx.get_node_data = lambda n: (
            {"action": {"type": "ClickKey", "param": {"key": keys[n]}}} if n in keys else node(n))
        self.ctx.run_recognition = Mock(return_value=NS(hit=False))
        ready = np.zeros((720, 1280, 3), dtype=np.uint8)
        ready[518:591, 1170:1243] = 255
        ready[530:578, 1182:1230] = (55, 180, 250)
        ready[547:561, 1199:1213] = 255
        ready[572:592, 1108:1128] = 245
        dark = np.zeros_like(ready)

        def run(sp, image=ready):
            self.ctx.actions.clear()
            params.custom_action_param.update(floor=8, sp=sp)
            self.engine._battle_frame = Mock(side_effect=lambda _: dark if any(
                name.endswith("-ultimate") for name, _ in self.ctx.actions) else image)
            self.assertTrue(self.engine.run(self.ctx, params))
            moves = [name.rsplit("-", 1)[1] for name, _ in self.ctx.actions]
            self.assertEqual(moves[-4:], ["weapon"] * 4)
            return moves.count("ultimate")

        for sp, frame in ((None, ready), (99, ready), (101, dark)):
            self.assertEqual(run(sp, frame), 0)
            self.assertFalse(self.engine.ultimate_at)
        self.assertEqual(run(100), 1)
        self.ctx.clock += 35
        self.assertEqual(run(180), 0)
        self.engine.ultimate_at.clear()  # 换层
        self.assertEqual(run(115), 1)
        self.engine.ultimate_at.clear()
        keys["角色战斗-按键-ultimate"] = 81
        self.assertEqual(run(115), 0)
        keys["角色战斗-按键-ultimate"] = 73
        self.ctx.actions.clear()
        self.engine._refresh_gate = Mock(return_value=True)
        self.assertTrue(self.engine.run(self.ctx, params))
        self.assertFalse(self.ctx.actions)

    def test_bianli_touch_mode_stays_weapon_only_after_supports(self):
        self.ctx.desktop = False
        self.assertTrue(self.engine.run(self.ctx, args("时序之律者", "elysian_bianli", "遍历")))
        touches = [params["target"][:2] for _, params in self.ctx.actions]
        self.assertEqual(touches, [role.MUMU_TOUCH_ACTIONS[action] for action in
                                   ["support_1", "support_2"] + ["weapon"] * 4])
        self.assertEqual(list(self.engine.recent_actions), ["support_1", "support_2"] + ["weapon"] * 4)

    def test_recent_actions_include_dynamic_retry_and_branch_but_not_observations(self):
        low = NS(hp=.3, sp=1., ready=True)
        spent = NS(hp=.3, sp=.8, ready=False)
        self.engine._helia_observe = Mock(side_effect=[low] * 6 + [spent, None, None])
        self.ctx.get_node_data = Mock(return_value={"action": "LongPressKey", "key": 74})
        self.ctx.post_key_down = Mock(return_value=NS(wait=lambda: NS(succeeded=True)))
        self.ctx.post_key_up = Mock(return_value=NS(wait=lambda: NS(succeeded=True)))
        self.assertTrue(self.engine._helia_combo(self.ctx, {"interval_ms": 220}, "active", (1, 8)))
        self.ctx.post_key_up.assert_called_once_with(74)
        self.assertEqual(list(self.engine.recent_actions),
                         ["weapon", "weapon", "weapon", "ultimate", "ultimate", "branch"])

    def test_recent_actions_exclude_failed_retry_and_failed_touch_down(self):
        low = NS(hp=.3, sp=1., ready=True)
        self.engine._helia_observe = Mock(return_value=low)
        self.ctx.run_action = Mock(side_effect=[NS(success=True), NS(success=False)])
        self.assertFalse(self.engine._helia_ultimate(self.ctx, {}, low, (1, 8)))
        self.assertEqual(list(self.engine.recent_actions), ["ultimate"])
        self.ctx.desktop = False
        self.ctx.post_touch_down = Mock(side_effect=[NS(wait=lambda: NS(succeeded=False)),
                                                    NS(wait=lambda: NS(succeeded=True))])
        self.ctx.post_touch_up = Mock(return_value=NS(wait=lambda: NS(succeeded=True)))
        self.assertFalse(self.engine._timed_hold(self.ctx, "hold_weapon", {}))
        self.assertEqual(list(self.engine.recent_actions), ["ultimate"])
        self.assertFalse(self.engine._timed_hold(self.ctx, "hold_weapon", {}, lambda *_: False))
        self.assertEqual(list(self.engine.recent_actions), ["ultimate", "hold_weapon"])

    def test_recent_actions_only_include_successful_movement_and_input(self):
        profile = {"requires_signet": "初念", "cycle": ["weapon"], "opening": [],
                   "support_interval_s": 30, "interval_ms": 100, "movement": True}
        self.engine._move_short = Mock(side_effect=[False, True])
        self.ctx.fail = "角色战斗-按键-weapon"
        with patch.dict(role.CHARACTER_PROFILES, {"测试": {"variants": {"默认": profile}}}):
            self.assertFalse(self.engine.run(self.ctx, args("测试", "默认")))
            self.assertFalse(self.engine.recent_actions)
            self.assertFalse(self.engine.run(self.ctx, args("测试", "默认")))
            self.assertEqual(list(self.engine.recent_actions), ["movement"])

    def test_charged_support_skips_only_disabled_keyboard_icon(self):
        # 回放第 8 层的禁止圆圈与第 7 层的高亮图案，充能读数均为 600/600。
        view = Image.new("RGB", (1280, 720), (142, 66, 102))
        draw = ImageDraw.Draw(view)
        draw.ellipse((1015, 495, 1083, 563), outline="gold", width=3)
        draw.ellipse((1029, 508, 1069, 548), outline=(173, 130, 150), width=5)
        ring_only = np.array(view)
        draw.line((1036, 541, 1062, 515), fill=(173, 130, 150), width=5)
        disabled = np.array(view)
        draw.ellipse((1026, 506, 1072, 552), fill=(125, 52, 112))
        draw.regular_polygon((1049, 529, 22), n_sides=5, outline="white", width=4)
        draw.line((1035, 542, 1063, 514), fill="white", width=4)
        lit = np.array(view)
        support = "角色战斗-按键-elysian_support"
        self.ctx.run_recognition = Mock(return_value=NS(hit=True, all_results=[NS(text="600/600")]))
        for key, frame, expected in ((70, disabled, False), ([70], disabled, False),
                                     (70, lit, True), (70, ring_only, True),
                                     (84, disabled, True), (70, disabled[:680], True)):
            with self.subTest(key=key, shape=frame.shape, expected=expected):
                self.ctx.actions.clear()
                self.ctx.support_key = key
                engine = role.CharacterCombat(self.stop)
                engine._battle_frame = Mock(return_value=frame)
                engine._timed_hold = Mock(return_value=True)
                self.assertTrue(engine.run(self.ctx, args("逆命魔龙·降临！", "elysian_coraliedragon", "狩焰")))
                actions = [name for name, _ in self.ctx.actions]
                self.assertEqual(support in actions, expected)
                self.assertEqual(actions.count("角色战斗-按键-weapon"), 3)

    def test_hold_across_rounds_and_release_original_key(self):
        self.ctx.key = 75
        self.assertTrue(self.engine.run(self.ctx, args()))
        self.assertTrue(self.engine.run(self.ctx, args()))
        self.ctx.key = 74
        self.ctx.frames = ["disabled"]
        self.assertTrue(self.engine.run(self.ctx, args()))
        self.assertTrue(self.engine.release(self.ctx))
        self.assertEqual(list(self.engine.recent_actions), ["hold_attack", "support_1", "support_2"])
        self.assertEqual(self.ctx.actions, [
            ("按下攻击_action", None),
            ("角色战斗-按键-support_1", None),
            ("角色战斗-按键-support_2", None),
            ("松开攻击_action", {"key": 75}),
        ])

    def test_failed_press_and_failed_release_can_recover(self):
        self.ctx.fail = "按下攻击_action"
        self.assertFalse(self.engine.run(self.ctx, args()))
        self.assertFalse(self.engine.recent_actions)
        self.assertEqual(self.ctx.actions[-1], ("松开攻击_action", {"key": 74}))
        self.ctx.fail = "松开攻击_action"
        self.assertTrue(self.engine.run(self.ctx, args()))
        self.stop.set()
        self.assertFalse(self.engine.run(self.ctx, args()))
        self.ctx.fail = None
        self.assertTrue(self.engine.release(self.ctx))
        self.assertIsNone(self.engine.hold_key)

    def test_task_stop_uses_controller_if_node_refused(self):
        self.assertTrue(self.engine.run(self.ctx, args()))
        self.ctx.fail = "松开攻击_action"
        self.ctx.tasker.stopping = True
        self.ctx.post_key_up = Mock(return_value=NS(wait=lambda: NS(succeeded=True)))
        self.assertFalse(self.engine.run(self.ctx, args()))
        self.ctx.post_key_up.assert_called_once_with(74)
        self.assertIsNone(self.engine.hold_key)

    def test_touch_contact_and_stop_during_wait(self):
        self.ctx.desktop = False
        with patch.object(role.time, "sleep", lambda _: self.stop.set()):
            self.assertFalse(self.engine.run(self.ctx, args()))
        self.assertEqual(self.ctx.actions[0], ("按下攻击_action", {"contact": 1}))
        self.assertEqual(self.ctx.actions[-1], ("松开攻击_action", {"contact": 1}))
        self.assertEqual(len(self.ctx.actions), 3)

    def test_no_hold_after_invalid_signet_or_task_stop(self):
        self.assertTrue(self.engine.run(self.ctx, args()))
        self.assertFalse(self.engine.run(self.ctx, args(signet="未确认")))
        self.assertIsNone(self.engine.hold_key)
        self.ctx.actions.clear()
        self.ctx.tasker.stopping = True
        self.assertFalse(self.engine.run(self.ctx, args()))
        self.assertFalse(self.core.long_press_attack())
        self.assertEqual(self.ctx.actions, [])

    def test_standalone_callback_has_no_dangling_hold(self):
        self.assertTrue(role.CharacterCombat().run(self.ctx, args()))
        self.assertEqual(self.ctx.actions[-1], ("松开攻击_action", {"key": 74}))

    def test_desktop_long_combo_resamples_hud(self):
        self.ctx.frames = ["active", "active", "disabled"]
        self.assertTrue(self.engine.run(self.ctx, args("女武神·重机", "elysian_dihuo", "底火")))
        names = [name for name, _ in self.ctx.actions]
        self.assertIn("角色战斗-按键-jump", names)
        self.assertNotIn("角色战斗-按键-weapon", names)

    def test_failed_ultimate_does_not_consume_cooldown(self):
        self.ctx.fail = "角色战斗-按键-ultimate"
        a = args("天命难逃", "elysian_zhouliu", "周六")
        self.assertFalse(self.engine.run(self.ctx, a))
        self.assertFalse(self.engine.ultimate_at)
        self.ctx.fail = None
        self.assertTrue(self.engine.run(self.ctx, a))
        self.assertTrue(self.engine.ultimate_at)

    def test_general_actions_require_hit_and_success(self):
        self.ctx.frames = ["menu"]
        self.assertFalse(self.core.attack())
        self.assertFalse(self.core.co_operation())
        self.assertFalse(self.core.long_ultimate_skill())
        self.assertEqual(self.ctx.actions, [])
        self.ctx.frames = ["active"]
        self.ctx.fail = "武器技_action"
        self.assertFalse(self.core.use_skill(300))
        self.assertTrue(self.core.use_ultimate_skill(150))
        self.assertAlmostEqual(self.ctx.clock, .15)

    def test_duration_override_is_local_to_one_action(self):
        self.assertTrue(self.core.long_press_attack(700))
        self.assertTrue(self.core.long_press_attack())
        self.assertEqual([params["duration"] for _, params in self.ctx.actions], [700, 500])

    def test_switch_stops_if_hp_never_changes(self):
        self.ctx.get_node_data = lambda name: {"enabled": name == "切换角色开关"}
        self.ctx.override_pipeline = Mock()
        self.core.get_hp_percent = Mock(return_value=100)
        self.core.switch()
        self.assertLess(self.ctx.clock, 5.2)
        self.assertLessEqual(self.core.get_hp_percent.call_count, 52)

    def test_switch_ignores_missing_hp(self):
        self.ctx.get_node_data = lambda name: {"enabled": name == "切换角色开关"}
        self.ctx.override_pipeline = Mock()
        self.core.get_hp_percent = Mock(side_effect=[100, 0, 120])
        self.core.switch()
        self.assertEqual(self.core.get_hp_percent.call_count, 3)
        self.assertEqual([n for n, _ in self.ctx.actions].count("qte1"), 2)


if __name__ == "__main__":
    unittest.main()
