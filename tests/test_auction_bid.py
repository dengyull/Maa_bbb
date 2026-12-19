"""一槌定暴富的回合决策回放。用内存中的 OCR 文字和选中框模拟同一帧。"""
import unittest
from unittest.mock import patch

import numpy as np

from agent.custom.utils.AuctionBid import Auction, Digits, bid, intelligence, seconds, value_range
from agent.custom.utils.ShowRound import Screen


def screen(*rows):
    return Screen([{"text": t, "box": [x - 5, y - 5, 10, 10]} for t, x, y in rows])


def playing(*rows, clock="00:50"):
    return screen(("竞拍时刻", 145, 30), (clock, 639, 31), ("1,388,500", 1209, 29),
                  ("出价", 1145, 643), ("出价中", 316, 229), *rows)


def offer(turn=1, value="43,900-55,900", clock="00:50", status="出价中"):
    return playing((f"第{turn}回合", 579, 109), (status, 315, 111), ("个人情报", 580, 644),
                   ("揭露藏品价值", 937, 103), (value, 1095, 102), ("第1回合", 579, 266),
                   ("10.0万", 190, 404), clock=clock)


def pad(amount="0", caption="可输入范围:0~1388500", clock="00:42"):
    return playing(("出价", 638, 105), ("清空", 843, 549), ("上次出价", 844, 466),
                   (amount, 638, 177), (caption, 637, 219), ("出价", 640, 642), clock=clock)


def waiting(clock="00:50", amount="117,000", caption="11.7万", status="出价中"):
    return screen(*pad(amount, caption, clock).lines, (status, 315, 111))


def receipt(turn, amount):
    return screen(("竞拍时刻", 145, 30), (f"第{turn}回合", 579, 109),
                  ("已出价", 368, 112), (amount, 1143, 642))


def result(value="169,000", dividend="+57,750"):
    return screen(("竞拍结束", 639, 59), ("跳过动画", 445, 120), ("退出", 1116, 613),
                  ("结算评价", 603, 476), ("分红收益", 605, 589), ("400,000", 643, 253),
                  (value, 637, 346), ("-231,000", 630, 437), (dividend, 621, 633))


