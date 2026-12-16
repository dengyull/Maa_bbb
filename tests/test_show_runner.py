"""仅模拟 Maa 控制器上的界面变化，确保任务不会在相邻帧重复开局。"""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from agent.custom.action.SpecialShowDaily import ShowRunner, SpecialShowDaily, StopShow
from agent.custom.utils.ShowBoard import enabled_slots, is_court
from agent.custom.utils.ShowMenu import event_hub
from agent.custom.utils.ShowRound import Screen


def words(*rows):
    return Screen([dict(text=t, box=[x - 25, y - 10, 50, 20]) for t, x, y in rows])


def lobby(count, score=973):
    return words(
        ("对战记录", 835, 668),
        ("开始对战", 1130, 669),
        (f"当前积分 {score}", 220, 582),
        ("今日上限", 1106, 587),
        (count, 1220, 587),
        ("夺幕同台", 640, 191),
    )


def runner():
    ctx = SimpleNamespace(
        tasker=SimpleNamespace(controller=Mock(), stopping=False), run_recognition=Mock(return_value=None)
    )
    with patch("pathlib.Path.mkdir"):
        job = ShowRunner(ctx, {})
    job.frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    job.log, job.wait, job.click = Mock(), Mock(), Mock()
    return job


class CallbackTests(unittest.TestCase):
    def test_only_explicit_completion_is_success(self):
        args = SimpleNamespace(custom_action_param={})
        for result in (None, False, True):
            with patch.object(ShowRunner, "play", return_value=result), patch("pathlib.Path.mkdir"):
                self.assertIs(SpecialShowDaily().run(runner().context, args), result is True)

    def test_log_sharing_violation_retries_without_breaking_play(self):
        from io import StringIO

        job = runner()
        job.logfile = Mock()
        stream = StringIO()
        job.logfile.open.side_effect = [PermissionError(), stream]
        with patch("time.sleep") as delay, patch("builtins.print") as output:
            ShowRunner.log(job, "回合结算")
        delay.assert_called_once()
        self.assertEqual(job.logfile.open.call_count, 2)
        self.assertIs(output.call_args_list[0].kwargs["file"], stream)

    def test_logging_failure_cannot_mask_an_aborted_game(self):
        args = SimpleNamespace(custom_action_param={})
        with (
            patch.object(ShowRunner, "play", side_effect=StopShow("未结算")),
            patch("pathlib.Path.mkdir"),
            patch("pathlib.Path.open", side_effect=PermissionError()),
            patch("time.sleep"),
            patch("builtins.print", side_effect=BrokenPipeError()),
        ):
            self.assertIs(SpecialShowDaily().run(runner().context, args), False)


