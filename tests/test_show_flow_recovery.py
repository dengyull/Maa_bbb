"""回放切页和重复帧，检查继续原局、精简备战和结算退场的边界。"""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from test_show_runner import lobby, runner, words

from agent.custom.action.SpecialShowDaily import ShowRunner, StopShow


def resume(score, x=1130):
    return words(
        ("夺幕同台", 640, 191),
        ("对战记录", 835, 668),
        ("继续对战", x, 669),
        (f"当前积分 {score}", 220, 582),
        ("今日上限", 1106, 587),
        ("200/200", 1220, 587),
    )


def quota():
    return words(
        ("主菜单", 247, 33),
        ("特别演出大作战", 155, 112),
        ("好戏开场", 158, 211),
        ("前往活动", 1143, 300),
        ("久经舞台", 346, 504),
        ("领取", 1141, 564),
    )


class SpecialShowRecoveryTests(unittest.TestCase):
    def test_no_second_start_when_unsettled_lobby_reappears(self):
        job = runner()
        job.in_game, job.lobby_score = True, 0
        for frame in (lobby("0/200", 0), resume(5), resume(5), resume("?"), resume(0), resume(0, 1072)):
            job.screen = frame
            job.count += 1
            job.menu()
        job.click.assert_not_called()
        for _ in range(12):
            job.screen = resume(0, 1072)
            job.count += 1
            job.menu()
            job.pending = ""  # 即使回到棋盘后又进同一大厅，也不能重复接管。
        job.click.assert_called_once()
        self.assertEqual(job.click.call_args.args[0], (1072, 669))
        self.assertEqual(job.started, 0)

    def test_resume_requires_adjacent_frames_and_known_prior_score(self):
        job = runner()
        job.in_game, job.screen = True, resume(782)
        for i in (1, 2, 3):
            job.count = i
            job.menu()
        job.lobby_score = 782
        for i in (4, 6, 8):
            job.count = i
            job.menu()
        job.click.assert_not_called()

    def test_oscillating_shop_falls_back_and_resets_next_round(self):
        job = runner()
        for _ in range(5):
            for stage in ("board", "shop", "shop"):
                job.check_preparation(stage)
        self.assertEqual(job.shop_entries, 5)
        self.assertTrue(job.finish_preparation)
        job.screen = words(("刷新", 1100, 477))
        job.shop()
        self.assertTrue(job.shop_done)
        self.assertEqual(job.click.call_args.args[0], (1152, 671))
        job.reset_round()
        self.assertFalse(job.finish_preparation)
        self.assertEqual(job.prep_frames, 0)
        self.assertEqual(job.shop_entries, 0)

    def test_preparation_loop_is_bounded_but_fight_does_not_consume_it(self):
        job = runner()
        for _ in range(50):
            job.check_preparation("fight")
        self.assertEqual(job.prep_frames, 0)
        for _ in range(22):
            job.check_preparation("board")
            job.check_preparation("item")
        self.assertTrue(job.finish_preparation)
        with self.assertRaises(StopShow):
            for _ in range(21):
                job.check_preparation("board")

    def test_after_result_two_full_pages_skip_extra_visit_only_if_no_daily_reward(self):
        job = runner()
        job.recheck = True
        for frame in (
            lobby("200/200", 762),
            words(("特别演出大作战", 383, 144), ("200/200", 443, 399), ("夺幕同台", 477, 432)),
            quota(),
        ):
            job.screen = frame
            job.menu()
        self.assertEqual([c.args[0] for c in job.click.call_args_list], [(57, 34), (57, 34), (242, 35)])
        job.screen = words(("出击", 1160, 353))
        job.context.run_recognition.return_value = SimpleNamespace(hit=True)
        self.assertIs(job.menu(), True)

    def test_one_reading_does_not_shortcut_quota_or_claiming(self):
        job = runner()
        job.recheck = True
        for frame in (lobby("200/200", 157), quota()):
            job.screen = frame
            job.menu()
        self.assertEqual(job.click.call_args.args[0], (1143, 300))
        self.assertFalse(job.returning)
        job.recheck, job.post_full = True, 2
        job.screen = words(
            ("主菜单", 247, 33),
            ("特别演出大作战", 155, 112),
            ("好戏开场", 158, 211),
            ("每日胜场", 348, 350),
            ("夺幕同台", 460, 384),
            ("6/6", 463, 432),
            ("领取", 1150, 424),
        )
        job.menu()
        self.assertTrue(job.claiming)
        self.assertEqual(job.click.call_args.args[0], (1150, 424))

    def test_menu_cycle_goes_home_without_claiming_success(self):
        job = runner()
        for _ in range(8):
            job.check_navigation("menu-select")
            job.check_navigation("menu-quota")
        self.assertTrue(job.returning)
        job.screen = quota()
        job.menu()
        self.assertEqual(job.click.call_args.args[0], (242, 35))
        job.context.run_recognition.return_value = SimpleNamespace(hit=True)
        job.screen = words(("出击", 1160, 353))
        self.assertIs(job.menu(), False)

    def test_temporary_capture_failure_retries_without_action(self):
        job = runner()
        job.ctrl.post_screencap.return_value.wait.return_value.get.side_effect = [None, None, job.frame]
        self.assertEqual(ShowRunner.observe(job).rows, [])
        self.assertEqual(job.ctrl.post_screencap.call_count, 3)
        job.click.assert_not_called()

    def test_diagnostic_write_failure_does_not_interrupt_play(self):
        job = runner()
        job.trace = True
        job.ctrl.post_screencap.return_value.wait.return_value.get.return_value = job.frame
        with patch("pathlib.Path.write_text", side_effect=PermissionError()) as write:
            job.observe()
            job.observe()
        write.assert_called_once()
        self.assertFalse(job.trace)
        self.assertEqual(job.count, 2)

    def test_oscillating_unrecognised_frames_do_not_bypass_limits(self):
        job = runner()
        job.in_game = True
        for _ in range(50):
            job.check_preparation("runes")
            job.check_preparation(None)
        with self.assertRaises(StopShow):
            job.check_preparation("runes")
        job.reset_round()
        job.check_preparation(None)
        job.pending = "continue"
        job.lobby_frame, job.count = 190, 211
        with self.assertRaises(StopShow):
            job.check_preparation(None)
        job.click.assert_not_called()

    def test_paid_and_login_prompts_override_all_recovery(self):
        for label in ("消耗水晶", "购买次数", "重新登录", "退出游戏"):
            job = runner()
            job.CLOSE = job.CLOSE.replace(year=2099)
            job.observe = lambda: words((label, 670, 350), ("确认", 830, 521))
            job.finish_preparation = job.in_game = True
            with self.assertRaises(StopShow):
                job.play()
            job.click.assert_not_called()
