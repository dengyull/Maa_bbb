"""离线回放深层序列顶栏，覆盖完整及拆框的 OCR 结果。"""
import unittest
from unittest.mock import Mock, call, patch

import numpy as np

from agent.custom.utils.ElysianCoins import limit_drops, read_weekly_drops, verify_weekly_score, weekly_drops


def row(text, x=842, y=71, w=167, h=19):
    return {"text": text, "box": [x, y, w, h]}


FULL = [row("本周掉落：1000/1000")]
ZERO = [row("本周掉落 0/1000", 1060, 75, 170, 22)]
SPLIT = [row("1000/1000", 924, 70, 86, 18), row("本周掉落：", 842, 70, 83, 18)]
DEEP = [row("终尽：积分x2.75へ", 625, 554, 189, 27), row("开始战斗", 1077, 550, 117, 33)]
LIMIT = [row("道具获取上限", 570, 99, 135, 24), row("抉择之石", 359, 157, 101, 29),
         row("已通过战斗获取的数量：3665/3800", 362, 191, 353, 25),
         row("锈蚀之徽", 359, 307, 102, 30), row("已通过战斗获取的数量：1000/1000【MAX】", 361, 341, 433, 23),
         row("获取上限重置时间：", 361, 369, 202, 22), row("每周一04:00", 563, 367, 131, 25)]


