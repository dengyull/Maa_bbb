"""桌面端 1280×720 菜单 OCR 回放。"""

import unittest

from agent.custom.utils.ShowMenu import current_score, decide_menu


def row(text, x, y, w, h):
    return {"text": text, "box": [x, y, w, h]}


TABS = [
    row("推荐", 338, 86, 76, 34),
    row("出击", 525, 88, 52, 31),
    row("挑战", 700, 88, 54, 31),
    row("活动", 877, 88, 52, 31),
]
HOME = [
    row("特別演出大作战", 276, 101, 216, 86),
    row("今日在高难竞演或夺幕同台中累计获得6场次胜", 290, 145, 332, 109),
    row("×200", 326, 338, 38, 25),
    row("夺幕同台", 430, 415, 80, 33),
    row("1/10", 804, 477, 53, 35),
    row("幕布之后", 824, 505, 98, 36),
    row("19/19", 954, 205, 64, 30),
    row("演出安排", 974, 235, 98, 29),
    row("650", 1196, 15, 48, 31),
]
RECORD = row("对战记录", 808, 648, 112, 33)
START = row("开始对战", 1073, 644, 119, 40)
RESUME = row("继续对战", 1073, 644, 119, 40)
LIMIT = row("今日上限0/200", 1036, 570, 221, 36)
TITLE = row("夺幕同台", 584, 172, 109, 37)
CURRENT = row("当前积分", 150, 567, 91, 33)


