"""特别演出局内流程的离线回放。仅用合成 OCR 框、棋子和 BGR 色块。"""

import unittest

import numpy as np

from agent.custom.utils.ShowRound import (
    Screen,
    free_refresh,
    item_slots,
    open_positions,
    place,
    row,
    target,
    value,
)


def word(text, x, y):
    return {"text": text, "box": [x - 15, y - 10, 30, 20]}


def board_words():
    return [
        word("购买经验", 168, 664),
        word("棋子数 ３／４", 359, 125),
        word("开始战斗", 1166, 486),
        word("前排区域", 640, 167),
    ]


class RoundScreenTests(unittest.TestCase):
    def test_board_and_shop_require_context(self):
        hud = board_words()
        self.assertEqual(Screen(hud).stage, "board")
        self.assertEqual(Screen(hud + [word("刷新：", 1090, 477)]).stage, "shop")
        odds = [word(t, x, 473) for t, x in zip(("65%", "25%", "10%", "0%"), (440, 555, 663, 882))]
        self.assertEqual(Screen(hud + odds).stage, "shop")
        for words in (
            [],
            hud[:1],
            hud[1:],
            odds,
            [word("刷新", 1099, 477)],
            [word("角色名录", 1100, 588), word("推荐阵容", 1222, 80)],
        ):
            with self.subTest(words=words):
                self.assertIsNone(Screen(words).stage)

    def test_popups_take_precedence_over_dimmed_board(self):
        for stage, text, x, y in (
            ("weather", "当前天气", 640, 183),
            ("item", "使用道具", 639, 152),
            ("loot", "4获得道具", 623, 201),
            ("loot", "百宝戏箱", 642, 192),
            ("target", "请选择棋子来应用道具效果", 638, 97),
            ("target", "取消选择", 1161, 127),
            ("details", "当前阶段", 639, 80),
            ("details", "相关羁绊", 77, 177),
            ("runes", "选择专属戏注", 639, 56),
            ("runes", "剩余刷新次数", 641, 102),
        ):
            with self.subTest(stage=stage, text=text):
                self.assertEqual(Screen(board_words() + [word(text, x, y)]).stage, stage)

    def test_fight_and_result_hints_are_scoped_to_their_regions(self):
        self.assertIsNone(Screen([word("取得5~7场胜场进度，视为对局胜利", 490, 439)]).stage)
        for indicator in (word("轮次７／２０", 629, 115), word("X2", 1227, 78), word("×1", 1227, 78)):
            self.assertEqual(Screen([indicator]).stage, "fight")
        for text in ("对局胜利", "对战失败", "对局失败", "活力值结算", "胜利累计"):
            with self.subTest(text=text):
                result = Screen(
                    [
                        word(text, 638, 189),
                        word("下一回合将发放百宝戏箱", 781, 671),
                        word("下一回合将选择专属戏注", 781, 672),
                    ]
                )
                self.assertEqual(result.stage, "result")
        self.assertIsNone(
            Screen(
                [word("胜利", 733, 27), word("0/8", 853, 28), word("对局失败", 85, 230), word("X2", 480, 492)]
            ).stage
        )

    def test_text_order_hit_and_nfkc(self):
        screen = Screen(
            [
                word("继续 对决", 782, 617),
                word("　", 300, 380),
                word("活力值结算", 632, 392),
                word("继续对局", 234, 597),
            ]
        )
        self.assertEqual(screen.text, "活力值结算 继续对局 继续对决")
        self.assertEqual(screen.hit("继续对[局决战]", 610, 552, 1000, 653), (782, 617))
        self.assertIsNone(screen.hit("继续对[局决战]", 265, 102, 465, 146))

    def test_rune_columns_join_title_and_effect_without_refresh_or_header(self):
        screen = Screen(
            [
                word("选择专属戏注", 636, 60),
                word("剩余刷新次数", 637, 94),
                word("刷新", 325, 572),
                word("点击选择", 640, 653),
                word("８０金币", 568, 412),
                word("成长基金", 640, 357),
                word("到达备演区等级７时，获得", 641, 388),
                word("买一送一", 956, 357),
                word("获得８金币", 877, 388),
                word("压岁钱", 325, 357),
                word("所有棋子攻击力提高５％", 322, 388),
            ]
        )
        self.assertEqual(
            screen.runes,
            ["压岁钱所有棋子攻击力提高5%", "成长基金到达备演区等级7时,获得80金币", "买一送一获得8金币"],
        )
        self.assertEqual(Screen([word("压岁钱", 325, 357)]).runes, ["压岁钱", "", ""])

    def test_shop_split_names_keep_original_slots_and_skip_prices(self):
        screen = Screen(
            [
                word("群演", 791, 295),
                word("利托斯特", 727, 295),
                word("B", 329, 195),
                word("比安卡·天光", 379, 295),
                word("·喵", 980, 295),
                word("帕朵菲莉丝", 924, 295),
                word("李素裳", 1101, 295),
                word("逍游", 1157, 295),
                word("１", 760, 384),
                word("0%", 557, 476),
            ]
        )
        self.assertEqual(screen.roster, ["比安卡·天光", "", "利托斯特群演", "帕朵菲莉丝·喵", "李素裳逍游"])

    def test_traits_ignore_thresholds_and_enemy_sidebar(self):
        screen = Screen(
            [
                word("黄金庭院", 127, 259),
                word("枪手", 115, 339),
                word("黄金庭院-女生部", 148, 184),
                word("3/6/9", 112, 216),
                word("专属戏注", 114, 403),
                word("辅助", 1137, 187),
                word("工作狂热", 1160, 337),
            ]
        )
        self.assertEqual(screen.traits, ["黄金庭院-女生部", "黄金庭院", "枪手"])

    def test_population_and_level_are_not_round_wins_or_experience(self):
        hud = [word("０／８", 859, 24), word("０／１２", 208, 583), word("等级２", 71, 584)]
        self.assertIsNone(Screen(hud).population)
        self.assertEqual(Screen(hud).level, 2)
        for raw, expected in (
            ("棋子数 0/3", (0, 3)),
            ("棋子数 １１／１２", (11, 12)),
            ("棋子数5/4", None),
            ("棋子数0/0", None),
            ("棋子数4/13", None),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(Screen(hud + [word(raw, 357, 126)]).population, expected)
        self.assertEqual(Screen([word("等级99", 77, 581)]).level, 0)

    def test_gold_ignores_income_price_and_refresh_cost(self):
        hud = [
            word("下回合固定金币", 1111, 623),
            word("+11", 1241, 622),
            word("4", 75, 665),
            word("2", 1184, 471),
            word("Space", 1171, 683),
        ]
        self.assertIsNone(Screen(hud).gold)
        for digits, amount in (
            ("０１４", 14),
            ("9", 9),
            ("0", 0),
            ("300", None),
            ("1014", None),
            ("QG", None),
        ):
            with self.subTest(digits=digits):
                self.assertEqual(Screen(hud + [word(digits, 1081, 666)]).gold, amount)


class RoundPixelTests(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((720, 1280, 3), np.uint8)

    def test_item_slots_in_row_order_and_after_compaction(self):
        self.assertEqual(item_slots(self.frame), [])
        icons = [(1097, 198), (1162, 198), (1227, 263), (1097, 328)]
        for x, y in icons:
            self.frame[y - 20 : y + 20, x - 20 : x + 20] = (159, 230, 117)
        self.frame[197:202, 1227:1232] = 255
        self.assertEqual(item_slots(self.frame), icons)
        self.frame[:, 1140:] = 0
        self.frame[246:, :] = 0
        self.assertEqual(item_slots(self.frame), icons[:1])

    def test_free_refresh_requires_green_counter_above_button(self):
        self.frame[468:485, 1125:1144] = (40, 215, 245)
        self.frame[417:422, 1083:1092] = (245, 245, 245)
        self.assertFalse(free_refresh(self.frame))
        self.frame[417:423, 1128:1133] = (138, 233, 119)
        self.assertTrue(free_refresh(self.frame))

    def test_rank_increases_rarity_score_only_on_occupied_slots(self):
        for quality, color in enumerate(
            ((208, 208, 208), (136, 228, 129), (244, 209, 141), (231, 154, 215), (110, 198, 245)), start=1
        ):
            with self.subTest(quality=quality):
                self.frame.fill(0)
                self.frame[211:272, 536:620] = color
                self.assertEqual(value(self.frame, (578, 258, "front")), quality)
                self.frame[199:218, 534:554] = (4, 184, 243)
                self.assertEqual(value(self.frame, (578, 258, "front")), quality + 2)
                self.assertEqual(value(self.frame, (578, 258, "empty")), 0)


class RoundPlacementTests(unittest.TestCase):
    def test_front_only_reserves_cannot_fill_back_row(self):
        slots = [(578, 258, "front"), (702, 258, "front"), (578, 444, "empty"), (702, 444, "empty")]
        bench = [(330, 633, "front"), (454, 633, "front")]
        self.assertEqual(open_positions(slots, bench, (2, 3)), (1, {"back"}))
        for kind in ("both", "back"):
            self.assertEqual(open_positions(slots, bench + [(578, 633, kind)], (2, 3)), (0, set()))
        slots[0] = (578, 258, "both")
        self.assertEqual(open_positions(slots, bench, (2, 3)), (0, set()))
        self.assertEqual(open_positions(slots, bench, (2, 4)), (1, {"back"}))
        self.assertEqual(open_positions(slots, [], (2, 3)), (1, {"front", "back"}))

    def test_mismatched_or_unobserved_board_does_not_infer_free_rows(self):
        slots = [(578, 258, "front"), (702, 258, "empty"), (578, 444, "empty"), (702, 444, "empty")]
        for pop in (None, (2, 3), (1, 5), (1, 1)):
            self.assertIsNone(open_positions(slots, [], pop))
        self.assertIsNone(open_positions([], [], (1, 3)))
        slots[0] = (578, 258, "back")
        self.assertIsNone(open_positions(slots, [], (1, 3)))

    def test_misplaced_pardofelis_swaps_with_flexible_front_before_filling(self):
        front = (578, 258, "front")
        flexible = (702, 258, "both")
        wrong = (578, 444, "front")
        slots = [front, flexible, wrong, (702, 444, "empty")]
        bench = [(454, 633, "both")]
        self.assertEqual(place(slots, bench, (3, 3), lambda _: 1), (wrong, flexible))
        self.assertEqual(place(slots, bench, (3, 4), lambda _: 1), (wrong, flexible))

    def test_red_lights_corrected_by_empty_slot_or_cross_swap(self):
        wrong = (578, 258, "back")
        opposite = (578, 444, "front")
        free = (702, 444, "empty")
        self.assertEqual(place([wrong, opposite], [], (2, 2), lambda _: 1), (wrong, opposite))
        self.assertEqual(place([wrong, free], [], (1, 1), lambda _: 1), (wrong, free))

    def test_replace_bad_position_with_compatible_reserve(self):
        wrong = (578, 258, "back")
        reserve = (454, 633, "front")
        slots = [wrong, (578, 444, "back")]
        self.assertEqual(place(slots, [reserve], (2, 2), lambda _: 1, replace=False), (reserve, wrong))
        self.assertIsNone(place(slots, [], (2, 2), lambda _: 1))

    def test_fill_best_reserve_into_row_with_more_space(self):
        slots = [(578, 258, "empty"), (702, 258, "front"), (578, 444, "empty"), (702, 444, "empty")]
        bench = [(330, 633, "empty"), (454, 633, "front"), (578, 633, "both")]
        self.assertEqual(
            place(slots, bench, (1, 3), lambda slot: slot[0], replace=False), (bench[2], slots[2])
        )
        self.assertIsNone(place(slots, bench, (1, 1), lambda _: 1))
        self.assertIsNone(place(slots, bench, None, lambda _: 1))

    def test_move_flexible_piece_to_make_room_for_front_only_reserve(self):
        flex = (702, 258, "both")
        vacant = (578, 444, "empty")
        slots = [(578, 258, "front"), flex, vacant, (702, 444, "back")]
        self.assertEqual(place(slots, [(330, 633, "front")], (3, 4), lambda _: 1), (flex, vacant))

    def test_full_roster_only_replaces_compatible_piece_after_clear_upgrade(self):
        slots = [(578, 258, "front"), (702, 258, "both"), (578, 444, "back")]
        bench = [(330, 633, "front")]
        scores = {slots[0]: 4, slots[1]: 2, slots[2]: 1, bench[0]: 3}
        self.assertIsNone(place(slots, bench, (3, 3), scores.get))
        scores[bench[0]] = 4
        self.assertEqual(place(slots, bench, (3, 3), scores.get), (bench[0], slots[1]))
        self.assertIsNone(place(slots, bench, (3, 3), scores.get, replace=False))

    def test_full_court_moves_flexible_outsider_before_promoting_front_reserve(self):
        # 第四回合 5/5，场上已有一男三女，前排候补能开齐两个庭院分支。
        front = [(x, 258, "front") for x in (454, 578, 702)]
        free = (826, 258, "empty")
        outsider = (454, 444, "both")
        court = (578, 444, "both")
        reserve = (330, 633, "front")
        scores = dict(zip(front, (18, 19, 19)))
        scores.update({outsider: 1, court: 17, reserve: 18})
        slots = front + [free, outsider, court, (702, 444, "empty"), (826, 444, "empty")]
        self.assertEqual(place(slots, [reserve], (5, 5), scores.get), (outsider, free))

        # 每次都从新画面决策，先确认移位，再换人，换完不再挪回。
        moved = (826, 258, "both")
        scores[moved] = scores[outsider]
        slots[3:5] = [moved, (454, 444, "empty")]
        self.assertEqual(place(slots, [reserve], (5, 5), scores.get), (reserve, moved))
        promoted, benched = (826, 258, "front"), (330, 633, "both")
        scores.update({promoted: scores[reserve], benched: scores[outsider]})
        slots[3] = promoted
        self.assertIsNone(place(slots, [benched], (5, 5), scores.get))

    def test_full_roster_cross_row_setup_requires_a_legal_upgrade(self):
        flexible = (454, 258, "both")
        fixed = (578, 258, "front")
        free = (454, 444, "empty")
        back = (578, 444, "back")
        reserve = (330, 633, "back")
        slots = [flexible, fixed, free, back]
        scores = {flexible: 2, fixed: 1, back: 5, reserve: 4}
        self.assertEqual(place(slots, [reserve], (3, 3), scores.get), (flexible, free))
        self.assertIsNone(place(slots, [reserve], (3, 3), scores.get, replace=False))
        self.assertIsNone(place(slots, [reserve], None, scores.get))
        self.assertIsNone(place(slots, [reserve], (4, 4), scores.get))
        self.assertIsNone(place([flexible, fixed, back], [reserve], (3, 3), scores.get))
        self.assertIsNone(place([fixed, free, back], [reserve], (2, 2), scores.get))
        scores[reserve] = 3
        self.assertIsNone(place(slots, [reserve], (3, 3), scores.get))
        scores[reserve] = 7
        self.assertEqual(place(slots, [reserve], (3, 3), scores.get), (reserve, back))

    def test_target_uses_actual_row_and_avoids_duplicate_equipment(self):
        front = (578, 258, "both")
        back = (702, 444, "both")
        waiting = (330, 633, "front")
        empty = (578, 444, "empty")
        scores = {front: 3, back: 2, waiting: 5}
        self.assertEqual((row(front), row(back)), ("front", "back"))
        for order, expected in (("carry", front), ("front", front), ("back", back), ("bench", waiting)):
            with self.subTest(order=order):
                self.assertEqual(target(order, [front, empty, back], [waiting], scores.get, {}), expected)
        self.assertEqual(target("carry", [front, back], [], scores.get, {front[:2]: 1}), back)
        self.assertIsNone(target("carry", [empty], [waiting], scores.get, {}))
        self.assertIsNone(target("bench", [], [], scores.get, {}))


if __name__ == "__main__":
    unittest.main()
