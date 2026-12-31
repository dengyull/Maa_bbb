"""桌面退出的窗口、输入与等待均在内存中模拟，不调用 Win32。"""
from contextlib import redirect_stdout
from io import StringIO
import json
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, call, patch

import numpy as np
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
EXIT = NS(node_name="关闭游戏", task_detail=NS(entry="准备退出"))
# 实际退出失败帧的底栏 OCR。战前的「开始战斗」与「确定队伍」位置重合。
DETAILS = OCRResult(Rect(908, 649, 93, 28), .995863, "角色详情")
CONFIRM_TEAM = OCRResult(Rect(1116, 650, 93, 28), .99992, "确定队伍")
START = OCRResult(Rect(1061, 652, 132, 38), .99, "开始战斗")
PICKER = (DETAILS, CONFIRM_TEAM)
RETRY = text("重新挑战本层", 883, 665)
SETTLE = text("直接结算", 1130, 665)
SCORE = text("挑战得分", 845, 380)
# 两张深层序列入口实图的同帧 OCR，按钮比编队页高约 100 像素。
PERIOD = OCRResult(Rect(521, 78, 257, 25), .99, "本期剩余时间04天00时")
ESTIMATE = OCRResult(Rect(461, 542, 127, 24), .99, "预计通关积分")
DEEP_START = OCRResult(Rect(1075, 548, 122, 37), .99, "开始战斗")
DEEP_BAR = (ESTIMATE, text("24200", 522, 584), text("减负战斗", 929, 566), DEEP_START)
SHOW_LOBBY = (text("夺幕同台", 638, 190), text("对战记录", 864, 664),
              text("今日上限200/200", 1146, 588), text("开始对战", 1132, 664))
SHOW_MENU = (text("特別演出大作战", 384, 144), text("演出安排", 1023, 249),
             text("夺幕同台", 470, 431))
SHOW_HUB = (text("主菜单", 247, 33), text("特别演出大作战", 159, 215),
            text("好戏开场", 160, 314), text("每日胜场", 346, 358),
            text("今日在高难竞演或夺幕同台中累计获得6场次胜利", 509, 397),
            text("6/6", 520, 438), text("已领取", 1113, 414))


def prep(*buttons, grid=True, team=False, modal=(), deep=False, header=()):
    # 在真实卡片等级条下缘造三列，走实际 visible_cards 检查。
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    if grid:
        for x in (77, 203, 329):
            frame[194:214, x-47:x+49] = 255
    return NS(image=frame, buttons=buttons, team=team, modal=modal, deep=deep, header=header)


def deep_screen(*buttons, header=(PERIOD,), modal=()):
    return prep(*buttons, grid=False, deep=True, header=header, modal=modal)


def show_screen(*words, home=False, modal=()):
    screen = prep(grid=False, modal=modal)
    screen.event = words
    screen.home = home
    return screen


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
            self.assertFalse(desktop.DesktopExit().run(None, EXIT))

    def test_duplicate_title_or_distinct_game_titles_are_both_ambiguous(self):
        find = Mock()
        with patch.object(desktop.ctypes, "windll", NS(user32=NS(FindWindowExW=find)), create=True):
            for titles, expected in (({}, None), ({"崩坏3": [WINDOW]}, WINDOW),
                                     ({"崩坏3": [WINDOW, WINDOW+1]}, None),
                                     ({"崩坏3": [WINDOW], "崩坏3 Steam版": [WINDOW+1]}, None)):
                with self.subTest(titles=titles):
                    def lookup(parent, after, cls, title):
                        self.assertIsNone(parent)
                        self.assertEqual(cls, "UnityWndClass")
                        return next((h for h in titles.get(title, []) if not after or h > after), None)
                    find.side_effect = lookup
                    self.assertEqual(desktop.game_window(), expected)

    def test_close_targets_only_original_window_and_does_not_take_focus(self):
        user = Mock()
        user.GetForegroundWindow.return_value = WINDOW+1
        with patch.object(desktop.ctypes, "windll", NS(user32=user), create=True):
            self.assertFalse(desktop.focused(WINDOW))
            user.SetForegroundWindow.assert_not_called()
            self.assertTrue(desktop.request_close(WINDOW))
            handle, *args = user.PostMessageW.call_args.args
            self.assertEqual(handle.value, WINDOW)
            self.assertEqual(args, [0x0010, 0, 0])


class DesktopExitTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(desktop._show_results, clear=True))
        self.now = 0
        self.close_at = float("inf")
        self.events = []
        self.frames = []
        self.window = Mock(return_value=WINDOW)
        self.focus = Mock(return_value=True)
        self.pid = Mock(return_value=1234)
        self.close = Mock(return_value=True)
        self.exists = Mock(side_effect=lambda hwnd: self.now < self.close_at)
        hooks = patch.multiple(desktop, game_window=self.window, focused=self.focus,
                               window_pid=self.pid, request_close=self.close,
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
        frame = self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]
        self.screen = frame
        return frame.image if isinstance(frame, NS) else frame

    def recognize(self, name, frame, override=None):
        if isinstance(self.screen, NS):
            self.assertIs(frame, self.screen.image)
            if name == "舰桥-跨日签到页":
                return NS(hit=getattr(self.screen, "signin", False))
            if name == "特别演出-OCR":
                rows = self.screen.event
                return NS(hit=bool(rows), all_results=rows)
            if name == "往世乐土-已进入深层序列":
                return NS(hit=self.screen.deep)
            if name == "乐土自动-OCR":
                roi = override[name]["roi"]
                if self.screen.deep and roi == [470, 51, 650, 165]:
                    return NS(hit=bool(self.screen.header), all_results=self.screen.header)
                self.assertEqual(roi, [400, 527, 870, 82] if self.screen.deep else [744, 617, 533, 92])
                return NS(hit=bool(self.screen.buttons), all_results=self.screen.buttons)
            if name == "往世乐土-已进入三位导航界面":
                return NS(hit=self.screen.team)
            home, rows = getattr(self.screen, "home", False), self.screen.modal
        else:
            home, rows = frame
        if name == "成功进入游戏主菜单":
            return NS(hit=home)
        self.assertEqual(name, "桌面退出-询问和按钮")
        return NS(hit=bool(rows), all_results=rows)

    def exit(self, *frames, argv=EXIT):
        self.frames = list(frames)
        return desktop.DesktopExit().run(self.ctx, argv)

    def after_show(self, complete=True):
        self.ctx.get_task_job = lambda: NS(job_id=301)
        self.ctx.tasker.get_task_detail = lambda n: NS(entry="特别演出-开始任务层") if n == 301 else None
        desktop.mark_show_status(self.ctx, False)
        if complete:
            desktop.mark_show_status(self.ctx, True)
        return NS(node_name="关闭游戏", task_detail=NS(entry="准备退出", task_id=302))

    def test_incomplete_show_blocks_exit_even_on_bridge_or_quit_dialog(self):
        for screen in (show_screen(*SHOW_LOBBY), (True, ()), (False, DIALOG)):
            self.assertFalse(self.exit(screen, argv=self.after_show(False)))
        self.controller.post_screencap.assert_not_called()
        self.assertFalse(self.events)
        self.close.assert_not_called()

    def test_show_status_only_for_adjacent_exit_on_same_tasker_once(self):
        desktop.mark_show_status(NS(), False)
        self.after_show(False)
        for wrong in (None, NS(entry="其他任务")):
            other = NS(get_task_detail=Mock(return_value=wrong))
            self.assertIsNone(desktop._take_show_status(other, 302))
        self.assertIsNone(desktop._take_show_status(self.ctx.tasker, 303))
        self.assertIs(desktop._take_show_status(self.ctx.tasker, 302), False)
        self.assertIsNone(desktop._take_show_status(self.ctx.tasker, 302))

    def test_failed_elysian_keeps_game_for_resume_even_after_ui_log(self):
        self.ctx.tasker.get_task_detail = {300: NS(entry="往世乐土-开始任务层", status=NS(succeeded=False)),
                                           301: NS(entry="自定义信息_为了防止重复所以名字长一点")}.get
        args = NS(node_name="关闭游戏", task_detail=NS(entry="准备退出", task_id=302))
        self.assertFalse(desktop.DesktopExit().run(self.ctx, args))
        self.window.assert_not_called()
        self.assertFalse(desktop._unfinished_elysian(self.ctx.tasker, 303))
        self.ctx.tasker.get_task_detail = {301: NS(entry="往世乐土-开始任务层", status=NS(succeeded=True))}.get
        self.assertFalse(desktop._unfinished_elysian(self.ctx.tasker, 302))

    def test_completed_show_on_bridge_uses_regular_exit_confirmation(self):
        self.close_at = 3
        self.assertTrue(self.exit(show_screen(text("补给"), text("特别演出大作战"), home=True),
                                  show_screen(*DIALOG, modal=DIALOG), argv=self.after_show()))
        self.close.assert_not_called()
        self.assertEqual([(e[0], e[1]) for e in self.events], [
            ("key_down", (27,)), ("key_up", (27,)), ("touch_down", (785, 434)), ("touch_up", ())])

    def test_real_show_task_numbers_include_recognition_and_alt_actions(self):
        # 本机实测首个任务号 200000001，紧接着的退出为 200000144。
        steps = (["特别演出-开始任务层"] + ["特别演出-OCR"] * 132
                 + ["桌面-按住Alt", "桌面-松开Alt"] * 3 + ["特别演出-舰桥"] * 4)
        self.ctx.get_task_job = lambda: NS(job_id=200000001)
        self.ctx.tasker.get_task_detail = lambda n: NS(entry=steps[n - 200000001])
        for status in (True, False):
            desktop.mark_show_status(self.ctx, status)
            self.assertIs(desktop._take_show_status(self.ctx.tasker, 200000144), status)
            self.assertIsNone(desktop._take_show_status(self.ctx.tasker, 200000144))
        desktop.mark_show_status(self.ctx, True)
        steps[91] = "其他任务"
        self.assertIsNone(desktop._take_show_status(self.ctx.tasker, 200000144))

    def test_completed_show_can_close_from_stable_menu_without_other_input(self):
        for words in (SHOW_LOBBY, SHOW_MENU, SHOW_HUB):
            with self.subTest(words=words):
                self.close_at = self.now + 2
                self.close.reset_mock()
                self.controller.post_screencap.reset_mock()
                self.assertTrue(self.exit(show_screen(*words), argv=self.after_show()))
                self.assertEqual(self.controller.post_screencap.call_count, 2)
                self.close.assert_called_once_with(WINDOW)
        self.assertFalse(self.events)

    def test_show_quota_alone_or_active_round_never_authorizes_close(self):
        self.assertFalse(self.exit(show_screen(*SHOW_LOBBY)))
        for invalid in (
            show_screen(text("200/200", 1120, 585)),
            show_screen(*SHOW_LOBBY[1:]),
            show_screen(*SHOW_LOBBY[:-1], text("继续对战", 1132, 664)),
            show_screen(*SHOW_LOBBY, text("选择专属戏注", 640, 70), home=True),
            show_screen(*SHOW_LOBBY, text("轮次", 620, 130), modal=DIALOG),
            show_screen(*SHOW_LOBBY, text("活力值结算", 620, 240)),
            show_screen(*SHOW_MENU, modal=(NO, YES)),
            show_screen(*SHOW_HUB[:-1], text("领取", 1113, 414), home=True),
            show_screen(*SHOW_MENU, text("积分变化", 605, 418), home=True),
            show_screen(),
        ):
            self.assertFalse(self.exit(show_screen(*SHOW_LOBBY), invalid, argv=self.after_show()))
        self.close.assert_not_called()
        self.assertFalse(self.events)

    def test_only_explicit_exit_entry_may_close(self):
        for arg in (None, NS(node_name="关闭游戏", task_detail=NS(entry="往世乐土")),
                    NS(node_name="准备退出", task_detail=NS(entry="准备退出"))):
            self.assertFalse(self.exit(prep(*PICKER), argv=arg))
        self.controller.post_screencap.assert_not_called()
        self.close.assert_not_called()

    def test_stuck_roster_two_frames_close_window_without_clicking_start(self):
        self.close_at = 3
        self.assertTrue(self.exit(prep(*PICKER), prep(*PICKER)))
        self.close.assert_called_once_with(WINDOW)
        self.assertEqual(self.controller.post_screencap.call_count, 2)
        self.assertGreaterEqual(self.now, self.close_at)
        self.assertFalse(self.events)

    def test_defeat_closes_without_retry_or_settlement(self):
        self.close_at = 2
        self.assertTrue(self.exit(prep(RETRY, SETTLE, grid=False, modal=(SCORE,))))
        self.assertEqual(self.controller.post_screencap.call_count, 2)
        self.close.assert_called_once_with(WINDOW)
        self.assertFalse(self.events)

    def test_defeat_requires_both_buttons_score_and_two_unobscured_frames(self):
        defeat = prep(RETRY, SETTLE, grid=False, modal=(SCORE,))
        for invalid in (prep(RETRY, SETTLE), prep(RETRY, modal=(SCORE,)),
                        prep(SETTLE, modal=(SCORE,)), prep(RETRY, SETTLE, modal=(SCORE, NO)),
                        prep(RETRY, SETTLE, modal=(text("挑战得分", 400, 380),)),
                        prep(RETRY, SETTLE, modal=(text("是否直接结算？"), SCORE, YES))):
            self.assertFalse(self.exit(defeat, invalid))
        self.close.assert_not_called()
        self.assertFalse(self.events)

    def test_team_requires_navigation_template_and_start(self):
        self.close_at = 2
        self.assertTrue(self.exit(prep(START, grid=False, team=True)))
        self.close.assert_called_once_with(WINDOW)
        self.assertFalse(self.events)

    def test_deep_sequence_exit_without_clicking_any_battle_button(self):
        self.close_at = 2
        self.assertTrue(self.exit(deep_screen(*DEEP_BAR), deep_screen(*DEEP_BAR)))
        self.assertEqual(self.controller.post_screencap.call_count, 2)
        self.close.assert_called_once_with(WINDOW)
        self.assertFalse(self.events)

    def test_reset_signin_two_frames_close_without_claiming_or_dismissing(self):
        signin = prep(grid=False)
        signin.signin = True
        self.close_at = 2
        self.assertTrue(self.exit(signin, signin))
        self.assertEqual(self.controller.post_screencap.call_count, 2)
        self.close.assert_called_once_with(WINDOW)
        self.assertFalse(self.events)

    def test_reset_signin_transition_or_confirmation_does_not_close(self):
        signin = prep(grid=False)
        signin.signin = True
        covered = prep(grid=False, modal=(text("是否领取？"), YES))
        covered.signin = True
        self.assertFalse(self.exit(signin, prep(grid=False)))
        self.assertFalse(self.exit(covered))
        self.close.assert_not_called()
        self.assertFalse(self.events)

    def test_traditional_deep_sequence_without_reduced_option(self):
        self.close_at = 2
        self.assertTrue(self.exit(deep_screen(
            text("預計通關積分", 520, 555), text("開始戰鬥", 1130, 565),
            header=(text("本期剩餘時間 04 天", 560, 90),))))
        self.close.assert_called_once_with(WINDOW)
        self.assertFalse(self.events)

    def test_deep_sequence_incomplete_or_obscured_frames_are_not_enough(self):
        menu = deep_screen(*DEEP_BAR)
        menu.image[260:520, 600:840] = 255
        valid = deep_screen(*DEEP_BAR)
        for i, invalid in enumerate((
                menu, prep(*DEEP_BAR, grid=False, header=(PERIOD,)),
                deep_screen(*DEEP_BAR, header=()), deep_screen(DEEP_START), deep_screen(ESTIMATE),
                deep_screen(ESTIMATE, START), deep_screen(*DEEP_BAR, DEEP_START),
                deep_screen(text("预计通关积分开始战斗", 880, 563)),
                deep_screen(*DEEP_BAR, header=(PERIOD, text("关卡效果变化", 653, 90))),
                deep_screen(*DEEP_BAR, header=(PERIOD, text("當前挑戰進度", 780, 162))),
                deep_screen(*DEEP_BAR, modal=(text("是否继续挑战？"), YES)),
                deep_screen(*DEEP_BAR, modal=(text("直接結算", 797, 530),)))):
            with self.subTest(i=i):
                self.assertFalse(self.exit(valid, invalid, valid, (False, ())))
        self.close.assert_not_called()
        self.assertFalse(self.events)

    def test_incomplete_changed_or_obscured_preparation_never_closes(self):
        for i, (first, second) in enumerate((
                (prep(*PICKER), (False, ())), (prep(*PICKER), None),
                (prep(*PICKER), prep(START, team=True)), (prep(*PICKER, grid=False),)*2,
                (prep(CONFIRM_TEAM),)*2, (prep(DETAILS),)*2, (prep(START),)*2,
                (prep(team=True),)*2, (prep(DETAILS, text("确定队伍", 940, 663)),)*2,
                (prep(*PICKER, modal=(text("是否退出战斗？"), NO, YES)),)*2,
                (prep(*PICKER, modal=(QUESTION,)),)*2,
                (prep(*PICKER, modal=(text("战斗暂停"),)),)*2,
                (prep(*PICKER, modal=(text("是", 785, 434),)),)*2,
                ((True, (text("是否购买？"), NO, YES)),)*2)):
            with self.subTest(case=i):
                self.assertFalse(self.exit(first, second, (False, ())))
        self.assertFalse(self.events)
        self.close.assert_not_called()

    def test_recheck_same_foreground_process_and_stop_before_close(self):
        for check, value in ((self.focus, False), (self.pid, 8765), (self.window, WINDOW+1),
                             (self.window, None), (None, True)):
            with self.subTest(value=value):
                def recognize(name, frame, override=None):
                    if name == "乐土自动-OCR" and len(self.frames) == 1:
                        if check is None:
                            self.ctx.tasker.stopping = True
                        else:
                            check.return_value = value
                    return self.recognize(name, frame, override)
                self.ctx.run_recognition = recognize
                old = check.return_value if check else None
                self.assertFalse(self.exit(prep(*PICKER), prep(*PICKER), prep(*PICKER)))
                if check:
                    check.return_value = old
                self.close.assert_not_called()
        self.assertFalse(self.events)

    def test_close_request_and_timeout_are_not_success(self):
        for posted in (False, True):
            self.close.reset_mock()
            self.close.return_value = posted
            self.assertFalse(self.exit(prep(*PICKER)))
            self.close.assert_called_once_with(WINDOW)
        self.assertFalse(self.events)

    def test_stopped_while_waiting_for_close_no_further_input(self):
        self.close.side_effect = lambda _: setattr(self.ctx.tasker, "stopping", True) or True
        self.assertFalse(self.exit(prep(*PICKER), prep(*PICKER), (False, DIALOG)))
        self.close.assert_called_once_with(WINDOW)
        self.assertFalse(self.events)

    def test_close_may_trigger_only_a_verified_quit_dialog(self):
        self.close_at = 11
        self.assertTrue(self.exit(prep(*PICKER), prep(*PICKER), (False, DIALOG)))
        self.close.assert_called_once_with(WINDOW)
        self.assertEqual([(e[0], e[1]) for e in self.events], [
            ("touch_down", (785, 434)), ("touch_up", ())])

    def test_failed_press_only_falls_back_on_a_second_verified_frame(self):
        for method, screen in (("post_key_down", (True, ())), ("post_touch_down", (False, DIALOG))):
            with self.subTest(method=method):
                down = getattr(self.controller, method)
                down.side_effect = lambda *args: NS(wait=lambda: NS(succeeded=False))
                self.assertFalse(self.exit(screen, (False, ())))
                self.close.assert_not_called()
                self.close_at = self.now + 2
                self.assertTrue(self.exit(screen))
                self.close.assert_called_once_with(WINDOW)
                self.assertEqual(down.call_count, 2)
                self.assertFalse(self.events)
                self.close.reset_mock()
                self.close_at = float("inf")

    def test_no_fallback_when_confirmation_changes_to_unrelated_dialog(self):
        self.assertFalse(self.exit((False, DIALOG), (False, DIALOG),
                                   (False, DIALOG), (True, (text("是否退出战斗？"), YES))))
        self.close.assert_not_called()
        self.assertEqual([e[0] for e in self.events], ["touch_down", "touch_up"] * 2)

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
        self.close.assert_not_called()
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
        self.close.assert_called_once_with(WINDOW)
        self.assertEqual([e[0] for e in self.events], ["touch_down", "touch_up"] * 2)
        self.assertGreaterEqual(self.events[2][2] - self.events[1][2], 8)

    def test_escape_is_bounded_and_only_sent_on_bridge(self):
        self.assertFalse(self.exit((False, ()), (True, ())))
        self.close.assert_called_once_with(WINDOW)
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
        self.close.assert_not_called()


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

    def test_non_bridge_800_is_not_an_ending_crystal_balance(self):
        for home in (None, NS(hit=False)):
            with self.subTest(home=home):
                ctx = Mock()
                image = object()
                ctx.tasker.controller.post_screencap.return_value.wait.return_value.get.return_value = image
                ctx.get_node_object.return_value = NS(focus={"start_crystal": "3500"})
                ctx.run_recognition.side_effect = [home, NS(hit=True, best_result=text("800", 1130, 36))]
                self.assertTrue(Notice().run(ctx, NS(custom_action_param='{"action":"show_crystal"}')).success)
                ctx.run_recognition.assert_called_once_with("成功进入游戏主菜单", image)
                ctx.run_task.assert_not_called()

    def test_missing_crystal_counts_never_block_exit_or_report_fake_profit(self):
        argv = NS(custom_action_param=json.dumps({"action": "show_crystal"}))
        for resource, end in ((None, "900"), (NS(focus=None), "900"), (NS(focus={}), "900"),
                              (NS(focus={"start_crystal": None}), "900"),
                              (NS(focus={"start_crystal": "700"}), ""),
                              (NS(focus={"start_crystal": "700"}), None)):
            with self.subTest(resource=resource, end=end):
                ctx = Mock()
                ctx.get_node_object.return_value = resource
                result = NS(hit=bool(end), best_result=text(end)) if end is not None else None
                ctx.run_recognition.side_effect = [NS(hit=True), result]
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
        image = object()
        capture = ctx.tasker.controller.post_screencap
        capture.return_value.wait.return_value.get.return_value = image
        ctx.get_node_object.return_value = NS(focus={"start_crystal": "0"})
        ctx.run_recognition.side_effect = [NS(hit=True), NS(hit=True, best_result=text("40"))]
        self.assertTrue(Notice().run(ctx, NS(custom_action_param='{"action":"show_crystal"}')).success)
        capture.assert_called_once_with()
        self.assertEqual(ctx.run_recognition.call_args_list, [
            call("成功进入游戏主菜单", image), call("识别水晶", image)])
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
