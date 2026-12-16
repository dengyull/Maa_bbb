"""用虚拟时钟和模拟控制器验证乐土连招，不连接游戏。"""
import threading
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, call, patch

from agent.custom.action.Role import CharacterCombat as combat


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
