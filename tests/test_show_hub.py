"""活动列表和「好戏开场」的合成 OCR 回放，仅使用 1280×720 逻辑位置。"""

import unittest

from agent.custom.utils.ShowMenu import event_hub
from agent.custom.utils.ShowRound import Screen


def word(text, x, y):
    return {"text": text, "box": [x - 32, y - 12, 64, 24]}


HOME = word("主菜单", 247, 33)
TITLE = [word("特別演出", 159, 215), word("大作战", 170, 243)]
HUB = [HOME, *TITLE, word("好戏开场", 160, 314), word("剧务处", 172, 385)]


def daily(progress="0/6", button="前往", *, total="11/12", y=358):
    rows = [
        word("每日胜场", 346, y),
        word("总计完成次数" + total, 719, y + 5),
        word("每日刷新", 935, y + 8),
        word("今日在高难竞演或夺幕同台中累计获得6场次胜利", 509, y + 39),
        word("×200", 1004, y + 84),
    ]
    if progress:
        rows.append(word(progress, 549, y + 88))
    if button:
        rows.append(word(button, 1141, y + 62))
    return rows


class ShowHubTests(unittest.TestCase):
    def test_list_selects_event_by_name_after_reordering(self):
        other = [
            HOME,
            word("前往活动", 1143, 530),
            word("前往", 1141, 650),
            word("天外幽影", 157, 111),
            word("的独白", 158, 141),
        ]
        self.assertEqual(event_hub(Screen(other + TITLE)), ("select", (159, 215)))
        for title in ("特别演出大作战", "特別演出 大作战"):
            with self.subTest(title=title):
                self.assertEqual(event_hub(Screen(other + [word(title, 147, 514)])), ("select", (147, 514)))

    def test_unrelated_titles_missing_hub_and_unpaired_lines(self):
        for rows in (
            [],
            TITLE,
            [HOME],
            [HOME, word("特别演出大作战预告", 165, 231)],
            [HOME, word("特别演出大作战", 373, 119)],
            [HOME, TITLE[0], word("大作战", 167, 328)],
            [HOME, TITLE[0], word("大作战", 82, 246)],
        ):
            with self.subTest(rows=rows):
                self.assertIsNone(event_hub(Screen(rows)))

    def test_target_must_be_open_before_using_any_reward_button(self):
        rows = [HOME, *TITLE, *daily("6/6", "领取")]
        self.assertEqual(event_hub(Screen(rows)), ("select", (159, 215)))
        self.assertEqual(event_hub(Screen(HUB)), ("inspect", None))
        other_task = [
            word("每日胜场", 346, 358),
            word("常规彩排", 509, 397),
            word("6/6", 549, 446),
            word("领取", 1141, 420),
        ]
        self.assertEqual(event_hub(Screen(HUB + other_task)), ("inspect", None))

    def test_only_incomplete_daily_progress_can_start(self):
        for progress in ("0/6", "１ ／ ６", "2/6", "3/6", "4/6", "5/6"):
            with self.subTest(progress=progress):
                self.assertEqual(event_hub(Screen(HUB + daily(progress))), ("go", (1141, 420)))
        for progress in ("6/6", "16/6", "0/60", "7/6", "0/200", "11/12", ""):
            with self.subTest(progress=progress):
                self.assertEqual(event_hub(Screen(HUB + daily(progress))), ("inspect", None))

    def test_reward_and_navigation_are_bound_to_the_daily_row(self):
        other = [
            word("前往活动", 1142, 300),
            word("演起来了", 344, 504),
            word("领取", 1141, 564),
            word("0/1", 551, 589),
            word("久经舞台", 345, 647),
            word("前往", 1140, 699),
        ]
        for progress in ("0/6", "6/6"):
            with self.subTest(progress=progress):
                self.assertEqual(event_hub(Screen(HUB + daily(progress, "") + other)), ("inspect", None))
        self.assertEqual(event_hub(Screen(HUB + daily("4/6", "领取") + other)), ("inspect", None))
        self.assertEqual(event_hub(Screen(HUB + daily("2/6") + other)), ("go", (1141, 420)))

    def test_shifted_daily_row_claims_only_its_own_reward(self):
        for label in ("领取", "可领取", "领取奖励"):
            with self.subTest(label=label):
                rows = HUB + daily("６／６", label, y=501) + [word("领取", 1141, 420)]
                self.assertEqual(event_hub(Screen(rows)), ("reward", (1141, 563)))

    def test_final_reward_is_not_skipped_when_cumulative_counter_is_full(self):
        ready = HUB + daily("6/6", "领取", total="12/12")
        self.assertEqual(event_hub(Screen(ready)), ("reward", (1141, 420)))
        for label in ("已领取", "已完成", ""):
            with self.subTest(label=label):
                rows = HUB + daily("6/6", label, total="12/12")
                self.assertEqual(event_hub(Screen(rows)), ("claimed", None))

    def test_claimed_day_never_reopens_match_at_partial_total(self):
        rows = HUB + daily("6/6", "已领取", total="3/12") + [word("前往", 1141, 564)]
        self.assertEqual(event_hub(Screen(rows)), ("claimed", None))

    def test_completed_row_drops_below_first_page_after_last_reward(self):
        page = HUB + [
            word("前往活动", 1143, 300),
            word("演起来了", 346, 358),
            word("前往", 1141, 420),
            word("久经舞台", 346, 504),
            word("13/15", 550, 590),
            word("前往", 1141, 564),
        ]
        self.assertEqual(event_hub(Screen(page)), ("quota", (1143, 300)))
        self.assertEqual(
            event_hub(Screen(HUB + daily("", "已领取", total="12/12", y=505))), ("claimed", None)
        )

    def test_popup_blocks_underlying_claim_and_go_buttons(self):
        for marker in ("DIALOG", "确定", "取消", "确认", "提示", "获得奖励"):
            for task in (daily("3/6"), daily("6/6", "领取")):
                with self.subTest(marker=marker, button=task[-1]["text"]):
                    self.assertIsNone(event_hub(Screen(HUB + task + [word(marker, 639, 544)])))

    def test_malformed_or_conflicting_counter_blocks_claim(self):
        for progress in ("16/6", "6/60", "7/6", "1/12", "0/200", "O/6", "5/66/6"):
            with self.subTest(progress=progress):
                rows = HUB + daily(progress, "领取")
                self.assertEqual(event_hub(Screen(rows)), ("inspect", None))
        rows = HUB + daily("6/6", "领取") + [word("0/6", 595, 446)]
        self.assertEqual(event_hub(Screen(rows)), ("inspect", None))

    def test_final_count_requires_exact_label_and_location(self):
        for total in ("112/12", "12/120", "12/12次", "1/12", ""):
            with self.subTest(total=total):
                rows = HUB + daily("0/6", total=total) + [word("12/12", 930, 445)]
                self.assertEqual(event_hub(Screen(rows)), ("go", (1141, 420)))
        self.assertEqual(event_hub(Screen(HUB + daily("0/6", total="１２／１２"))), ("claimed", None))


if __name__ == "__main__":
    unittest.main()