class WeeklyDropsTests(unittest.TestCase):
    def test_weekly_score_must_be_visible_twice_after_relaunch(self):
        ui = Mock()
        label = row("本週最高分", 24, 684, 71, 16)
        score = row("22000", 24, 653, 69, 30)
        ui.read.side_effect = [[score], [score, label], [label, score]]
        verify_weekly_score(ui, 22000)
        self.assertEqual(ui.read.call_count, 3)
        ui.read.side_effect = None
        for rows in ([score], [label], [row("0", 51, 653, 19, 31), label], [score, label, score]):
            ui.read.return_value = rows
            with self.assertRaises(RuntimeError):
                verify_weekly_score(ui, 22000)

    def test_real_merged_and_split_rows_below_balance(self):
        top = [row("7199", 908, 22, 56, 29), row("已满 800", 1053, 18, 128, 36)]
        for rows in (FULL, [row("本周掉落：1000/1000", 841, 71, 169, 19)],
                     SPLIT + [row("x", 933, 87, 28, 24)]):
            with self.subTest(rows=rows):
                self.assertEqual(weekly_drops(top + rows), (1000, 1000))
        self.assertIsNone(weekly_drops(top))
        self.assertEqual(weekly_drops(top + ZERO), (0, 1000))

    def test_traditional_and_separate_numeric_boxes_on_same_line(self):
        parts = [row("本週", 1058, 72, 36), row("掉落：", 1095, 72, 48),
                 row("７５０", 1146, 73, 32), row("／", 1179, 75, 7, 14),
                 row("２０００", 1187, 71, 42)]
        self.assertEqual(weekly_drops(parts[::-1]), (750, 2000))
        self.assertEqual(weekly_drops([row("本週掉落 1500 / 1500")]), (1500, 1500))
        self.assertEqual(weekly_drops([row("本周掉落:1000/2000")]), (1000, 2000))

    def test_never_guess_missing_digits_or_parse_other_counters(self):
        for text in ("7199", "余额：1000/1000", "本周最高分1000/1000", "1000/1000",
                     "本周掉落：9/9", "本周掉落：1/0", "本周掉落：0/0000",
                     "本周掉落：1001/1000", "本周掉落：-1/1000", "本周掉落：100/100",
                     "本周掉落：000/1000", "本周掉落：/1000", "本周掉落：0/",
                     "本周掉落：O/1000", "本周掉落：0/1OOO", "本周掉落：0/100",
                     "本周落：0/1000", "本周掉落01000", "本周掉落：0/1000/1000",
                     "本周掉落：1000/1000000", "本周掉落：1000/1000余"):
            with self.subTest(text=text):
                self.assertIsNone(weekly_drops([row(text)]))

    def test_reject_unrelated_geometry_and_conflicting_values(self):
        label = row("本周掉落：", 842, 70, 83, 18)
        for rows in ([], [label], [row("本周掉落:0/1000", 20, 70)],
                     [row("本周掉落:0/1000", 842, 21)], [row("本周掉落:0/1000", 850, 220)],
                     [label, row("0/1000", 924, 91, 65, 16)],
                     [label, row("0/1000", 1100, 70, 70, 18)],
                     [label, row("0/1000", 853, 70, 65, 18)],
                     FULL + ZERO, SPLIT + [row("0/1000", 924, 70, 65, 18)],
                     FULL + [row("0/1000", 924, 91, 65, 16)]):
            with self.subTest(rows=rows):
                self.assertIsNone(weekly_drops(rows))

    def test_repeated_reads_use_absolute_boxes_and_stop_after_agreement(self):
        ui = Mock()
        ui.read.side_effect = [FULL, SPLIT]
        self.assertEqual(read_weekly_drops(ui), (1000, 1000))
        self.assertEqual(ui.read.call_args_list, [call([815, 59, 445, 51], check_effects=True)] * 2)

    def test_four_header_frames_then_check_page_and_never_tap_unknown_screen(self):
        for frames, expected in (([ZERO, [], ZERO, ZERO], (0, 1000)),
                                 ([FULL, [], FULL, []], None),
                                 ([ZERO, FULL, ZERO, FULL], None), ([[], [], [], []], None)):
            with self.subTest(frames=frames):
                ui = Mock()
                ui.read.side_effect = frames + [[]]
                self.assertEqual(read_weekly_drops(ui), expected)
                self.assertEqual(ui.read.call_count, 4 if expected else 5)
                ui.tap.assert_not_called()

    def test_only_weekly_badge_amount_in_confirmed_limit_popup(self):
        self.assertEqual(limit_drops(LIMIT), (1000, 1000))
        tw = [row("道具獲取上限", 570, 100), row("鏽蝕之徽", 359, 158, 102, 28),
              row("已通過戰鬥獲取的數量：", 361, 192, 225), row("０／１０００", 606, 193),
              row("獲取上限重置時間：每週一 04:00", 361, 220)]
        self.assertEqual(limit_drops(tw[::-1]), (0, 1000))
        for rows in (LIMIT[1:], LIMIT[:3], LIMIT[:3] + LIMIT[4:], LIMIT[:-1], LIMIT + LIMIT[3:],
                     LIMIT[:4] + [row("已通过战斗获取的数量：855/1000【MAX】", 361, 341)] + LIMIT[5:],
                     LIMIT[:4] + [row("已通过战斗获取的数量：1855/1000", 361, 341)] + LIMIT[5:],
                     LIMIT[:-1] + [row("不重置", 562, 367)]):
            self.assertIsNone(limit_drops(rows))

    @staticmethod
    def detail_ui(frames, badge=857, close=True, returned=True):
        ui = Mock()
        deep = np.zeros((720, 1280, 3), dtype=np.uint8)
        deep[545:591, 1045:1230, 2] = 247
        deep[13:53, badge-20:badge+20] = 210
        panel = np.zeros_like(deep)
        if close:
            panel[94:124, 1031:1061, 2] = 211
        images = iter([([], deep)]*4 + [(DEEP, deep)] + [(rows, panel) for rows in frames]
                      + [(DEEP, deep if returned else panel)])
        def read(*args, **kwargs):
            rows, ui.frame = next(images)
            return rows
        ui.read.side_effect = read
        return ui

    def test_hint_expired_reads_same_item_twice_and_closes_before_return(self):
        for x in (857, 1075):
            ui = self.detail_ui([LIMIT, [], LIMIT, LIMIT], badge=x)
            self.assertEqual(read_weekly_drops(ui), (1000, 1000))
            self.assertEqual(ui.tap.call_args_list, [call(x, 34), call(1046, 109)])
        ui = self.detail_ui([LIMIT[:3]]*4)
        self.assertIsNone(read_weekly_drops(ui))
        self.assertEqual(ui.tap.call_count, 2)

    def test_missing_close_button_or_popup_still_visible_blocks_branching(self):
        for close in (False, True):
            ui = self.detail_ui([LIMIT, LIMIT], close=close, returned=False)
            with self.assertRaises(RuntimeError):
                read_weekly_drops(ui)
            self.assertEqual(ui.tap.call_count, 2 if close else 1)

    def test_dim_overlay_or_other_red_item_cannot_trigger_tap(self):
        ui = Mock()
        ui.frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        ui.frame[13:53, 1055:1095, 2] = 255
        ui.frame[545:591, 1045:1230, 2] = 244
        ui.read.side_effect = [[], [], [], [], DEEP]
        self.assertIsNone(read_weekly_drops(ui))
        ui.tap.assert_not_called()

    @patch("agent.custom.utils.ElysianCoins.retry_foreground_click", return_value=True)
    def test_resume_on_detail_checks_both_amount_and_cross_before_retry(self, click):
        ui = Mock()
        ui.context.tasker.controller.info = {"type": "win32", "hwnd": 123}
        panel = np.zeros((720, 1280, 3), dtype=np.uint8)
        panel[94:124, 1031:1061, 2] = 211
        deep = np.zeros_like(panel)
        deep[545:591, 1045:1230, 2] = 247
        deep[13:53, 837:877] = 210
        for check in (LIMIT, [], LIMIT[:-1]):
            frames = iter([(FULL, panel), (LIMIT, panel), (LIMIT, panel), (LIMIT, panel),
                           (LIMIT, panel), (check, panel), (LIMIT, panel), (DEEP, deep)])
            def read(*args, **kwargs):
                rows, ui.frame = next(frames)
                return rows
            ui.read.side_effect = read
            if check == LIMIT:
                self.assertEqual(read_weekly_drops(ui), (1000, 1000))
                click.assert_called_once_with(ui.context, (1046, 109))
            else:
                with self.assertRaises(RuntimeError):
                    read_weekly_drops(ui)
                click.assert_not_called()
            ui.tap.assert_called_once_with(1046, 109)
            ui.tap.reset_mock()
            click.reset_mock()

    def test_preparation_stop_is_not_masked_as_missing_text(self):
        ui = Mock()
        ui.read.side_effect = RuntimeError("战前准备已停止")
        with self.assertRaisesRegex(RuntimeError, "战前准备已停止"):
            read_weekly_drops(ui)
        ui.read.assert_called_once()
