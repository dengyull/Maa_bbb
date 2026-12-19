"""用本机竞拍实测的 OCR 行回放每日流程，不连接控制器。"""
import unittest
from datetime import timedelta
from unittest.mock import Mock, call, patch

import numpy as np

from agent.custom.action.AuctionDaily import AuctionDaily, Daily, NavigationError, progress
from agent.custom.utils.AuctionBid import Digits
from agent.custom.utils.AuctionKeypad import keys
from agent.custom.utils.ShowRound import Screen


def screen(*rows):
    return Screen([{"text": text, "box": [x - 5, y - 5, 10, 10]} for text, x, y in rows])


def hall(fee="5000", venue="跳蚤市场"):
    return screen(("槌定暴富!", 183, 30), ("总资金", 1131, 64), ("159.62万", 1203, 96),
                  (venue, 213, 523), ("入场消耗", 1030, 593), (fee, 1215, 592),
                  ("开始匹配", 1116, 666), ("任务", 217, 685), ("15/300", 304, 683))


TASKS = (("活动任务", 638, 80), ("每日任务", 209, 148))
BRIDGE = screen(("活动", 156, 186), ("出击", 1174, 355))
CHECK = ("查看每日竞拍进度", 217, 646)
CLOSE = ("关闭每日任务", 1233, 74)
START = ("开始匹配", 1116, 666)
LEAVE = ("离开竞拍大厅", 50, 33)
FINISHED = screen(*TASKS, ("1/1", 560, 175), ("今日完成1次竞拍对局", 470, 214),
                  ("2/2", 560, 308), ("今日完成2次竞拍对局", 472, 348),
                  ("已完成", 1100, 209), ("已完成", 1099, 343), ("已完成", 1099, 457),
                  ("完成", 1108, 588), ("2/2", 559, 576), ("30/300", 109, 599))
RESULT = screen(("竞拍结束", 639, 59), ("结算评价", 602, 475), ("分红收益", 604, 588),
                ("400,000", 641, 255), ("169,000", 639, 345), ("-231,000", 629, 435),
                ("+57,750", 622, 633), ("退出", 1115, 613))
INTRO = (("「灯」", 692, 277), ("能把少数几件藏品看得彻底", 785, 317),
         ("灯下无影", 704, 366), ("随机完整揭示3件藏品", 747, 404))
DISMISS = ("关闭搭档介绍", 495, 56)


def tasks(count, *rows):
    # 两项每日奖励共用对局进度，领奖后任务顺序会变。
    return screen(*TASKS, ("今日完成2次竞拍对局", 472, 214), (f"{count}/2", 559, 175),
                  ("今日完成2次竞拍对局", 472, 348), (f"{count}/2", 560, 309),
                  ("剩余：9/10次", 1098, 423), ("15/300", 108, 600), *rows)