class CurrentScoreTests(unittest.TestCase):
    def test_split_label_and_number_only_use_current_score(self):
        rows = [
            row("9999", 29, 546, 73, 29),
            row("32%", 85, 656, 76, 40),
            CURRENT,
            row("3725", 233, 563, 92, 39),
            row("最高积分8123", 329, 562, 179, 41),
            TITLE,
            RECORD,
            START,
            row("今日上限", 1021, 574, 104, 30),
            row("200/200", 1122, 574, 134, 28),
            row("1050", 1186, 14, 58, 31),
        ]
        self.assertEqual(current_score(reversed(rows)), 3725)
        self.assertEqual(decide_menu(rows), ("done", None))

    def test_merged_label_handles_punctuation_and_different_scores(self):
        for text, expected in (
            ("当前积分.3256", 3256),
            ("当前积分0", 0),
            ("当前积分·9", 9),
            ("当 前 积 分 ： ９，８７６", 9876),
            ("当前积分：18 035", 18035),
            ("当前积分1,234,567", 1234567),
        ):
            with self.subTest(text=text):
                rows = [
                    TITLE,
                    RECORD,
                    RESUME,
                    LIMIT,
                    row(text, 148, 562, 178, 41),
                    row("最高积分90000", 328, 562, 180, 41),
                ]
                self.assertEqual(current_score(rows), expected)

    def test_merged_line_stops_at_highest_label(self):
        self.assertEqual(
            current_score([TITLE, RECORD, row("当前积分：632 最高积分：9241", 148, 562, 355, 41)]), 632
        )
        self.assertEqual(
            current_score([TITLE, RECORD, CURRENT, row("：", 237, 574, 6, 16), row("０", 245, 563, 24, 39)]),
            0,
        )

    def test_lobby_speck_between_current_number_and_highest_label(self):
        for dot in (".", "·", "。"):
            with self.subTest(dot=dot):
                line = row(f"当前积分 3150{dot} 最高积分 8790", 148, 563, 350, 40)
                self.assertEqual(current_score([TITLE, RECORD, line]), 3150)
                suffix = row(f"0{dot}最高积分 8790", 230, 562, 271, 41)
                self.assertEqual(current_score([TITLE, RECORD, CURRENT, suffix]), 0)
        for invalid in ("31.50最高积分8790", "3150.", "31..最高积分8790", ".最高积分8790"):
            line = row("当前积分" + invalid, 148, 563, 350, 40)
            self.assertIsNone(current_score([TITLE, RECORD, line]))

    def test_speck_on_separate_highest_label_does_not_hide_current_score(self):
        for dot in (".", "·", "。"):
            with self.subTest(dot=dot):
                rows = [TITLE, RECORD, CURRENT, row(dot + "最高积分8920", 321, 562, 176, 41)]
                self.assertIsNone(current_score(rows))
                self.assertEqual(current_score(rows + [row("3680", 230, 563, 91, 40)]), 3680)
                self.assertIsNone(current_score(rows + [row("3.680", 230, 563, 91, 40)]))

    def test_separate_label_with_current_value_joined_to_highest(self):
        for text, width, expected in (
            ("3725最高积分8123", 275, 3725),
            ("：１２，３４５ 最高积分 23000", 324, 12345),
            ("0最高积分8000", 225, 0),
        ):
            with self.subTest(text=text):
                rows = [TITLE, RECORD, CURRENT, row(text, 233, 562, width, 41)]
                self.assertEqual(current_score(reversed(rows)), expected)
        for x, y in ((333, 562), (29, 562), (233, 547)):
            with self.subTest(x=x, y=y):
                self.assertIsNone(
                    current_score([TITLE, RECORD, CURRENT, row("3750最高积分8123", x, y, 275, 41)])
                )

    def test_distinct_numeric_fragments_are_not_duplicate_readings(self):
        for right in ("44", "41", "44最高积分8000"):
            with self.subTest(right=right):
                suffix = row(right, 278, 563, 230 if "最高积分" in right else 47, 39)
                rows = [TITLE, RECORD, CURRENT, row("44", 233, 563, 48, 39), suffix]
                self.assertIsNone(current_score(rows))
                self.assertIsNone(current_score(reversed(rows)))
                self.assertIsNone(
                    current_score([TITLE, RECORD, row("当前积分44", 148, 562, 132, 41), suffix])
                )
        # OCR 在同一位置重复识别相同完整数值，仍能给出可信的读数。
        self.assertEqual(
            current_score([TITLE, RECORD, CURRENT, row("44", 233, 563, 48, 39), row("44", 235, 563, 47, 39)]),
            44,
        )

    def test_missing_label_or_value_has_no_substitute(self):
        other = [
            TITLE,
            RECORD,
            START,
            LIMIT,
            row("5678", 29, 546, 73, 29),
            row("最高积分", 329, 565, 90, 35),
            row("9100", 417, 563, 92, 39),
        ]
        self.assertIsNone(current_score(other + [CURRENT]))
        self.assertIsNone(current_score(other + [row("400", 233, 563, 92, 39)]))
        self.assertIsNone(current_score(other + [CURRENT, row("400", 233, 545, 92, 39)]))
        self.assertIsNone(current_score(other + [row("当前积分：900", 29, 546, 73, 29)]))

    def test_conflicting_or_invalid_results(self):
        rows = [TITLE, RECORD, CURRENT, row("103", 233, 563, 92, 39)]
        self.assertIsNone(current_score(rows + [row("104", 236, 566, 80, 32)]))
        self.assertIsNone(current_score(rows + [row("当前积分104", 148, 562, 178, 41)]))
        self.assertEqual(current_score(rows + [row("当前积分103", 148, 562, 178, 41)]), 103)
        for text in (
            "?",
            "1O0",
            "2.50",
            "-1",
            "+2",
            "4,05",
            "1000,345",
            "12/12",
            "200/200",
            "52%",
            "当前积分3",
            "最高积分777",
        ):
            with self.subTest(text=text):
                self.assertIsNone(current_score([TITLE, RECORD, row("当前积分" + text, 148, 562, 178, 41)]))

    def test_only_read_unobstructed_duel_lobby(self):
        score = row("当前积分812", 148, 562, 178, 41)
        for other in ([], HOME, [TITLE], [RECORD, START, LIMIT], [row("夺幕同台", 22, 30, 82, 23), RECORD]):
            self.assertIsNone(current_score(other + [score]))
        for marker in ("常规彩排", "高难竞演", "随机天气数量：1", "段位与积分对应关系：", "DIALOG", "提示"):
            with self.subTest(marker=marker):
                self.assertIsNone(current_score([TITLE, RECORD, score, row(marker, 521, 160, 123, 33)]))


