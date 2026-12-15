"""桌面退出的窗口、输入与等待均在内存中模拟，不调用 Win32。"""
from contextlib import redirect_stdout
from io import StringIO
import json
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from maa.define import OCRResult, Rect
from maa.resource import Resource
from maa.library import Library

from agent.custom.action import DesktopExit as desktop
from agent.custom.action.Notice import Notice


ROOT = Path(__file__).resolve().parents[1] / "assets/resource"
WINDOW = 0x12345678


def text(value, x=640, y=285):
    return OCRResult(Rect(x - 40, y - 10, 80, 20), .99, value)


QUESTION = text("舰长，真的要退出游戏吗？")
YES = text("确 定", 785, 434)
NO = text("取消", 492, 434)
DIALOG = (QUESTION, NO, YES)


class DesktopActionTests(unittest.TestCase):
    def test_entry_registers_desktop_exit_once(self):
        # 隔离 Maa Agent 的动态库初始化，仍执行实际的自定义动作注册。
        with patch.dict(sys.modules), patch.object(Library, "open"):
            from maa.agent.agent_server import AgentServer

            with (
                patch.object(AgentServer, "register_custom_action", return_value=True) as register,
                patch.object(AgentServer, "register_custom_recognition", return_value=True),
                redirect_stdout(StringIO()),
            ):
                runpy.run_path(str(ROOT.parents[1] / "agent/CustomFile.py"))
        actions = [c.kwargs["action"] for c in register.call_args_list if c.kwargs["name"] == "DesktopExit"]
        self.assertEqual(len(actions), 1)
        self.assertIsInstance(actions[0], desktop.DesktopExit)


class DesktopWindowTests(unittest.TestCase):
    def test_missing_windows_api_does_not_attempt_input(self):
        with patch.object(desktop, "ctypes", NS()):
            self.assertIsNone(desktop.game_window())
            self.assertFalse(desktop.DesktopExit().run(None, None))


class DesktopExitTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.close_at = float("inf")
        self.events = []
        self.frames = []
        self.window = Mock(return_value=WINDOW)
        self.focus = Mock(return_value=True)
        self.exists = Mock(side_effect=lambda hwnd: self.now < self.close_at)
        hooks = patch.multiple(desktop, game_window=self.window, focused=self.focus,
                               exists=self.exists, time=NS(sleep=self.advance))
        hooks.start()
        self.addCleanup(hooks.stop)
        output = patch.object(desktop, "print", create=True)
        output.start()
        self.addCleanup(output.stop)
        controller = self.controller = Mock()
        controller.post_screencap.return_value.wait.return_value.get.side_effect = self.capture
        for name in ("key_down", "key_up", "touch_down", "touch_up"):
            getattr(controller, "post_" + name).side_effect = (
                lambda *args, kind=name: self.input(kind, *args))
        self.ctx = NS(tasker=NS(controller=controller, stopping=False),
                      run_recognition=self.recognize)

    def advance(self, duration):
        self.now += duration

    def input(self, kind, *args):
        self.events.append((kind, args, self.now))
        return NS(wait=lambda: NS(succeeded=True))

    def capture(self):
        # 最后一帧持续可见，模拟弹窗卡住或窗口延迟关闭。
        return self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]

    def recognize(self, name, frame):
        home, rows = frame
        if name == "成功进入游戏主菜单":
            return NS(hit=home)
        self.assertEqual(name, "桌面退出-询问和按钮")
        return NS(hit=bool(rows), all_results=rows)

    def exit(self, *frames):
        self.frames = list(frames)
        return desktop.DesktopExit().run(self.ctx, None)

    def test_waits_for_exit_button_and_actual_window_close(self):
        self.close_at = 5
        self.assertTrue(self.exit(None, (True, ()), (True, (QUESTION,)), (False, DIALOG)))
        self.assertEqual([(kind, args) for kind, args, _ in self.events], [
            ("key_down", (27,)), ("key_up", (27,)),
            ("touch_down", (785, 434)), ("touch_up", ()),
        ])
        times = [event[2] for event in self.events]
        self.assertAlmostEqual(times[1] - times[0], .15)
        self.assertGreaterEqual(times[2] - times[1], 1)
        self.assertAlmostEqual(times[3] - times[2], .14)
        self.assertGreaterEqual(self.now, self.close_at)
        for check in (self.focus, self.exists):
            self.assertTrue(check.called)
            self.assertTrue(all(c.args == (WINDOW,) for c in check.call_args_list))

    def test_unrelated_or_ambiguous_dialogs_never_confirm(self):
        for rows in ((text("是否退出登录？"), YES), (text("确定要退出战斗吗？"), YES),
                     (text("是否使用水晶购买？"), YES), (NO, YES),
                     (QUESTION, NO), (QUESTION, YES, text("是", 720, 420)),
                     (text("是否退出游戏", 640, 130), YES), (QUESTION, text("是", 490, 420))):
            with self.subTest(rows=rows):
                self.assertFalse(self.exit((False, rows)))
                self.assertEqual(self.events, [])
        self.assertEqual(desktop.quit_dialog([text("是否退出遊戲？"), text("確認", 790, 411)]),
                         (True, (790, 411)))

    def test_question_and_button_must_appear_in_same_frame(self):
        self.assertFalse(self.exit((True, (QUESTION,)), (False, (YES,))))
        self.assertFalse(self.events)

    def test_missing_or_unfocused_window_never_receives_input(self):
        self.window.return_value = None
        self.assertFalse(self.exit((True, ())))
        self.controller.post_screencap.assert_not_called()
        self.window.return_value = WINDOW
        self.focus.return_value = False
        self.assertFalse(self.exit((True, ()), (False, DIALOG)))
        self.assertEqual(self.events, [])

    def test_window_disappearing_before_confirmation_does_not_count(self):
        self.close_at = .5
        self.assertFalse(self.exit((True, ()), (False, DIALOG)))
        self.controller.post_touch_down.assert_not_called()

    def test_confirmation_without_close_is_bounded_and_never_sends_escape(self):
        self.assertFalse(self.exit((False, DIALOG)))
        self.assertEqual([e[0] for e in self.events], ["touch_down", "touch_up"] * 2)
        self.assertGreaterEqual(self.events[2][2] - self.events[1][2], 8)

    def test_escape_is_bounded_and_only_sent_on_bridge(self):
        self.assertFalse(self.exit((False, ()), (True, ())))
        self.assertEqual([e[0] for e in self.events], ["key_down", "key_up"] * 3)
        self.assertGreaterEqual(self.events[0][2], .6)

    def test_user_stop_prevents_all_input(self):
        self.ctx.tasker.stopping = True
        self.assertFalse(self.exit((False, DIALOG)))
        self.controller.post_screencap.assert_not_called()
        self.assertFalse(self.events)

    def test_failed_release_stops_retrying(self):
        failed = NS(wait=lambda: NS(succeeded=False))
        self.controller.post_touch_up.side_effect = None
        self.controller.post_touch_up.return_value = failed
        self.assertFalse(self.exit((False, DIALOG)))
        self.controller.post_touch_down.assert_called_once_with(785, 434)
        self.controller.post_touch_up.assert_called_once_with()