class AuctionDailyTest(unittest.TestCase):
    def setUp(self):
        context = Mock()
        context.tasker.controller.info = {}
        self.home = context.run_recognition.return_value
        self.home.hit = False
        self.daily = Daily(context, Mock())

    def step(self, page):
        return self.daily.step(page, None)

    def settle(self):
        self.assertIsNone(self.step(RESULT))
        self.assertEqual(self.step(RESULT), ("离开结算", 1115, 613))
        self.assertEqual(self.step(hall()), CHECK)

    def assert_bridge_confirmed(self):
        self.home.hit = True
        for count in (1, 2):
            self.assertIsNone(self.step(BRIDGE))
            self.assertEqual(self.daily.home, count)

    def test_only_same_row_daily_counts_are_used(self):
        for count in range(3):
            self.assertEqual(progress(tasks(count)), count)
        unrelated = screen(*TASKS, ("今日完成1次竞拍对局", 470, 214), ("1/2", 559, 175),
                           ("今日完成2次竞拍对局", 472, 348), ("2/2", 1098, 309),
                           ("9/10", 560, 308), ("15/300", 560, 309))
        self.assertIsNone(progress(unrelated))
        self.assertIsNone(self.step(unrelated))

    def test_conflicting_counts_or_incomplete_claim_status_do_not_close_tasks(self):
        for page in (tasks(1, ("2/2", 560, 309)), tasks(2, ("已完成", 1099, 210))):
            self.assertIsNone(self.step(page))
            self.assertFalse(self.daily.done)
            self.assertIsNone(self.daily.progress)

    def test_low_reading_cannot_override_completed_rows_or_prior_progress(self):
        markers = (("已完成", 1100, 209), ("已完成", 1099, 343), ("完成", 1099, 457))
        self.assertIsNone(self.step(tasks(1, *markers)))
        self.assertEqual(self.step(hall()), CHECK)
        self.assertEqual(self.step(tasks(1)), CLOSE)
        self.assertIsNone(self.step(tasks(0)))
        self.assertEqual(self.daily.progress, 1)
        self.assertEqual(self.step(FINISHED), CLOSE)
        self.assertEqual(self.step(hall()), LEAVE)
        self.assertEqual(self.daily.games, 0)

    @patch("agent.custom.action.AuctionDaily.Logger")
    @patch("agent.custom.action.AuctionDaily.datetime")
    @patch("agent.custom.action.AuctionDaily.Daily")
    def test_server_closing_time_skips_without_opening_game(self, runner, clock, logger):
        self.assertEqual(AuctionDaily.CLOSE.utcoffset(), timedelta(hours=8))
        clock.now.return_value = AuctionDaily.CLOSE - timedelta(seconds=1)
        runner.return_value.run.return_value = False
        self.assertFalse(AuctionDaily().run(None, None))
        runner.return_value.run.assert_called_once()
        clock.now.assert_called_once_with(AuctionDaily.CLOSE.tzinfo)
        runner.reset_mock()
        clock.now.return_value = AuctionDaily.CLOSE
        self.assertTrue(AuctionDaily().run(None, None))
        runner.assert_not_called()

    def test_win32_daily_requires_the_original_game_process(self):
        context = Mock()
        context.tasker.stopping = False
        context.tasker.controller.info = {"type": "win32", "hwnd": 123}
        with (patch("agent.custom.action.DesktopExit.game_window", return_value=123),
              patch("agent.custom.action.DesktopExit.window_pid", return_value=67) as pid,
              patch("agent.custom.utils.ElysianFocus._visible", return_value=True)):
            job = Daily(context, Mock())
            pid.return_value = 92
            with self.assertRaisesRegex(RuntimeError, "窗口已变化"):
                job.press(10, 20)
        context.tasker.controller.post_touch_down.assert_not_called()

    def test_zero_requires_two_separate_verified_matches(self):
        self.assertEqual(self.step(hall()), CHECK)
        for count in (0, 1):
            self.assertEqual(self.step(tasks(count)), CLOSE)
            self.assertEqual(self.step(hall()), START)
            self.assertIsNone(self.step(hall()))  # 匹配动画前大厅仍可见
            self.assertEqual(self.daily.games, count + 1)
            self.settle()
        self.assertEqual(self.step(FINISHED), CLOSE)
        self.assertEqual(self.step(hall()), LEAVE)
        self.assertEqual(self.daily.games, 2)

    @patch("agent.custom.action.AuctionDaily.time.sleep")
    def test_two_five_round_matches_allow_one_extra_intelligence_confirmation(self, _):
        self.daily.press = Mock()
        for count in (0, 1):
            self.assertEqual(self.step(tasks(count)), CLOSE)
            self.assertEqual(self.step(hall()), START)
            self.step(screen(("竞拍时刻", 150, 33)))
            for turn in range(1, 6):
                self.daily.move(("选择情报", 220, 504))
                self.daily.move(("确认情报", 640, 651))
                if count == 0 and turn == 3:
                    self.daily.move(("确认情报", 640, 651))
            self.settle()
        self.assertEqual(self.daily.press.call_count, 21)
        self.assertEqual(self.step(FINISHED), CLOSE)
        self.assertEqual(self.daily.games, 2)

    @patch("agent.custom.action.AuctionDaily.time.sleep")
    def test_per_match_total_and_consecutive_guards_still_apply(self, _):
        self.daily.press = Mock()
        self.step(tasks(0))
        self.step(hall())
        self.step(screen(("竞拍时刻", 150, 33)))
        for _ in range(10):
            self.daily.move(("选择情报", 220, 504))
            self.daily.move(("确认情报", 640, 651))
        with self.assertRaises(NavigationError):
            self.daily.move(("选择情报", 220, 504))
        for _ in range(3):
            self.daily.move(("沿用上次出价", 840, 465))
        with self.assertRaises(NavigationError):
            self.daily.move(("沿用上次出价", 840, 465))
        self.assertEqual(self.daily.press.call_count, 23)

    @patch("agent.custom.action.AuctionDaily.time.sleep")
    def test_full_keypress_includes_trailing_four_zeroes(self, _):
        self.daily.press = Mock()
        self.daily.move(Digits(120000, keys(120000)))
        self.assertEqual(self.daily.press.call_args_list,
                         [call(436, 303, .21), call(572, 303, .21), call(708, 549, .21)])

    def test_one_match_then_claim_and_recheck(self):
        self.assertEqual(self.step(tasks(1)), CLOSE)
        self.assertEqual(self.step(hall()), START)
        self.settle()
        pending = tasks(2, ("领取", 1099, 210), ("领取", 1099, 324))
        self.assertEqual(self.step(pending), ("领取每日奖励", 1099, 210))
        dialog = screen(("活动任务", 638, 80), ("领取奖励", 638, 154), ("确定", 638, 543))
        self.assertEqual(self.step(dialog), ("关闭每日奖励", 640, 544))
        self.assertFalse(self.daily.done)
        self.assertEqual(self.step(FINISHED), CLOSE)
        self.assertEqual(self.step(hall()), LEAVE)
        self.assertEqual(self.daily.games, 1)

    def test_progress_must_increase_before_rematching(self):
        self.assertEqual(self.step(tasks(1)), CLOSE)
        self.assertEqual(self.step(hall()), START)
        self.settle()
        for count in (1, 0):
            self.assertIsNone(self.step(tasks(count)))
            self.assertEqual(self.step(hall()), CHECK)
            self.assertEqual(self.daily.games, 1)
        self.assertEqual(self.step(FINISHED), CLOSE)
        self.assertEqual(self.step(hall()), LEAVE)

    def test_resuming_on_results_rechecks_progress_without_an_entry_fee(self):
        self.settle()
        self.assertEqual(self.step(FINISHED), CLOSE)
        self.assertEqual(self.step(hall()), LEAVE)
        self.assertEqual(self.daily.games, 0)

    @patch("agent.custom.action.AuctionDaily.time.sleep")
    def test_exit_space_rechecks_results_and_releases_key_once(self, _):
        self.daily.ctrl.info = {"type": "win32", "keyboard_method": 1}
        self.daily.context.tasker.stopping = False
        self.daily.press = Mock()
        self.daily.observe = Mock(return_value=(None, RESULT))
        self.step(tasks(1))
        self.step(hall())
        self.assertIsNone(self.step(RESULT))
        self.daily.move(self.step(RESULT))
        self.daily.press.assert_called_once_with(1115, 613, .21)
        self.daily.ctrl.post_key_down.assert_not_called()
        self.daily.move(self.step(RESULT))
        self.daily.observe.assert_called_once()
        self.daily.ctrl.post_key_down.assert_called_once_with(32)
        self.daily.ctrl.post_key_up.assert_called_once_with(32)
        self.assertEqual(self.step(hall()), CHECK)

    @patch("agent.custom.action.AuctionDaily.time.sleep")
    def test_result_resume_never_sends_space_to_lobby_or_dialog(self, _):
        self.daily.ctrl.info = {"type": "win32", "keyboard_method": 1}
        self.daily.context.tasker.stopping = False
        self.daily.press = Mock()
        dialog = screen(*RESULT.lines, ("确定", 630, 550))
        self.assertIsNone(self.step(RESULT))
        self.assertIsNone(self.step(dialog))
        self.assertIsNone(self.step(RESULT))
        self.daily.observe = Mock(return_value=(None, hall()))
        self.daily.move(self.step(RESULT))
        self.daily.ctrl.post_key_down.assert_not_called()
        self.daily.press.assert_not_called()
        self.assertEqual(self.step(hall()), CHECK)
        self.assertEqual(self.daily.games, 0)

    def test_unknown_page_and_unrelated_popup_are_ignored(self):
        for page in (screen(), screen(("开始匹配", 1116, 666), ("5000", 1215, 592)),
                     screen(("领取奖励", 638, 154), ("确定", 638, 543)),
                     screen(("点击空白处关闭", 638, 662))):
            self.assertIsNone(self.step(page))
        self.assertEqual(self.step(screen(*TASKS, ("资金任务", 227, 281))), ("切换每日任务", 212, 149))
        self.assertEqual(self.daily.games, 0)

    def test_fee_and_venue_must_both_match(self):
        self.assertEqual(self.step(tasks(1)), CLOSE)
        for fee in ("50000", ""):
            self.assertEqual(self.step(hall(fee)), ("选择跳蚤市场", 214, 526))
        self.assertIsNone(self.step(hall("50000", "安禾信拍")))
        with self.assertRaises(RuntimeError):
            self.step(hall(venue="安禾信拍"))
        self.assertEqual(self.daily.games, 0)

    def test_hall_behind_dialog_never_matches_or_consumes_an_attempt(self):
        self.assertEqual(self.step(tasks(1)), CLOSE)
        for label in ("提示", "确认", "取消", "-DIALOG", "领取奖励", "点击空白处关闭", "活动任务"):
            with self.subTest(label=label):
                self.assertIsNone(self.step(screen(*hall().lines, (label, 640, 390))))
                self.assertEqual(self.daily.games, 0)
                self.assertIsNone(self.daily.match)
        self.assertEqual(self.step(hall()), START)
        self.assertEqual(self.daily.games, 1)

    def test_new_partner_after_settlement_preserves_progress_guard(self):
        dark = np.full((720, 1280, 3), 31, dtype=np.uint8)
        light = np.full_like(dark, 235)
        popup = screen(*hall().lines, *INTRO)
        self.assertEqual(self.step(tasks(1)), CLOSE)
        self.assertEqual(self.step(hall()), START)
        self.assertIsNone(self.step(RESULT))
        self.assertEqual(self.step(RESULT)[0], "离开结算")
        self.assertEqual(self.daily.step(popup, dark), DISMISS)
        self.assertEqual(self.daily.before, 1)
        self.assertIsNone(self.daily.progress)
        self.assertIsNone(self.daily.step(hall(), dark))
        self.assertEqual(self.daily.step(hall(), light), CHECK)
        self.assertIsNone(self.step(tasks(1)))
        self.assertEqual(self.step(hall()), CHECK)
        self.assertEqual(self.step(FINISHED), CLOSE)
        self.assertEqual(self.step(hall()), LEAVE)
        self.assertEqual(self.daily.games, 1)
        self.assert_bridge_confirmed()

    def test_partner_intro_drops_cached_permission_to_match(self):
        dark = np.full((720, 1280, 3), 31, dtype=np.uint8)
        self.assertEqual(self.step(tasks(0)), CLOSE)
        other = (("松雀", 695, 277), ("竞拍搭档介绍", 785, 317),
                 ("掐指一算", 704, 366), ("随机揭示5件藏品的轮廓和品质", 811, 404))
        for rows in (INTRO, other):
            self.assertEqual(self.daily.step(screen(*hall().lines, *rows), dark), DISMISS)
        self.assertEqual(self.step(hall()), CHECK)
        self.assertEqual(self.daily.games, 0)
        self.assertEqual(self.step(FINISHED), CLOSE)
        self.assertEqual(self.step(hall()), LEAVE)

    def test_partner_requires_full_intro_dimmed_hall_and_no_dialog(self):
        dark = np.full((720, 1280, 3), 31, dtype=np.uint8)
        light = np.full_like(dark, 235)
        self.assertEqual(self.step(tasks(1)), CLOSE)
        for rows in (INTRO, (*hall().lines, *INTRO[:-1]),
                     (*hall().lines, *INTRO, ("确定", 640, 544)),
                     (*hall().lines, *INTRO, ("领取奖励", 640, 155))):
            self.assertIsNone(self.daily.step(screen(*rows), dark))
        self.assertIsNone(self.daily.step(screen(*hall().lines, *INTRO), light))
        self.assertEqual(self.daily.games, 0)

    def test_partner_during_error_return_does_not_restart_task(self):
        self.daily.return_only = True
        dark = np.full((720, 1280, 3), 31, dtype=np.uint8)
        self.assertEqual(self.daily.step(screen(*hall().lines, *INTRO), dark), DISMISS)
        self.assertEqual(self.step(hall()), LEAVE)
        self.assertTrue(self.daily.return_only)
        self.assertFalse(self.daily.done)

    @patch("agent.custom.action.AuctionDaily.time.sleep")
    def test_match_rechecks_hall_and_sends_only_one_input(self, _):
        self.daily.ctrl.info = {"type": "win32", "keyboard_method": 1}
        self.daily.context.tasker.stopping = False
        self.daily.press = Mock()
        page = screen(*hall().lines, ("Space", 1115, 703))
        self.daily.observe = Mock(return_value=(None, page))
        self.assertEqual(self.step(tasks(1)), CLOSE)
        self.daily.move(self.step(page))
        self.daily.ctrl.post_key_down.assert_called_once_with(32)
        self.daily.ctrl.post_key_up.assert_called_once_with(32)
        self.daily.press.assert_not_called()
        self.assertIsNone(self.step(page))
        self.assertEqual(self.daily.games, 1)

    @patch("agent.custom.action.AuctionDaily.time.sleep")
    def test_match_recheck_blocks_changed_venue_or_overlay(self, _):
        self.daily.ctrl.info = {"type": "win32", "keyboard_method": 1}
        self.daily.context.tasker.stopping = False
        self.daily.press = Mock()
        for page in (hall("50000"), hall(venue="安禾信拍"), screen(*hall().lines, *INTRO),
                     screen(*hall().lines, ("取消", 600, 580)), RESULT):
            self.daily.observe = Mock(return_value=(None, page))
            with self.assertRaises(NavigationError):
                self.daily.start_match()
        self.daily.ctrl.post_key_down.assert_not_called()
        self.daily.press.assert_not_called()
        self.daily.observe = Mock(return_value=(None, hall()))
        self.daily.start_match()
        self.daily.press.assert_called_once_with(1116, 666, .21)
        self.daily.ctrl.post_key_down.assert_not_called()

    def test_daily_limit_prevents_a_third_match(self):
        self.daily.games = 2
        self.assertEqual(self.step(tasks(1)), CLOSE)
        with self.assertRaises(RuntimeError):
            self.step(hall())
        self.assertEqual(self.daily.games, 2)

    def test_bridge_round_trip_via_activity_list_skips_completed_day(self):
        menu = (("主菜单", 247, 33), ("槌定暴富!", 140, 128), ("前往活动", 1142, 300))
        auction = screen(*menu, ("一槌定暴富!", 450, 134))
        self.home.hit = True
        self.assertEqual(self.step(BRIDGE), ("打开活动", 96, 186))
        self.home.hit = False
        self.assertEqual(self.step(screen(*menu, ("特别演出", 371, 117))), ("选择一槌定暴富", 140, 128))
        self.assertEqual(self.step(auction), ("进入一槌定暴富", 1142, 300))
        self.assertEqual(self.step(hall()), CHECK)
        self.assertEqual(self.step(FINISHED), CLOSE)
        self.assertEqual(self.step(hall()), LEAVE)
        self.assertEqual(self.step(auction), ("返回舰桥", 247, 33))
        self.assert_bridge_confirmed()
        self.assertEqual(self.daily.games, 0)

    def test_hall_between_bridge_frames_restarts_confirmation(self):
        self.assertEqual(self.step(FINISHED), CLOSE)
        self.home.hit = True
        self.assertIsNone(self.step(BRIDGE))
        self.assertEqual(self.daily.home, 1)
        self.home.hit = False
        self.assertEqual(self.step(hall()), LEAVE)
        self.assertEqual(self.daily.home, 0)
        self.assert_bridge_confirmed()

    def test_complete_day_returns_via_home_without_reentering(self):
        cards = screen(("Home", 200, 73), ("挑战", 726, 103), ("活动", 902, 104),
                       ("槌定暴富!", 361, 373), ("特别演出大作战", 848, 373))
        self.assertEqual(self.step(cards), ("进入一槌定暴富", 361, 373))
        self.assertEqual(self.step(FINISHED), CLOSE)
        self.assertEqual(self.step(hall()), LEAVE)
        self.assertEqual(self.step(cards), ("返回舰桥", 203, 40))
        self.assertIsNone(self.step(BRIDGE))
        self.assertEqual(self.daily.home, 0)
        self.home.hit = True
        self.assertIsNone(self.step(BRIDGE))
        self.assertEqual(self.daily.home, 1)
        self.assertIsNone(self.step(screen(("活动", 156, 186))))
        self.assertEqual(self.daily.home, 0)
        self.assert_bridge_confirmed()
        self.assertEqual(self.daily.games, 0)

    def test_dialog_on_bridge_interrupts_confirmation(self):
        self.assertEqual(self.step(FINISHED), CLOSE)
        self.home.hit = True
        self.assertIsNone(self.step(BRIDGE))
        self.assertEqual(self.daily.home, 1)
        covered = screen(("活动", 156, 186), ("出击", 1174, 355), ("确认", 640, 510))
        self.assertIsNone(self.step(covered))
        self.assertEqual(self.daily.home, 0)
        self.assert_bridge_confirmed()

    def test_failed_navigation_only_exits_and_preserves_failure(self):
        # 无法确认低价场时不匹配。返程即使再看到奖励或大厅，也只允许退出。
        self.home.hit = True
        self.daily.context.tasker.stopping = False
        menu = screen(("主菜单", 247, 33), ("槌定暴富!", 140, 128), ("前往活动", 1142, 300))
        pages = (BRIDGE, menu, hall(), tasks(1), hall(venue="安禾信拍"),
                 tasks(1, ("领取", 1099, 210)), hall(), menu, BRIDGE, BRIDGE)
        self.daily.observe = Mock(side_effect=[(None, s) for s in pages])
        self.daily.move = Mock()
        with patch("agent.custom.action.AuctionDaily.time.sleep"):
            self.assertFalse(self.daily.run())
        self.assertEqual(self.daily.home, 2)
        self.assertEqual(self.daily.games, 0)
        self.assertEqual(self.daily.move.call_args_list, [
            call(("打开活动", 96, 186)), call(("选择一槌定暴富", 140, 128)), call(CHECK),
            call(CLOSE), call(CLOSE), call(LEAVE), call(("返回舰桥", 247, 33)),
        ])
