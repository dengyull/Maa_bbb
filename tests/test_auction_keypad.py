"""一槌定暴富，竞拍键盘金额识别和按键回放。"""
import unittest

from agent.custom.utils.AuctionKeypad import keypad, keys
from agent.custom.utils.ShowRound import Screen


# 包含弹窗后方仍然可见的资金、历史出价和原界面的出价按钮。
BACKGROUND = [("竞拍时刻", 146, 30), ("1,388,500", 1209, 29), ("4.00万", 144, 171),
              ("10.0万", 144, 407), ("出价", 1145, 643)]
PANEL = [("出价", 638, 105), ("上次出价", 844, 466), ("清空", 843, 549),
         ("0", 434, 547), ("00", 571, 548), ("0000", 706, 548), ("出价", 640, 642)]


def screen(rows):
    return Screen([{"text": text, "box": [x-5, y-5, 10, 10]} for text, x, y in rows])


def pad(full, caption, extra=()):
    return screen([*BACKGROUND, *PANEL, (full, 638, 177), (caption, 637, 219), *extra])


class AuctionKeypadTest(unittest.TestCase):
    def test_initial_price_and_limits(self):
        self.assertEqual(keypad(pad("0", "可输入范围:0~1388500")), (0, 0, 1388500))
        self.assertEqual(keypad(pad("０", "可輸入範圍：40,000～1,388,500")), (0, 40000, 1388500))

    def test_price_requires_both_lines(self):
        for full, caption, amount in (("40,000", "4.00万", 40000),
                                      ("120,000", "12.0万", 120000),
                                      ("52800", "5.28萬", 52800)):
            with self.subTest(full=full):
                self.assertEqual(keypad(pad(full, caption)), (amount, None, None))

    def test_small_incomplete_input_repeats_the_exact_amount(self):
        self.assertEqual(keypad(pad("12", "12")), (12, None, None))
        self.assertEqual(keypad(pad("6,000", "0.60万")), (6000, None, None))
        for caption in ("", "1", "120", "12.0万"):
            self.assertEqual(keypad(pad("12", caption)), (-1, None, None))
        self.assertEqual(keypad(pad("120,000", "120000")), (-1, None, None))

    def test_unknown_and_ambiguous_amounts(self):
        for full, caption in [("0", "可输入范围:50000~49000"), ("0", ""),
                              ("4,000", "4.00万"), ("40,000", "4.00"),
                              ("40,000", "可输入范围:0~1388500"), ("40.000", "4.00万"),
                              ("40,00", "0.4万"), ("40,00O", "4.00万"), ("", "4.00万")]:
            with self.subTest(full=full, caption=caption):
                self.assertEqual(keypad(pad(full, caption)), (-1, None, None))
        self.assertEqual(keypad(pad("40,000", "4.00万", [("4", 537, 178)])), (-1, None, None))

    def test_background_is_not_a_keypad(self):
        self.assertIsNone(keypad(screen(BACKGROUND)))
        self.assertEqual(keypad(screen(BACKGROUND + PANEL[:-1])), (-1, None, None))

    def test_minimal_key_sequences(self):
        self.assertEqual(keys(40000), [(436, 385), (708, 549)])
        self.assertEqual(keys(120000), [(436, 303), (572, 303), (708, 549)])
        self.assertEqual(keys(100000), [(436, 303), (708, 549), (436, 549)])
        self.assertEqual(keys(50900), [(572, 385), (436, 549), (708, 467), (572, 549)])

    def test_forbidden_prices(self):
        for amount in (0, -1, 120001, 120000.0, True, "10000", None):
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                keys(amount)