class ExitPipelineTests(unittest.TestCase):
    def test_both_desktop_layers_replace_android_stop_and_keep_notice(self):
        resource = Resource()
        self.assertTrue(resource.post_bundle(ROOT / "base").wait().succeeded)
        self.assertEqual(resource.get_node_data("关闭游戏")["action"]["type"], "StopApp")
        for layer in ("resource_win32", "resource_win32_jp"):
            with self.subTest(layer=layer):
                self.assertTrue(resource.post_bundle(ROOT / layer).wait().succeeded)
                prepare = resource.get_node_data("准备退出")
                self.assertEqual(prepare["action"]["param"]["custom_action"], "Notice")
                self.assertEqual(prepare["action"]["param"]["custom_action_param"],
                                 {"action": "show_crystal"})
                self.assertEqual([n["name"] for n in prepare["next"]], ["关闭游戏"])
                close = resource.get_node_data("关闭游戏")
                self.assertEqual(close["action"]["type"], "Custom")
                self.assertEqual(close["action"]["param"]["custom_action"], "DesktopExit")
                self.assertEqual(close["next"], [])
                dialog = resource.get_node_data("桌面退出-询问和按钮")["recognition"]
                self.assertEqual(dialog["type"], "OCR")
                x, y, w, h = dialog["param"]["roi"]
                for row in DIALOG:
                    self.assertTrue(x <= row.box.x < x+w and y <= row.box.y < y+h)

    def test_missing_crystal_counts_never_block_exit_or_report_fake_profit(self):
        argv = NS(custom_action_param=json.dumps({"action": "show_crystal"}))
        for resource, end in ((None, "900"), (NS(focus=None), "900"), (NS(focus={}), "900"),
                              (NS(focus={"start_crystal": None}), "900"),
                              (NS(focus={"start_crystal": "700"}), "")):
            with self.subTest(resource=resource, end=end):
                ctx = Mock()
                ctx.get_node_object.return_value = resource
                ctx.run_recognition.return_value = NS(hit=bool(end), best_result=text(end))
                self.assertTrue(Notice().run(ctx, argv).success)
                ctx.run_task.assert_not_called()

    def test_missing_initial_ocr_is_not_a_zero_balance(self):
        ctx = Mock()
        ctx.run_recognition.return_value = None
        self.assertTrue(Notice().run(ctx, NS(custom_action_param='{"action":"set_crystal"}')).success)
        saved = ctx.tasker.resource.override_pipeline.call_args.args[0]["资源变量"]["focus"]
        self.assertFalse(saved.get("start_crystal"))
        ctx.get_node_object.return_value = NS(focus=saved)
        ctx.run_recognition.return_value = NS(hit=True, best_result=text("900"))
        self.assertTrue(Notice().run(ctx, NS(custom_action_param='{"action":"show_crystal"}')).success)
        ctx.run_task.assert_not_called()

    def test_confirmed_zero_crystals_still_allow_valid_profit(self):
        ctx = Mock()
        ctx.get_node_object.return_value = NS(focus={"start_crystal": "0"})
        ctx.run_recognition.return_value = NS(hit=True, best_result=text("40"))
        self.assertTrue(Notice().run(ctx, NS(custom_action_param='{"action":"show_crystal"}')).success)
        ctx.run_task.assert_called_once_with("custom通知")
        message = ctx.override_pipeline.call_args.args[0]["custom通知"]["focus"]
        self.assertIn("收益: 40", message["Node.Recognition.Succeeded"])

    def test_no_screenshot_skips_ocr(self):
        ctx = Mock()
        ctx.tasker.controller.post_screencap.return_value.wait.return_value.get.return_value = None
        ctx.get_node_object.return_value = NS(focus=None)
        for action in ("set_crystal", "show_crystal"):
            self.assertTrue(Notice().run(ctx, NS(custom_action_param=json.dumps({"action": action}))).success)
        ctx.run_recognition.assert_not_called()
        ctx.run_task.assert_not_called()
