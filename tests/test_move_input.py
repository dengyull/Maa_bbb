"""桌面移动节点离线测试，不连接游戏。"""
import threading
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from agent.custom.utils import MoveInput


class MoveInputTests(unittest.TestCase):
    def setUp(self):
        self.nodes = {}
        for key in "WASD":
            self.nodes[f"桌面-按住{key}"] = {"action": {"type": "KeyDown", "param": {"key": ord(key)}}}
            self.nodes[f"桌面-松开{key}"] = {"action": "KeyUp", "key": [ord(key)]}
        self.actions = []
        self.fail = None
        self.clock = 0
        self.controller = Mock()
        self.controller.post_key_up.return_value.wait.return_value.succeeded = True
        self.ctx = NS(get_node_data=self.nodes.get, run_action=self.action,
                      tasker=NS(stopping=False, controller=self.controller))
        timer = patch.object(MoveInput, "time", NS(monotonic=lambda: self.clock, sleep=self.sleep))
        timer.start()
        self.addCleanup(timer.stop)

    def action(self, node):
        self.actions.append(node)
        return NS(success=node != self.fail)

    def sleep(self, duration):
        self.clock += duration

    def test_android_uses_joystick(self):
        self.nodes.clear()
        self.assertFalse(MoveInput.available(self.ctx))
        self.assertFalse(MoveInput.walk(self.ctx))
        self.assertEqual(self.actions, [])

    def test_desktop_moves_one_key_only(self):
        self.assertTrue(MoveInput.available(self.ctx))
        for dx, dy, key in [(60, -76, "W"), (-60, 76, "S"), (-76, 0, "A"), (76, 0, "D")]:
            self.actions.clear()
            self.assertTrue(MoveInput.walk(self.ctx, dx, dy=dy))
            self.assertEqual(self.actions, [f"桌面-按住{key}", f"桌面-松开{key}"])
        self.actions.clear()
        self.assertTrue(MoveInput.walk(self.ctx, 0, dy=0))
        self.assertEqual(self.actions, [])

    def test_existing_duration_and_limits(self):
        for duration, expected in ((.25, .06), (.5, .10), (.6, .12), (1.0, .14)):
            self.clock = 0
            MoveInput.walk(self.ctx, duration=duration)
            self.assertAlmostEqual(self.clock, expected)

    def test_incomplete_desktop_never_falls_back_to_joystick(self):
        for node in ["桌面-松开W", "桌面-按住W"]:
            del self.nodes[node]
            self.assertFalse(MoveInput.available(self.ctx))
            with self.assertRaisesRegex(RuntimeError, "缺少桌面移动节点"):
                MoveInput.walk(self.ctx)
        self.assertEqual(self.actions, [])

    def test_mismatched_key_never_pressed(self):
        self.nodes["桌面-松开W"]["key"] = 68
        with self.assertRaisesRegex(RuntimeError, "键码不一致"):
            MoveInput.walk(self.ctx)
        self.assertEqual(self.actions, [])

    def test_unsuccessful_hold_is_released_without_waiting(self):
        self.fail = "桌面-按住W"
        with self.assertRaisesRegex(RuntimeError, "按下 W 失败"):
            MoveInput.walk(self.ctx)
        self.assertEqual(self.actions, ["桌面-按住W", "桌面-松开W"])
        self.assertEqual(self.clock, 0)

    def test_lost_press_response_still_releases(self):
        action = self.ctx.run_action = Mock(side_effect=[OSError("offline"), NS(success=True)])
        with self.assertRaisesRegex(OSError, "offline"):
            MoveInput.walk(self.ctx)
        self.assertEqual(action.call_args.args, ("桌面-松开W",))

    def test_key_up_uses_actual_binding_and_reports_failure(self):
        self.nodes["桌面-按住W"]["action"]["param"]["key"] = 38
        self.nodes["桌面-松开W"]["key"] = [38]
        self.fail = "桌面-松开W"
        self.assertTrue(MoveInput.walk(self.ctx))
        self.controller.post_key_up.assert_called_once_with(38)
        self.controller.post_key_up.return_value.wait.return_value.succeeded = False
        with self.assertRaisesRegex(RuntimeError, "松开 W"):
            MoveInput.walk(self.ctx)

    def test_stop_before_or_during_walk(self):
        stop = threading.Event()
        stop.set()
        self.assertTrue(MoveInput.walk(self.ctx, stop_event=stop))
        self.assertEqual(self.actions, [])
        MoveInput.time.sleep = lambda _: setattr(self.ctx.tasker, "stopping", True)
        self.assertTrue(MoveInput.walk(self.ctx))
        self.assertEqual(self.actions, ["桌面-按住W", "桌面-松开W"])


if __name__ == "__main__":
    unittest.main()
