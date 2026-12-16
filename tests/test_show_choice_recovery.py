"""重复帧和延迟响应不应再次消费、选错人或误入下一场。"""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from agent.custom.action.SpecialShowDaily import ShowRunner
from agent.custom.utils.ShowRound import Screen


def words(*rows):
    return Screen([dict(text=t, box=[x - 10, y - 10, 20, 20]) for t, x, y in rows])


def runes(prompt="点击选择", middle="成长基金"):
    return words(
        ("选择专属戏注", 640, 58),
        ("压岁钱", 325, 355),
        (middle, 640, 355),
        ("买一送一", 955, 355),
        (prompt, 639, 654),
    )


class ChoiceRecoveryTests(unittest.TestCase):
    def setUp(self):
        ctx = SimpleNamespace(tasker=SimpleNamespace(controller=Mock(), stopping=False))
        with patch("pathlib.Path.mkdir"):
            self.job = job = ShowRunner(ctx, {})
        job.frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        job.log, job.click, job.wait = Mock(), Mock(), Mock()
        job.in_game = True
        job.item_pos, job.item_count = (1097, 198), 2
        self.detail = words(
            ("使用道具", 639, 152), ("找回状态", 741, 320), ("使用", 637, 611), ("点击空白区域关闭", 639, 678)
        )

    def points(self):
        return [call.args[0] for call in self.job.click.call_args_list]

    def test_stale_detail_never_applies_twice_but_refilled_slot_can_be_used(self):
        job = self.job
        job.screen = self.detail
        for _ in range(3):
            job.use_item()
        self.assertEqual(self.points(), [(637, 611), (639, 678)])
        job.item_count = 1
        job.use_item()
        self.assertEqual(self.points()[-1], (637, 611))
        self.assertFalse(job.assigned)

    def test_cancel_reappearing_selection_and_close_bounced_detail(self):
        job = self.job
        job.screen = self.detail
        job.use_item()
        job.screen = words(("选择棋子", 627, 104))
        job.equip()
        job.screen = words(("取消选择", 1154, 125))
        job.targets = [(330, 258, "front")]
        job.equip()
        job.screen = self.detail
        job.use_item()
        self.assertEqual(self.points(), [(637, 611), (1154, 125), (639, 678)])
        self.assertEqual(job.examined[job.item_pos], 3)
        self.assertFalse(job.assigned)

    def test_finish_preparation_only_closes(self):
        job = self.job
        job.finish_preparation = True
        job.screen = self.detail
        job.use_item()
        self.assertEqual(self.points(), [(639, 678)])

    def test_block_shuffle_and_unrelated_confirmation(self):
        job = self.job
        job.screen = words(("使用道具", 639, 152), ("是否继续", 640, 353), ("使用", 637, 611))
        job.use_item()
        job.screen = words(
            ("使用道具", 639, 152), ("大洗牌", 741, 320), ("使用", 637, 611), ("点击空白区域关闭", 639, 678)
        )
        job.use_item()
        self.assertEqual(self.points(), [(639, 678)])

    def test_weather_and_loot_recover_only_with_close_prompt(self):
        job = self.job
        for stage, heading in (("weather", "当前天气"), ("loot", "获得道具")):
            job.screen = words((heading, 640, 175))
            job.round_step(stage)
            job.screen = words((heading, 640, 175), ("点击空白处关闭", 639, 657))
            job.idle = 1
            job.round_step(stage)
            self.assertTrue(job.click.call_args.kwargs["retry"])
        self.assertEqual(self.points(), [(639, 657)] * 2)

    def test_same_rune_retry_then_confirmation_switches_input(self):
        job = self.job
        job.screen = runes()
        job.build.choose_rune = Mock(return_value=1)
        job.observe = Mock(side_effect=[runes(), runes("确认选择")])
        job.round_step("runes")
        job.round_step("runes")
        job.screen = runes("确认选择")
        for _ in range(4):
            job.round_step("runes")
        self.assertEqual(self.points(), [(640, 347)] * 2 + [(639, 654)] * 3)
        self.assertEqual(
            [c.kwargs["retry"] for c in job.click.call_args_list], [True, False, True, False, True]
        )
        job.build.choose_rune.assert_called_once()

    def test_changed_rune_and_unowned_confirmation_ignored(self):
        job = self.job
        job.screen = runes("确认选择")
        job.round_step("runes")
        job.screen = runes()
        job.build.choose_rune = Mock(return_value=1)
        job.observe = Mock(return_value=runes("确认选择", "大洗牌"))
        job.round_step("runes")
        job.screen = runes("点击选择", "大洗牌")
        job.round_step("runes")
        self.assertEqual(self.points(), [(640, 347)])

    def test_details_need_more_than_one_heading(self):
        job = self.job
        job.screen = words(("相关羁绊", 76, 169))
        job.round_step("details")
        job.screen = words(("当前阶段", 639, 78), ("上一阶", 452, 403))
        job.round_step("details")
        self.assertEqual(self.points(), [(638, 675)])

    def test_round_result_missed_retry_frame_never_counts_twice(self):
        job = self.job
        button = ("继续对决", 783, 617)
        title = ("对战失败", 638, 167)
        for idle in (0, 4, 5, 6, 9, 10, 11):
            job.idle = idle
            job.screen = words(title) if idle == 4 else words(title, button)
            if idle == 9:
                job.screen = words(title, button, ("积分变化", 639, 468))
            job.round_step("result")
            if idle in (4, 9):
                self.assertEqual(job.click.call_count, 1 if idle == 4 else 2)
        self.assertEqual(self.points(), [(783, 617)] * 3)
        self.assertEqual(job.rounds, 1)
