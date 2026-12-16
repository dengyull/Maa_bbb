"""离线验证战斗输入和中止逻辑，不加载 Maa 原生库，不连接游戏。"""
import sys
import threading
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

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

    def test_hold_across_rounds_and_release_original_key(self):
        self.ctx.key = 75
        self.assertTrue(self.engine.run(self.ctx, args()))
        self.assertTrue(self.engine.run(self.ctx, args()))
        self.ctx.key = 74
        self.ctx.frames = ["disabled"]
        self.assertTrue(self.engine.run(self.ctx, args()))
        self.assertTrue(self.engine.release(self.ctx))
        self.assertEqual(self.ctx.actions, [
            ("按下攻击_action", None),
            ("角色战斗-按键-support_1", None),
            ("角色战斗-按键-support_2", None),
            ("松开攻击_action", {"key": 75}),
        ])

    def test_failed_press_and_failed_release_can_recover(self):
        self.ctx.fail = "按下攻击_action"
        self.assertFalse(self.engine.run(self.ctx, args()))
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