class AuctionBidTest(unittest.TestCase):
    def setUp(self):
        self.auction = Auction()
        self.frame = np.zeros((720, 1280, 3), dtype=np.uint8)

    def decide(self, s):
        return self.auction.decide(s, self.frame)

    def open_pad(self, turn=1, value="43,900-55,900"):
        row = offer(turn, value)
        self.assertIsNone(self.decide(row))
        self.assertEqual(self.decide(row)[1:], (1145, 643))

    def test_confirm_only_after_target_has_gold_border(self):
        options = playing(("第1回合", 579, 109), ("情报选择中", 342, 112), ("确定", 639, 649),
                          ("随机至多揭示4件藏品的轮廓", 254, 525), ("独立鉴定", 595, 490),
                          ("完整揭示随机1件藏品", 641, 524), ("随机揭示1件3×1藏品的品质", 1091, 525))
        self.frame[435:439, 900:1220] = (90, 180, 245)
        self.assertEqual(self.decide(options), ("选择情报", 640, 504))
        self.frame.fill(0)
        self.frame[435:439, 480:800] = (90, 180, 245)
        self.assertEqual(self.decide(options), ("确认情报", 640, 651))

    def test_priority_and_exclusion_of_other_players_or_partial_cards(self):
        cards = [("重点辨识", 181, 490), ("随机至多揭示2件藏品的轮廓", 215, 515),
                 ("和品质", 153, 543), ("独立鉴定", 595, 490), ("查看金色藏品均价", 1080, 525)]
        chooser = ("情报选择中", 342, 112)
        confirm = ("确定", 639, 649)
        self.assertEqual(intelligence(playing(chooser, confirm, *cards)), 0)
        self.assertIsNone(intelligence(playing(chooser, *cards)))
        self.assertIsNone(intelligence(playing(("情报选择中", 342, 230), confirm, *cards)))
        self.assertIsNone(intelligence(playing(chooser, confirm, *cards[:3])))

    def test_value_range_uses_only_revealed_items(self):
        self.assertEqual(value_range(offer()), (43900, 55900))
        self.assertEqual(value_range(offer(value="43,900")), (43900, 43900))
        for value in ("???", "4,999", "55,900~43,900", "4.39万", ""):
            with self.subTest(value=value):
                self.assertIsNone(value_range(offer(value=value)))

    def test_bid_is_rounded_down_from_lower_bound_and_capped(self):
        self.assertEqual([bid((100000, 900000), turn) for turn in range(1, 6)],
                         [92000, 94000, 96000, 98000, 99000])
        self.assertEqual(bid((43900, 55900), 1), 40000)
        self.assertEqual(bid((151500, 423500), 2), 120000)
        for values, turn in ((None, 1), ((10000, 50000), 1), ((60000, 50000), 3),
                             ((40000, 60000), 0), ((40000, 60000), 6)):
            self.assertIsNone(bid(values, turn))

    def test_clock_and_own_status_gate_bids(self):
        self.assertEqual(seconds(offer(clock="01:00")), 60)
        for clock in ("00:60", "7", "", "02:01"):
            self.assertEqual(seconds(offer(clock=clock)), 0)
        for s in (offer(clock="00:07"), offer(status="已出价")):
            self.assertIsNone(self.decide(s))
            self.assertIsNone(self.decide(s))
        self.assertEqual(self.auction.target, 0)

    def test_readback_is_required_and_submit_happens_once(self):
        self.assertIsNone(self.decide(offer(value="36,400-48,400")))
        self.open_pad()
        self.assertEqual(self.decide(pad()), Digits(40000, [(436, 385), (708, 549)]))
        self.assertIsNone(self.decide(pad("40,000", "4.80万")))
        self.assertIsNone(self.decide(pad("40,000", "4.00万", "00:03")))
        exact = pad("40,000", "4.00万", "00:04")
        self.assertEqual(self.decide(exact)[1:], (640, 643))
        self.assertEqual(self.auction.submitted, {1: 40000})
        self.assertIsNone(self.decide(exact))
        self.assertIsNone(self.decide(offer()))

    def begin_unresponsive_submit(self):
        self.auction = Auction()
        self.frame[624:661, 470:808] = (84, 156, 239)
        self.open_pad(1, "127,800-155,100")
        self.assertEqual(self.decide(pad()).amount, 117000)
        self.assertEqual(self.decide(waiting())[1:], (640, 643))
        self.assertFalse(self.auction.verified)

    def test_stuck_keyboard_retries_once_then_requires_receipt(self):
        self.begin_unresponsive_submit()
        self.assertIsNone(self.decide(waiting("00:48")))
        action = self.decide(waiting("00:47"))
        self.assertIn("补按", action[0])
        self.assertEqual(action[1:], (640, 643))
        for n in range(46, 40, -1):
            self.assertIsNone(self.decide(waiting(f"00:{n}")))
        self.assertFalse(self.auction.verified)
        self.assertIsNone(self.decide(receipt(1, "11.7万")))
        self.assertEqual(self.auction.verified, {1: 117000})

    def test_unverified_price_never_reused_on_next_turn(self):
        self.begin_unresponsive_submit()
        self.open_pad(2, "125,000-140,000")
        self.assertIsInstance(self.decide(pad()), Digits)

    def test_retry_permission_lost_on_change_or_overlay(self):
        for page in (offer(), screen(), receipt(1, "11.7万"), waiting("00:49"),
                     waiting("00:04"), waiting("00:47", "17,000", "1.70万"),
                     waiting("00:47", caption="1.70万"), waiting("00:47", status="已出价"),
                     screen(*waiting("00:47").lines, ("确定", 643, 505))):
            with self.subTest(screen=page.text):
                self.begin_unresponsive_submit()
                self.assertIsNone(self.decide(waiting("00:48")))
                self.assertIsNone(self.decide(page))
                self.assertIsNone(self.decide(waiting("00:46")))
                self.assertIsNone(self.decide(waiting("00:45")))

    def test_no_retry_on_dim_or_stale_frame(self):
        self.begin_unresponsive_submit()
        for _ in range(3):
            self.assertIsNone(self.decide(waiting("00:50")))
        self.frame.fill(0)
        self.assertIsNone(self.decide(waiting("00:47")))
        self.assertIsNone(self.auction.pending)
        self.begin_unresponsive_submit()
        self.assertIsNone(self.decide(waiting("00:48")))
        with patch("agent.custom.utils.AuctionBid.time.monotonic", return_value=self.auction.pending.deadline + 1):
            self.assertIsNone(self.decide(waiting("00:47")))
        self.assertIsNone(self.auction.pending)

    def test_no_unplanned_or_out_of_range_bid(self):
        self.assertIsNone(self.decide(pad("40,000", "4.00万")))
        self.open_pad()
        for limits in ("0~39999", "40001~1388500"):
            self.assertIsNone(self.decide(pad(caption="可输入范围:" + limits)))
        self.assertEqual(self.decide(pad("40,000", "4.00万"))[1:], (844, 550))
        self.assertFalse(self.auction.submitted)

    def test_reuse_requires_matching_target_and_new_readback(self):
        self.open_pad(2, "151,500-423,500")
        self.assertEqual(self.decide(pad()).amount, 120000)
        self.assertEqual(self.decide(pad("120,000", "12.0万"))[1:], (640, 643))
        self.assertIsNone(self.decide(receipt(2, "12.0万")))
        self.open_pad(3, "161,500-433,500")
        self.assertIsNone(self.decide(offer(2)))
        self.assertEqual(self.decide(pad()), ("沿用上次出价", 840, 465))
        self.assertEqual(self.decide(pad("40,000", "4.00万"))[1:], (844, 550))
        self.assertNotIn(3, self.auction.submitted)
        self.assertEqual(self.decide(pad()).amount, 120000)
        self.assertEqual(self.decide(pad("120,000", "12.0万"))[1:], (640, 643))
        self.open_pad(4, "43,900-55,900")
        self.assertEqual(self.decide(pad()).amount, 43000)

    def test_end_requires_two_complete_and_consistent_readings(self):
        self.assertIsNone(self.decide(screen(("竞拍结束", 639, 59), ("退出", 1115, 613))))
        partial = result("7,500", "")
        self.assertEqual(self.decide(partial), ("跳过鉴定动画", 445, 120))
        self.assertIsNone(self.decide(partial))
        self.assertIsNone(self.decide(result()))
        self.assertIsNone(self.decide(partial))
        self.assertIsNone(self.decide(result()))
        self.assertEqual(self.decide(result()), ("离开结算", 1116, 613))
        self.assertEqual(self.auction.result, ("400,000", "169,000", "-231,000", "+57,750"))

    def test_zero_dividend_misread_as_letter_requires_two_hollow_digits_in_sequence(self):
        page = result(dividend="I")
        red = (132, 132, 245)
        # 空白、单根竖线，以及旁边仍有其他红色数字均不能当作 0。
        self.decide(page)
        self.assertIsNone(self.auction.result)
        self.frame[618:648, 565:583] = red
        self.decide(page)
        self.assertIsNone(self.auction.result)
        self.frame[623:643, 572:576] = 0
        self.frame[618:648, 601:610] = red
        self.decide(page)
        self.assertIsNone(self.auction.result)
        self.frame[618:648, 601:610] = 0
        self.assertIsNone(self.decide(page))
        self.assertEqual(self.auction.result[-1], "0")
        self.assertEqual(self.decide(page), ("离开结算", 1116, 613))

    def test_separate_label_does_not_prefix_coin_icon_to_price(self):
        for text in ("257,000-354,000", "257,000"):
            page = screen(("揭露藏品价值6", 923, 103), (text, 1094, 102))
            self.assertEqual(value_range(page)[0], 257000)
        self.assertIsNone(value_range(offer(value="25,70,00-354,000")))
        self.assertIsNone(value_range(screen(("12,000", 1034, 101), ("25,000", 1129, 103))))
        self.assertEqual(value_range(screen(("揭露藏品价值233,600-334,500", 1020, 103))),
                         (233600, 334500))

    def test_missing_first_digit_requires_clear_and_verification(self):
        self.open_pad(1, "181,100-246,100")
        for _ in range(2):
            self.assertEqual(self.decide(pad()).amount, 120000)
            self.assertEqual(self.decide(pad("20,000", "2.00万")), ("清除不匹配金额", 844, 550))
            self.assertFalse(self.auction.submitted)
        self.assertEqual(self.decide(pad()).amount, 120000)
        self.assertEqual(self.decide(pad("120,000", "12.0万"))[1:], (640, 643))
        self.assertFalse(self.auction.verified)
        for tag, y in [("12.0万", 229), ("2.00万", 112), ("12.0万", 112)]:
            page = screen(("竞拍时刻", 145, 30), ("第1回合", 579, 109),
                          ("已出价", 368, y), (tag, 1143, 642))
            self.assertIsNone(self.decide(page))
            self.assertEqual(bool(self.auction.verified), y == 112 and tag == "12.0万")
        self.assertEqual(self.auction.verified, {1: 120000})

    def test_missing_four_zero_key_clears_and_retries_without_bidding_twelve(self):
        self.open_pad(3, "137,200-496,100")
        self.assertEqual(self.decide(pad()).amount, 120000)
        self.assertEqual(self.decide(pad("12", "12")), ("清除不匹配金额", 844, 550))
        self.assertFalse(self.auction.submitted)
        self.assertEqual(self.decide(pad()).amount, 120000)
        self.assertEqual(self.decide(pad("120,000", "12.0万"))[1:], (640, 643))
        self.assertEqual(self.auction.submitted, {3: 120000})

    def test_numeric_caption_never_authorizes_a_small_bid(self):
        self.auction.target = 12
        self.auction.edits = 1
        self.assertIsNone(self.decide(pad("12", "12")))
        self.assertFalse(self.auction.submitted)

    def test_winner_banner_is_a_separate_step_from_leaving_results(self):
        header = (("竞拍结束", 639, 59), ("退出", 1115, 613), ("600,000", 839, 391))
        self.assertIsNone(self.decide(screen(*header, ("成交价格", 603, 213))))
        self.assertEqual(self.decide(screen(*header, ("成交价格", 839, 350))),
                         ("关闭成交横幅", 1115, 613))
        self.assertIsNone(self.auction.result)
        self.assertEqual(self.decide(result("0", ""))[0], "跳过鉴定动画")
        self.assertIsNone(self.decide(result()))
        self.assertEqual(self.decide(result())[0], "离开结算")
