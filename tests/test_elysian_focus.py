"""模拟前台变化，不连接游戏，也不向桌面发送按键。"""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import numpy as np

from agent.custom.utils import ElysianFocus as focus
from agent.custom.action.Role.CharacterCombat import CharacterCombat


class FocusTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000.
        self.active = True
        self.pid = 91
        self.raw = Mock()
        self.ctrl = self.raw.tasker.controller
        self.ctrl.info = {"type": "win32", "hwnd": 33}
        self.raw.tasker.stopping = False
        self.ctrl.cached_image = np.zeros((720, 1280, 3), np.uint8)
        self.fresh = self.ctrl.cached_image.copy()
        self.ctrl.post_screencap.return_value.wait.return_value.get.return_value = self.fresh
        self.enterContext(patch.object(focus, "_owner", side_effect=lambda h: self.pid if h == 33 else None))
        self.enterContext(patch.object(focus, "_visible", side_effect=lambda h, p: self.active))
        self.desktop = self.enterContext(patch.object(focus.ctypes, "windll", create=True)).user32
        self.desktop.IsIconic.return_value = False
        self.enterContext(patch.object(focus.time, "monotonic", side_effect=lambda: self.now))
        self.enterContext(patch.object(focus.time, "sleep", side_effect=self.sleep))
        self.stage = SimpleNamespace(
            combat=Mock(), report=Mock(), step=Mock(), stop_event=Mock(), retry=SimpleNamespace(started=990, hud=1),
            _recovery=None, active_hud_frames=2, floor_since=956, nav_started=980, enter_at=0)
        self.stage.stop_event.is_set.return_value = False
        self.stage.context = focus.guard_stage(self.raw, self.stage)

    def sleep(self, delay):
        self.now += delay
        self.active = self.now >= 1001

    def test_adb_and_in_memory_controllers_do_not_check_windows(self):
        for t in ("adb", "custom", "playcover"):
            self.ctrl.info = {"type": t}
            self.assertIs(focus.guard_preparation(self.raw), self.raw)
            self.assertIs(focus.guard_stage(self.raw, self.stage), self.raw)

    def test_retry_uses_current_client_position_and_always_releases(self):
        context = focus.guard_preparation(self.raw)
        self.desktop.GetAsyncKeyState.return_value = 0
        def rect(_, ptr):
            ptr._obj.right, ptr._obj.bottom = 1920, 1080
            return True
        def cursor(ptr):
            ptr._obj.x, ptr._obj.y = 144, 283
            return True
        self.desktop.GetClientRect.side_effect = rect
        self.desktop.GetCursorPos.side_effect = cursor
        with patch.object(focus.time, "sleep", side_effect=[None, RuntimeError("中断")]):
            with self.assertRaisesRegex(RuntimeError, "中断"):
                focus.retry_foreground_click(context, (96, 189))
        self.desktop.SetCursorPos.assert_called_once_with(144, 283)
        self.assertEqual(self.desktop.mouse_event.call_args_list,
                         [call(2, 0, 0, 0, 0), call(4, 0, 0, 0, 0)])

    def test_retry_cancels_if_pointer_moves_or_window_loses_focus(self):
        context = focus.guard_preparation(self.raw)
        self.desktop.GetAsyncKeyState.return_value = 0
        with patch.object(focus, "_screen_point", return_value=focus.wintypes.POINT(0, 0)):
            for moved in (True, False):
                self.active = True
                def cursor(ptr):
                    ptr._obj.x = int(moved)
                    return True
                self.desktop.GetCursorPos.side_effect = cursor
                with self.assertRaisesRegex(RuntimeError, "取消补点"):
                    focus.retry_foreground_click(context, (96, 189))
        self.desktop.mouse_event.assert_not_called()
        self.assertFalse(focus.retry_foreground_click(self.raw, (96, 189)))

    def test_paused_input_requires_same_window_and_stable_foreground(self):
        self.active = False
        context = focus.guard_preparation(self.raw)
        self.assertGreaterEqual(self.now, 1001.65)
        self.assertEqual(context.focus.waits, 1)
        self.desktop.SetForegroundWindow.assert_called_once()
        self.assertEqual(self.desktop.SetForegroundWindow.call_args.args[0].value, 33)
        self.desktop.ShowWindowAsync.assert_not_called()
        self.pid = 95
        with self.assertRaisesRegex(RuntimeError, "窗口已变化"):
            context.tasker.controller.post_click(70, 54)
        self.ctrl.post_click.assert_not_called()

    def test_minimized_window_is_restored_after_releasing_combat(self):
        self.active = False
        self.desktop.IsIconic.return_value = True
        events = []
        self.stage.combat.release.side_effect = lambda ctx: events.append("up") or True
        self.desktop.ShowWindowAsync.side_effect = lambda h, flag: events.append((h.value, flag))
        self.desktop.SetForegroundWindow.side_effect = lambda h: events.append(h.value) or True
        focus.guarded_step(self.stage, ValueError)
        self.assertEqual(events, ["up", (33, 9), 33])
        self.stage.step.assert_not_called()

    def test_foreground_request_is_rate_limited_and_acceptance_is_not_proof(self):
        self.active = False
        self.desktop.SetForegroundWindow.side_effect = [False, True]
        def switch(delay):
            self.now += delay
            self.active = self.now >= 1003.
        focus.time.sleep.side_effect = switch
        focus.guard_preparation(self.raw)
        self.assertEqual(self.desktop.SetForegroundWindow.call_count, 2)
        self.assertGreaterEqual(self.now, 1003.65)
        self.ctrl.post_click.assert_not_called()

    def test_covered_point_does_not_request_foreground_or_click(self):
        focus._visible.side_effect = lambda h, point: point is None
        ctx = focus.guard_preparation(self.raw)
        ctx.focus.budget = .25
        with self.assertRaisesRegex(RuntimeError, "超时"):
            ctx.tasker.controller.post_click(50, 60)
        self.desktop.SetForegroundWindow.assert_not_called()
        self.ctrl.post_click.assert_not_called()

    def test_changed_owner_cancels_foreground_request(self):
        self.pid += 1
        with self.assertRaisesRegex(RuntimeError, "取消切回"):
            focus._refocus(33, 91)
        self.desktop.SetForegroundWindow.assert_not_called()

    def test_only_reuse_still_visible_button_and_frame(self):
        for changed in (True, False):
            with self.subTest(changed=changed):
                self.active, self.now = True, 1000
                ui = focus.guard_preparation(self.raw).tasker.controller
                ui.post_screencap().wait()
                self.active = False
                self.fresh[646:692, 1100:1228] = 200 if changed else 0
                if changed:
                    with self.assertRaisesRegex(RuntimeError, "取消旧操作"):
                        ui.post_touch_down(1164, 667)
                    self.ctrl.post_touch_down.assert_not_called()
                else:
                    ui.post_touch_down(1164, 667)
                    self.ctrl.post_touch_down.assert_called_once_with(1164, 667)

    def test_stage_release_recheck_and_preserve_limits(self):
        self.active = False
        focus.guarded_step(self.stage, ValueError)
        self.stage.step.assert_not_called()
        self.stage.combat.release.assert_called_once_with(self.raw)
        self.assertAlmostEqual(self.now-self.stage.floor_since, 44.)
        self.assertAlmostEqual(self.now-self.stage.retry.started, 10.)
        self.assertEqual(self.stage.enter_at, 0)
        self.assertEqual(self.stage.active_hud_frames, 0)
        self.assertIsNone(self.stage.retry.hud)
        focus.guarded_step(self.stage, ValueError)
        self.stage.step.assert_called_once()

    def test_lost_during_combat_abandons_command_even_if_converted_to_failure(self):
        def step():
            self.active = False
            try:
                self.stage.context.run_action("角色战斗-按键-必杀")
            except focus.FocusInterrupted:
                raise ValueError("战斗动作失败")
        self.stage.step = step
        focus.guarded_step(self.stage, ValueError)
        self.raw.run_action.assert_not_called()
        self.stage.combat.release.assert_called_once()
        self.stage.step = Mock(side_effect=ValueError("真实动作错误"))
        with self.assertRaisesRegex(ValueError, "真实动作错误"):
            focus.guarded_step(self.stage, ValueError)

    def test_stop_timeout_and_releases_while_unfocused(self):
        self.active = False
        ctx = self.stage.context
        with self.assertRaises(focus.FocusInterrupted):
            ctx.tasker.controller.post_key_down(74)
        self.ctrl.post_key_down.assert_not_called()
        ctx.tasker.controller.post_key_up(74)
        ctx.tasker.controller.post_touch_up()
        ctx.run_action("桌面-松开W")
        ctx.run_action("松开攻击_action")
        self.assertEqual(self.raw.run_action.call_count, 2)
        self.ctrl.post_key_up.assert_called_once_with(74)
        self.ctrl.post_touch_up.assert_called_once()
        ctx.focus.budget = .25
        with self.assertRaisesRegex(RuntimeError, "超时"):
            focus.guarded_step(self.stage, ValueError)
        self.raw.tasker.stopping = True
        with self.assertRaisesRegex(RuntimeError, "已停止"):
            focus.guarded_step(self.stage, ValueError)

    def test_held_attack_checks_focus_inside_wait(self):
        self.active = False
        with self.assertRaises(focus.FocusInterrupted):
            CharacterCombat()._wait(self.stage.context, 1)
        self.assertEqual(self.now, 1000)