class RunnerTests(unittest.TestCase):
    def test_retry_requires_unchanged_detected_score(self):
        for initial, subsequent, clicks in (
            (0, 0, 2),
            (9268, 9268, 2),
            (10, 11, 1),
            (502, "?", 1),
            ("?", "?", 1),
        ):
            with self.subTest(initial=initial, subsequent=subsequent):
                job = runner()
                job.screen = lobby("30/200", initial)
                job.menu()
                for i in range(1, 4):
                    job.count = i
                    job.screen = lobby("30/200", subsequent)
                    job.menu()
                self.assertEqual(job.click.call_count, clicks)

    def test_lobby_retries_are_spaced_and_bounded(self):
        job = runner()
        job.screen = lobby("40/200")
        clicks = []
        for i in range(1, 16):
            job.count = i
            previous = job.click.call_count
            job.menu()
            if job.click.call_count > previous:
                clicks.append(i)
                self.assertTrue(job.click.call_args.kwargs["retry"])
        self.assertEqual(clicks, [1, 4, 8])
        self.assertEqual(job.pending, "start")

    def test_lobby_retries_stop_on_button_or_scene_change(self):
        for changed in (
            words(
                ("对战记录", 835, 668),
                ("继续对战", 1130, 669),
                ("今日上限", 1106, 587),
                ("40/200", 1220, 587),
                ("夺幕同台", 640, 191),
            ),
            words(
                ("对战记录", 835, 668),
                ("开始对战", 1130, 669),
                ("今日上限", 1106, 587),
                ("40/200", 1220, 587),
            ),
        ):
            job = runner()
            job.screen = lobby("40/200")
            job.menu()
            job.screen = changed
            job.count = 3
            job.menu()
            job.screen = lobby("40/200")
            job.count = 7
            job.menu()
            job.click.assert_called_once()

    def test_daily_needing_wins_does_not_retry_after_button_disappears_at_cap(self):
        job = runner()
        job.needs_six = True
        visible = lobby("200/200", 1380)
        no_button = words(
            ("对战记录", 835, 668),
            ("夺幕同台", 640, 191),
            ("当前积分 8190", 220, 582),
            ("今日上限", 1106, 587),
            ("200/200", 1220, 587),
        )
        for i in range(1, 10):
            job.count = i
            job.screen = no_button if i == 2 else visible
            job.menu()
        job.click.assert_called_once()
        self.assertIsNone(job.lobby_button)

    def test_full_lobby_does_not_start_another_daily(self):
        job = runner()
        job.screen = lobby("200/200")
        job.menu()
        job.menu()
        self.assertTrue(job.returning)
        self.assertEqual(job.outcome, "满额")
        job.click.assert_not_called()

    def test_expired_event_skips_even_without_ocr(self):
        job = runner()
        with patch("agent.custom.action.SpecialShowDaily.datetime") as dt:
            dt.now.return_value = job.CLOSE
            self.assertTrue(job.play())
        job.click.assert_not_called()
        job.ctrl.post_screencap.assert_not_called()

    def test_daily_second_start_requires_time_to_finish(self):
        job = runner()
        job.started = 1
        job.start -= 21 * 60
        job.screen = lobby("160/200")
        job.menu()
        self.assertTrue(job.returning)
        job.click.assert_not_called()

    def test_even_fallback_returns_to_check_rewards_before_rematch(self):
        job = runner()
        job.recheck = job.hub_missing = True
        job.screen = lobby("160/200")
        job.menu()
        self.assertFalse(job.pending)
        self.assertLess(job.click.call_args.args[0][0], 200)

    def test_no_destructive_rune_when_ocr_sees_only_resets(self):
        job = runner()
        job.screen = words(
            ("选择专属戏注", 640, 56),
            ("剩余刷新次数", 640, 98),
            ("洗洗睡吧", 325, 355),
            ("大洗牌", 640, 355),
            ("出售备演区所有棋子", 955, 355),
            ("点击选择", 640, 650),
            ("刷新", 330, 572),
            ("3", 640, 140),
        )
        job.round_step("runes")
        self.assertEqual(job.click.call_args.args[0], (330, 572))
        self.assertEqual(job.build.runes, [])
        job.rune_refreshes = 3
        with self.assertRaises(StopShow):
            job.round_step("runes")

    def test_assist_returns_after_rehearsal(self):
        job = runner()
        job.assist = job.recheck = True
        job.screen = words(("常规彩排", 540, 32), ("开始对战", 1130, 665))
        self.assertTrue(job.menu())
        job.click.assert_not_called()

    def test_free_refresh_to_find_court_after_resuming(self):
        job = runner()
        job.screen = words(
            ("棋子数4/7", 360, 125),
            ("等级5", 72, 582),
            ("8", 1096, 665),
            ("塞西莉亚", 376, 295),
            ("刷新:10", 1107, 421),
        )
        with patch("agent.custom.action.SpecialShowDaily.card_costs", return_value=[1, 0, 0, 0, 0]):
            job.shop()
        self.assertEqual(job.click.call_args.args[0], (1100, 477))
        self.assertEqual(job.gold, 8)

    def test_first_or_third_purchase_fills_gap_once_even_before_bench_updates(self):
        for bought in (0, 2):
            with self.subTest(bought=bought):
                job = runner()
                job.build.set_court(["男生宿舍"] * 2 + ["女生部落"] * 2)
                job.bought = bought
                job.screen = words(
                    ("棋子数5/5", 360, 125),
                    ("等级3", 72, 582),
                    ("10", 1096, 665),
                    ("樱·白领", 376, 295),
                    ("伊甸", 564, 295),
                )
                with patch(
                    "agent.custom.action.SpecialShowDaily.card_costs",
                    side_effect=[[2, 3, 0, 0, 0], [0, 3, 0, 0, 0]],
                ):
                    job.shop()
                    self.assertEqual(job.click.call_args.args[0], (376, 384))
                    self.assertEqual(job.gold, 8)
                    job.shop()
                self.assertEqual(job.bought, bought + 1)
                self.assertTrue(job.shop_done)
                self.assertEqual(job.refreshed, 0)
                self.assertEqual(job.build.dorms["女生部落"], 2)

    def test_court_gap_respects_bench_balance_limits_and_daily_mode(self):
        for label, bought, gold, waiting, branch, daily in (
            ("already on bench", 2, 10, 1, "女生部落", True),
            ("reserve space", 2, 10, 5, "", True),
            ("unaffordable", 2, 1, 0, "", True),
            ("round limit", 5, 10, 0, "", True),
            ("assist", 2, 10, 0, "", False),
        ):
            with self.subTest(case=label):
                job = runner()
                job.build.set_court(["男生宿舍"] * 2 + ["女生部落"] * 2)
                job.daily = daily
                job.bought = bought
                job.refreshed = 6
                job.screen = words(
                    ("棋子数5/5", 360, 125), ("等级3", 72, 582), (str(gold), 1096, 665), ("樱·白领", 376, 295)
                )
                bench = [(330 + i * 124, 633, "both") for i in range(waiting)]
                with (
                    patch("agent.custom.action.SpecialShowDaily.bench_slots", return_value=bench),
                    patch("agent.custom.action.SpecialShowDaily.court_branch", return_value=branch),
                    patch("agent.custom.action.SpecialShowDaily.card_costs", return_value=[2, 0, 0, 0, 0]),
                ):
                    job.shop()
                self.assertIsNone(job.order)
                self.assertTrue(job.shop_done)

    def test_upgrade_does_not_fill_missing_branch_or_block_next_purchase(self):
        job = runner()
        job.build.set_court(["男生宿舍"] + ["女生部落"] * 3)
        job.bought = 2
        job.screen = words(
            ("棋子数5/5", 360, 125),
            ("等级3", 72, 582),
            ("10", 1096, 665),
            ("干劫·厨师", 376, 295),
            ("樱·白领", 564, 295),
        )
        with (
            patch(
                "agent.custom.action.SpecialShowDaily.shop_cards",
                return_value=[(True, True)] + [(True, False)] * 4,
            ),
            patch(
                "agent.custom.action.SpecialShowDaily.card_costs",
                side_effect=[[1, 2, 0, 0, 0], [0, 2, 2, 0, 0]],
            ),
        ):
            job.shop()
            self.assertEqual(job.click.call_args.args[0], (376, 384))
            job.screen = words(
                ("棋子数5/5", 360, 125),
                ("等级3", 72, 582),
                ("9", 1096, 665),
                ("樱·白领", 564, 295),
                ("科斯魔·少年", 752, 295),
            )
            job.shop()
            self.assertEqual(job.click.call_args.args[0], (752, 384))

    def test_audition_replaces_shop_cards_only(self):
        for item, use in (
            ("明星试镜下次手动刷新角色名录时,刷新到的棋子中有3个替换成金色稀有度棋子", True),
            ("将场上的3个棋子替换成金色稀有度棋子", False),
        ):
            job = runner()
            job.in_game = True
            job.gold = 9
            job.item_pos = (1097, 198)
            job.screen = words(("使用道具", 639, 152), (item, 797, 335), ("使用", 638, 611))
            job.use_item()
            self.assertEqual(job.gold_shop, use)
            self.assertEqual(job.click.call_args.args[0] == (638, 611), use)

    def test_partial_progress_without_digits_uses_only_the_daily_bar(self):
        job = runner()
        job.screen = words(
            ("主菜单", 242, 35),
            ("特别演出", 159, 118),
            ("大作战", 169, 147),
            ("好戏开场", 160, 218),
            ("每日胜场", 346, 358),
            ("今日在高难竞演或夺幕同台中累计获得6场次胜利", 509, 397),
            ("前往", 1141, 420),
            ("领取", 1141, 564),
        )
        self.assertEqual(event_hub(job.screen, job.frame), ("inspect", None))
        job.frame[445:450, 299:705] = (255, 190, 0)
        self.assertEqual(event_hub(job.screen, job.frame), ("go", (1141, 420)))
        job.frame[445:450, 705:909] = (255, 190, 0)
        self.assertEqual(event_hub(job.screen, job.frame), ("inspect", None))

    def test_daily_and_current_only_do_not_share_strategy(self):
        job = runner()
        self.assertEqual(job.build.style, "黄金庭院")
        with patch("pathlib.Path.mkdir"):
            manual = ShowRunner(job.context, {"mode": "assist"})
        self.assertEqual(manual.build.style, "灵活过渡")
        manual.screen = lobby("20/200")
        manual.click, manual.wait = Mock(), Mock()
        manual.menu()
        manual.click.assert_not_called()

    def test_court_detector_rejects_empty_slot(self):
        job = runner()
        for kind in ("empty", "both"):
            self.assertFalse(is_court(job.frame, (330, 633, kind)))

    def test_daily_progress_and_currency_are_independent(self):
        job = runner()
        job.needs_six = True
        job.screen = lobby("200/200")
        job.menu()
        self.assertEqual(job.pending, "start")
        self.assertFalse(job.returning)

    def test_no_double_start_while_loading(self):
        job = runner()
        job.screen = lobby("0/200")
        job.menu()
        job.menu()
        self.assertEqual(job.pending, "start")
        self.assertEqual(job.started, 0)
        job.click.assert_called_once()

    def test_versus_screen_is_not_completion_and_daily_waits_for_bridge(self):
        job = runner()
        job.CLOSE = job.CLOSE.replace(year=2099)
        job.in_game = True
        job.previous = "board"
        frames = iter(
            [
                words(("玩家甲", 467, 453), ("玩家乙", 804, 454)),
                words(("轮次1/20", 641, 108)),
                words(("对战失败", 638, 129), ("继续对决", 784, 602)),
                words(("对局结束", 641, 126), ("羁绊", 624, 378), ("退出", 613, 623)),
                words(("对局失败", 641, 240), ("积分变化", 622, 465), ("返回", 642, 613)),
                lobby("200/200", 893),
                words(
                    ("主菜单", 247, 33),
                    ("特别演出大作战", 153, 120),
                    ("好戏开场", 164, 218),
                    ("每日胜场", 347, 355),
                    ("夺幕同台", 450, 393),
                    ("已领取", 1100, 418),
                ),
                words(("出击", 1160, 353)),
            ]
        )

        def observe():
            job.count += 1
            job.screen = next(frames)
            if job.count == 8:
                job.context.run_recognition.return_value = SimpleNamespace(hit=True)
            return job.screen

        job.observe = observe
        self.assertIs(job.play(), True)
        self.assertEqual(job.count, 8)
        self.assertEqual(job.rounds, 1)
        job.log.assert_any_call("结算后大厅积分", 893)
        job.log.assert_any_call("已返回舰桥", "每日奖励已领取")
        self.assertEqual(
            [c.args[0] for c in job.click.call_args_list],
            [(784, 602), (613, 623), (642, 613), (57, 34), (242, 35)],
        )

    def test_full_needs_stable_read_then_only_return(self):
        job = runner()
        job.screen = lobby("200/200")
        job.menu()
        self.assertFalse(job.returning)
        job.menu()
        self.assertTrue(job.returning)
        job.click.assert_not_called()
        job.menu()
        self.assertLess(job.click.call_args.args[0][0], 200)

    def test_last_reward_then_task_disappears(self):
        job = runner()
        job.quota_full = job.claiming = job.recheck = True
        job.screen = words(("获得奖励", 637, 154), ("×200", 638, 393), ("确定", 638, 543))
        job.menu()
        self.assertTrue(job.reward_seen)
        job.screen = words(
            ("主菜单", 247, 33),
            ("特别演出", 159, 112),
            ("大作战", 169, 141),
            ("好戏开场", 158, 211),
            ("前往活动", 1143, 300),
            ("演起来了", 346, 358),
            ("前往", 1141, 420),
            ("久经舞台", 346, 504),
            ("前往", 1141, 564),
        )
        job.menu()
        self.assertEqual(job.click.call_args.args[0], (242, 35))
        self.assertTrue(job.returning)
        self.assertTrue(job.mission_done)

    def test_calendar_return_does_not_claim_unrelated_rewards(self):
        job = runner()
        job.screen = words(("每日签到", 80, 114), ("十二月签到奖励", 640, 31), ("领取", 765, 676))
        job.menu()
        job.ctrl.post_key_down.assert_called_once_with(27)
        job.ctrl.post_key_up.assert_called_once_with(27)
        job.click.assert_not_called()

    def test_post_reward_rerun_checks_quota_then_returns(self):
        job = runner()
        job.screen = words(
            ("主菜单", 247, 33),
            ("特别演出", 159, 112),
            ("大作战", 169, 141),
            ("好戏开场", 158, 211),
            ("前往活动", 1143, 300),
            ("演起来了", 346, 358),
            ("前往", 1141, 420),
        )
        job.menu()
        self.assertEqual(job.click.call_args.args[0], (1143, 300))
        job.screen = words(("特别演出大作战", 383, 144), ("200/200", 443, 399), ("夺幕同台", 477, 432))
        job.menu()
        job.menu()
        self.assertTrue(job.returning)
        self.assertFalse(job.pending)
        job.click.assert_called_once()

    def test_activity_search_by_name_only(self):
        job = runner()
        job.screen = words(
            ("推荐", 370, 102), ("挑战", 720, 102), ("活动", 910, 102), ("演出大作战特别篇", 556, 381)
        )
        for _ in range(8):
            job.menu()
        self.assertEqual(job.outcome, "无活动")
        self.assertTrue(all(c.args[0][1] <= 110 for c in job.click.call_args_list))

    def test_no_inventory_consumption_on_wrong_screen(self):
        job = runner()
        job.screen = words(("使用道具", 630, 152), ("获得金币", 730, 322), ("使用", 648, 611))
        with self.assertRaises(StopShow):
            job.use_item()
        job.click.assert_not_called()

    def test_vitality_trade_keeps_half_and_requires_readable_cost(self):
        for hp, cost, allowed in (
            (58, "6", True),
            (56, "6", True),
            (55, "6", False),
            (58, "9", False),
            (None, "6", False),
            (91, "?", False),
        ):
            with self.subTest(hp=hp, cost=cost):
                job = runner()
                job.in_game = True
                job.item_pos = (1097, 198)
                job.item_vitality = hp
                job.screen = words(
                    ("使用道具", 630, 152),
                    ("拼命竞演", 726, 230),
                    (f"消耗{cost}活力值，获得14金币", 742, 299),
                    ("使用", 648, 611),
                )
                job.use_item()
                self.assertEqual(job.click.call_args.args[0] == (648, 611), allowed)

    def test_count_equipment_only_once_after_inventory_changes(self):
        module = "agent.custom.action.SpecialShowDaily."
        for remaining in (0, 1):
            job = runner()
            job.screen = words(("棋子数1/1", 365, 124))
            job.item = "稳定发挥"
            job.item_pos = (1097, 198)
            job.item_count = 1
            job.item_target = (454, 258)
            job.examined[job.item_pos] = 3
            with (
                patch(module + "board_slots", return_value=[(454, 258, "front")]),
                patch(module + "bench_slots", return_value=[]),
                patch(module + "item_slots", return_value=[job.item_pos] * remaining),
            ):
                job.board()
                job.board()
            self.assertEqual(job.assigned[(454, 258)], 1 - remaining)

    def test_equipment_prefers_eligible_court_member_in_daily(self):
        guest, core = (330, 258, "front"), (454, 258, "front")
        for eligible, daily, expected in (
            ([guest, core], True, core),
            ([guest], True, guest),
            ([guest, core], False, guest),
        ):
            job = runner()
            job.in_game = True
            job.daily = daily
            job.screen = words(("取消选择", 1154, 125))
            job.item_pos = (1097, 198)
            job.item = "找回状态"
            job.targets = [guest, core]
            job.court_targets = {core}
            module = "agent.custom.action.SpecialShowDaily."
            with (
                patch(module + "enabled_slots", side_effect=[eligible, []]),
                patch(module + "value", side_effect=lambda _, c: 3 if c == guest else 2),
            ):
                job.equip()
            self.assertEqual(job.click.call_args.args[0], expected)
            self.assertFalse(job.assigned)

    def test_level_up_reopens_shop_only_once_for_new_capacity(self):
        job = runner()
        job.screen = words(("棋子数1/2", 365, 124), ("等级5", 75, 580), ("3", 1097, 667))
        job.training = 2
        job.shop_done = True
        module = "agent.custom.action.SpecialShowDaily."
        with (
            patch(module + "board_slots", return_value=[(454, 258, "front"), (578, 258, "empty")]),
            patch(module + "bench_slots", return_value=[]),
        ):
            job.board()
            self.assertEqual(job.click.call_args.args[0], (1144, 670))
            job.shop_done = True
            job.board()
            self.assertEqual(job.click.call_args.args[0], (1166, 486))

    def test_cancel_underfilled_team_then_recheck(self):
        job = runner()
        job.screen = words(
            ("棋子数2/3", 365, 123),
            ("可出战棋子数未达到上限,是否确认出战?", 635, 290),
            ("确认", 801, 537),
            ("取消", 474, 540),
        )
        job.shop_done = True
        job.menu()
        self.assertEqual(job.click.call_args.args[0], (474, 540))
        self.assertFalse(job.shop_done)
        job.used = [(330, 633, "front")]
        job.menu()
        job.menu()
        self.assertEqual(job.short_team, 1)
        self.assertEqual(job.click.call_args.args[0], (474, 540))
        job.short_team = 2
        job.short_prompt_seen = False
        with self.assertRaises(StopShow):
            job.menu()

    def test_shop_fills_the_only_open_row_before_upgrades(self):
        job = runner()
        job.layout = [(578, 258, "front"), (702, 258, "front"), (578, 444, "empty"), (702, 444, "empty")]
        job.screen = words(
            ("棋子数2/3", 365, 123),
            ("等级1", 70, 581),
            ("苏莎娜·热砂", 376, 295),
            ("科拉莉·重机", 564, 295),
            ("卡萝尔", 940, 295),
        )
        job.gold = 2
        job.bought = 2
        prefix = "agent.custom.action.SpecialShowDaily."
        with (
            patch(prefix + "bench_slots", return_value=[(330, 633, "front"), (454, 633, "front")]),
            patch(prefix + "card_costs", return_value=[1, 1, 0, 1, 0]),
            patch(prefix + "shop_cards", return_value=[(True, True)] + [(True, False)] * 4),
            patch(prefix + "shop_roles", return_value=["front", "both", None, "front", None]),
        ):
            job.shop()
        self.assertEqual(job.click.call_args.args[0], (564, 384))
        self.assertEqual(job.gold, 1)

    def test_short_team_requires_last_board_to_confirm_incompatible_bench(self):
        job = runner()
        job.shop_done = True
        job.swaps = 4
        job.screen = words(("棋子数2/3", 365, 123), ("等级1", 70, 581))
        layout = [(578, 258, "front"), (702, 258, "front"), (578, 444, "empty"), (702, 444, "empty")]
        prefix = "agent.custom.action.SpecialShowDaily."
        with (
            patch(prefix + "board_slots", return_value=layout),
            patch(prefix + "bench_slots", return_value=[(330, 633, "front")]),
        ):
            job.board()
        self.assertEqual(job.blocked_team, (2, 3))
        job.short_team = 2
        for count in ("1/3", "2/3"):
            job.screen = words(
                ("棋子数" + count, 365, 123),
                ("可出战棋子数未达到上限,是否确认出战?", 635, 290),
                ("确认", 801, 537),
                ("取消", 474, 540),
            )
            if count == "1/3":
                with self.assertRaises(StopShow):
                    job.menu()
            else:
                job.menu()
                self.assertEqual(job.click.call_args.args[0], (801, 537))

    def test_unknown_gold_only_fills_one_cost_slot_without_paid_refresh(self):
        job = runner()
        job.layout = [(578, 258, "front"), (702, 258, "front"), (578, 444, "empty"), (702, 444, "empty")]
        job.screen = words(("棋子数2/3", 365, 123), ("等级1", 70, 581), ("科拉莉·重机", 564, 295))
        prefix = "agent.custom.action.SpecialShowDaily."
        with (
            patch(prefix + "bench_slots", side_effect=[[(330, 633, "front")], [(330, 633, "both")]]),
            patch(prefix + "card_costs", side_effect=[[0, 1, 0, 0, 0], [0] * 5]),
            patch(prefix + "shop_cards", return_value=[(True, False)] * 5),
            patch(prefix + "shop_roles", return_value=[None, "both", None, None, None]),
        ):
            job.shop()
            self.assertEqual(job.click.call_args.args[0], (564, 384))
            job.shop()
            self.assertTrue(job.shop_done)
            self.assertEqual(job.refreshed, 0)
            self.assertIsNone(job.gold)

    def test_gold_unchanged_and_card_still_present_is_not_a_purchase(self):
        job = runner()
        job.screen = words(("棋子数2/3", 365, 123), ("7", 1096, 665), ("格蕾修", 376, 295))
        job.order = 0, "格蕾修", 7, 1
        with patch("agent.custom.action.SpecialShowDaily.card_costs", return_value=[1, 0, 0, 0, 0]):
            job.shop()
        self.assertEqual(job.bought, 0)
        self.assertEqual(job.retries[0], 1)
        self.assertFalse(job.low_cost_bought)
        job.shop()
        self.assertTrue(job.low_cost_bought)
        self.assertEqual(job.bought, 1)

    def test_selected_rune_does_not_get_deselected_before_confirmation(self):
        job = runner()
        job.rune_choice = 1
        job.screen = words(("选择专属戏注", 641, 61), ("确认选择", 638, 656))
        job.round_step("runes")
        self.assertEqual(job.click.call_args.args[0], (638, 656))
        job.click.assert_called_once()

    def test_item_excludes_dimmed_units_at_higher_rarity(self):
        job = runner()
        units = [(330, 258, "front"), (454, 444, "back"), (578, 444, "empty")]
        for (x, y, _), color in zip(units, ((90, 120, 14), (165, 237, 0), (165, 237, 0))):
            job.frame[y + 3 : y + 11, x + 31 : x + 38] = color
        self.assertEqual(enabled_slots(job.frame, units), [units[1]])

    def test_no_training_reentry(self):
        job = runner()
        job.practice = True
        job.screen = lobby("0/200")
        job.menu()
        job.click.assert_not_called()

    def test_same_result_does_not_increment_rounds_twice(self):
        job = runner()
        job.screen = words(("继续对局", 788, 616), ("胜利累计", 632, 240))
        job.round_step("result")
        job.round_step("result")
        job.click.assert_called_once()
        self.assertEqual(job.rounds, 1)

    def test_drag_releases_after_interruption(self):
        job = runner()
        job.ctrl.post_touch_down.return_value.wait.return_value.succeeded = True
        job.ctrl.post_touch_move.return_value.wait.return_value.succeeded = False
        job.ctrl.post_touch_up.return_value.wait.return_value.succeeded = True
        with self.assertRaises(StopShow):
            ShowRunner.click(job, (330, 630), drag=(454, 258))
        job.ctrl.post_touch_up.assert_called_once()