class ShowMenuTests(unittest.TestCase):
    def test_sortie_taps_activity_once_before_matching_title(self):
        rows = TABS + [row("特別演出大作战", 218, 390, 162, 28), row("限时活动开放中", 221, 419, 128, 19)]
        self.assertEqual(decide_menu(rows), ("tab", (903, 103)))
        self.assertEqual(decide_menu(rows, tab_tried=True), ("event", (299, 404)))

    def test_no_blind_selection_of_first_or_similarly_named_card(self):
        rows = TABS + [row("特别演出大作战预告", 218, 390, 162, 28)]
        self.assertIsNone(decide_menu(rows, tab_tried=True))
        self.assertIsNone(decide_menu([row("活动", 88, 175, 60, 28)]))

    def test_missing_tab_labels_after_opening_activity_list(self):
        card = row("特别演出大作战", 212, 390, 162, 28)
        self.assertEqual(decide_menu([TABS[-1], card]), ("tab", (903, 103)))
        self.assertEqual(decide_menu([card], tab_tried=True), ("event", (293, 404)))
        self.assertIsNone(decide_menu([card, row("剧务处", 272, 582, 84, 55)], tab_tried=True))

    def test_home_taps_duel_button_instead_of_mission_text(self):
        self.assertEqual(
            decide_menu(HOME + [row("0/200", 397, 383, 80, 32)], tab_tried=True), ("duel", (470, 431))
        )
        # 主页未读清计数仍可进对战菜单复核，不会从主页直接开始。
        self.assertEqual(decide_menu(HOME + [row("200/200", 1150, 14, 118, 34)]), ("duel", (470, 431)))
        self.assertEqual(decide_menu(HOME + [row("200/200", 395, 383, 110, 32)]), ("done", None))

    def test_loading_stage_waits_for_limit_before_starting(self):
        rows = [row("排行", 86, 631, 50, 30), RECORD, START, row("650", 1194, 14, 50, 31)]
        self.assertIsNone(decide_menu(rows))
        self.assertEqual(decide_menu(rows + [LIMIT]), ("start", (1132, 664)))

    def test_split_limit_and_resumption(self):
        rows = [RECORD, RESUME, row("今日上限", 1046, 570, 103, 36)]
        self.assertEqual(
            decide_menu(rows + [row("１２０ ／ ２００", 1150, 574, 107, 28)]), ("continue", (1132, 664))
        )
        self.assertEqual(decide_menu(rows + [row("200/200", 1150, 574, 107, 28)]), ("done", None))
        self.assertEqual(
            decide_menu([RECORD, START, row("今日上限：200/200", 1036, 570, 221, 36)]), ("done", None)
        )

    def test_bad_or_conflicting_counters_and_buttons_do_not_start_match(self):
        for text in ("今日上限×200", "今日上限", "今日上限220/200", "今日上限0/2000", "0/200"):
            with self.subTest(text=text):
                self.assertIsNone(decide_menu([RECORD, START, row(text, 1036, 570, 221, 36)]))
        self.assertIsNone(decide_menu([RECORD, START, LIMIT, row("200/200", 1150, 574, 107, 28)]))
        self.assertIsNone(decide_menu([RECORD, START, RESUME, LIMIT]))

    def test_high_difficulty_dialogs_and_battle_do_not_use_duel_actions(self):
        for marker in (
            "常规彩排",
            "高难竞演",
            "随机天气数量：1",
            "难度",
            "段位积分获取",
            "段位与积分对应关系：",
            "DIALOG",
            "胜利判定说明：",
            "确认",
        ):
            with self.subTest(marker=marker):
                self.assertIsNone(decide_menu([RECORD, START, LIMIT, row(marker, 542, 90, 195, 35)]))
        self.assertIsNone(
            decide_menu([row("棋子数0/3", 306, 112, 111, 28), row("开始战斗", 1108, 469, 110, 33)])
        )
        self.assertIsNone(decide_menu([]))
