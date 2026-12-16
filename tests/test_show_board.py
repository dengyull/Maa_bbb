"""特别演出棋盘的离线像素测试，不依赖游戏截图、OCR 或控制器。"""

import unittest

import numpy as np

from agent.custom.utils.ShowBoard import (
    bench_slots,
    board_slots,
    card_costs,
    shop_cards,
    shop_roles,
)

GREEN = (157, 238, 7)
RED = (93, 93, 253)
OFF = (115, 115, 115)


def frame():
    return np.full((720, 1280, 3), (226, 246, 252), np.uint8)


def draw_slot(image, x, y, top=None, bottom=None, small=False):
    half_w, half_h = (38, 49) if small else (51, 66)
    rect = image[y - half_h : y + half_h, x - half_w : x + half_w]
    rect[:, :2] = rect[:, -2:] = (175, 210, 225)
    if top is None:
        return
    rect[:, 2:-2] = (185, 175, 170)
    if small:
        image[y + 1 : y + 8, x + 22 : x + 29] = top
        image[y + 11 : y + 18, x + 22 : x + 29] = bottom
    else:
        image[y + 1 : y + 12, x + 29 : x + 40] = top
        image[y + 14 : y + 24, x + 29 : x + 40] = bottom


class ShowBoardTests(unittest.TestCase):
    def test_first_round_empty_and_misplaced(self):
        image = frame()
        for y in (258, 444):
            for x in (578, 702):
                draw_slot(image, x, y)
        self.assertEqual(
            board_slots(image),
            [
                (578, 258, "empty"),
                (702, 258, "empty"),
                (578, 444, "empty"),
                (702, 444, "empty"),
            ],
        )
        draw_slot(image, 578, 258, OFF, RED)
        draw_slot(image, 702, 258, GREEN, GREEN)
        draw_slot(image, 578, 444, RED, OFF)
        self.assertEqual(
            board_slots(image),
            [
                (578, 258, "back"),
                (702, 258, "both"),
                (578, 444, "front"),
                (702, 444, "empty"),
            ],
        )

    def test_more_columns_and_resized_cards(self):
        for centers in (
            (454, 578, 702, 826),
            (330, 454, 578, 702, 826, 950),
            (318, 410, 502, 594, 686, 778, 870, 962),
        ):
            with self.subTest(columns=len(centers)):
                image = frame()
                small = len(centers) == 8
                for x in centers:
                    draw_slot(image, x, 258, GREEN, OFF, small)
                    draw_slot(image, x, 444, small=small)
                draw_slot(image, centers[-1], 444, OFF, GREEN, small)
                slots = board_slots(image)
                self.assertEqual(slots[: len(centers)], [(x, 258, "front") for x in centers])
                self.assertEqual(slots[len(centers) : -1], [(x, 444, "empty") for x in centers[:-1]])
                self.assertEqual(slots[-1], (centers[-1], 444, "back"))

    def test_dark_card_with_obscured_lamps_is_not_a_safe_destination(self):
        image = frame()
        for y in (258, 444):
            draw_slot(image, 578, y, GREEN, OFF)
            draw_slot(image, 702, y)
        draw_slot(image, 578, 258, OFF, OFF)
        self.assertEqual(board_slots(image), [])

    def test_bench_six_positions(self):
        image = frame()
        image[564:700, 275:1005] = (42, 43, 99)
        draw_slot(image, 330, 633, GREEN, OFF)
        draw_slot(image, 454, 633, GREEN, GREEN)
        draw_slot(image, 950, 633, OFF, GREEN)
        self.assertEqual(
            bench_slots(image),
            [
                (330, 633, "front"),
                (454, 633, "both"),
                (578, 633, "empty"),
                (702, 633, "empty"),
                (826, 633, "empty"),
                (950, 633, "back"),
            ],
        )

    def test_shop_prices_moving_arrows_and_sold_cards(self):
        image = frame()
        for x, color in zip(
            (376, 564, 752, 940, 1128),
            [
                (206, 206, 206),
                (175, 232, 128),
                (245, 212, 142),
                (239, 154, 214),
                (114, 196, 245),
            ],
        ):
            image[169:359, x - 68 : x + 68] = color
            image[312:353, x - 64 : x + 64] = (90, 90, 90)
            image[262:271, x + 50 : x + 59] = GREEN
            image[273:282, x + 50 : x + 59] = OFF
        image[273:282, 802:811] = GREEN
        image[262:271, 802:811] = OFF
        image[166:176, 301:307] = (4, 168, 255)
        image[180:190, 677:683] = (4, 168, 255)
        self.assertEqual(card_costs(image), [1, 2, 3, 4, 5])
        self.assertEqual(
            shop_cards(image),
            [
                (True, True),
                (True, False),
                (True, True),
                (True, False),
                (True, False),
            ],
        )
        image[169:359, 684:820] = (225, 240, 251)
        self.assertEqual(card_costs(image), [1, 2, 0, 4, 5])
        self.assertEqual(shop_cards(image)[2], (False, False))
        self.assertEqual(board_slots(image), [])

    def test_shop_roles_preserve_columns_and_reject_incomplete_cards(self):
        image = frame()
        for x, top, bottom in (
            (376, GREEN, OFF),
            (564, GREEN, GREEN),
            (752, OFF, OFF),
            (940, OFF, GREEN),
            (1128, RED, OFF),
        ):
            image[312:353, x - 64 : x + 64] = (90, 90, 90)
            image[262:271, x + 50 : x + 59] = top
            image[273:282, x + 50 : x + 59] = bottom
        self.assertEqual(shop_roles(image), ["front", "both", None, "back", None])
        # 即使有亮点，售罄后不再有完整羁绊栏，不能按可补位卡处理。
        image[312:353, 500:628] = (225, 240, 251)
        self.assertEqual(shop_roles(image), ["front", None, None, "back", None])
        self.assertFalse(shop_cards(image)[1][0])
        self.assertEqual(card_costs(image)[1], 0)

    def test_blank_or_wrong_size(self):
        blank = frame()
        for image in (blank, None, blank[::2, ::2]):
            self.assertEqual(shop_roles(image), [None] * 5)
        self.assertEqual(board_slots(blank), [])
        self.assertEqual(shop_cards(blank), [(False, False)] * 5)
        self.assertEqual(card_costs(blank), [0] * 5)
        for fn in (board_slots, bench_slots, shop_cards, card_costs):
            self.assertEqual(fn(None), [])
            self.assertEqual(fn(blank[::2, ::2]), [])


if __name__ == "__main__":
    unittest.main()
