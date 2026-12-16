"""「特别演出大作战」离线回放。输入均为文字、价格、箭头，不加载 Maa 或客户端。"""

import unittest

from agent.custom.utils.ShowBuild import Build

FIRST_SHOP = ["比安卡·天光", "格蕾修·画手", "利托斯特 群演", "帕朵菲莉丝·喵", "李素裳逍游"]
SECOND_SHOP = ["利托斯特 群演", "千劫·厨师", "娜赫拉", "维尔薇·发明家", "阿婕塔·赞助商"]
FIRST_RUNES = [
    "压岁钱 战斗胜利使所有棋子攻击力永久提高5%；战斗失败获得4金币",
    "成长基金 到达备演区等级7时，获得80金币",
    "买一送一 获得8金币；每回合备战阶段首次购买灰色或绿色稀有度棋子时，额外获得1个相同棋子",
]
WEATHER = (
    "我的主场 使所有蓝色稀有度棋子的攻击力提高20%，蓝色稀有度棋子总计每有1阶，生命值提高1%"
    "皆大欢喜 使基础攻击力最高的棋子造成的伤害降低10%，使其余棋子造成的伤害提高20%"
)


class ShowBuildTests(unittest.TestCase):
    def test_daily_keeps_garden_over_unrelated_upgrades(self):
        daily = Build(daily=True)
        daily.update(["护卫", "术士", "剑士"])
        self.assertEqual(daily.style, "黄金庭院")
        self.assertEqual(daily.choose_card(["利托斯特", "千劫", "李素裳"], [1, 1, 1], [1, 0, 1], 7, 1), 1)
        self.assertEqual(daily.choose_card(["比安卡", "格蕾修"], [1, 1], [1, 0], 6, 1), 1)
        self.assertEqual(daily.choose_card(["科斯魔少年", "利托斯特"], [2, 1], [0, 1], 7, 2, fill=False), 0)
        self.assertEqual(daily.choose_card(["樱白领", "瑟拉珮姆"], [2, 2], [0, 1], 7, 2), 0)
        self.assertEqual(daily.choose_card(["帕朵·喵", "利托斯特"], [1, 1], [0, 1], 7, 1), 0)
        daily.progress(1, 4)
        self.assertEqual(daily.choose_rune(["大洗牌 获得24金币", "童年的纸飞机"]), 1)

    def setUp(self):
        self.build = Build()

    def test_five_court_members_must_include_both_dorms(self):
        daily = Build(daily=True)
        daily.set_court(["女生部落"] * 4 + ["男生宿舍"])
        self.assertTrue(daily.forming)
        self.assertEqual(daily.choose_card(["樱白领", "苏医生"], [2, 3], [1, 0], 8, 3), 1)
        self.assertGreater(daily.court_bonus("男生宿舍", False), daily.court_bonus("女生部落", True))
        daily.set_court(["女生部落"] * 3 + ["男生宿舍"] * 2)
        self.assertFalse(daily.forming)
        self.assertGreater(daily.court_bonus("男生宿舍", True), daily.court_bonus("女生部落", False))
        daily.set_court(["男生宿舍"] * 3 + ["女生部落"] * 2)
        self.assertTrue(daily.forming)
        self.assertEqual(daily.choose_card(["千劫", "伊甸"], [1, 1], [0, 0], 8, 3), 1)

    def test_real_card_aliases(self):
        daily = Build(daily=True)
        self.assertEqual(daily.choose_card(["苏莎娜", "干劫 厨师"], [1, 1], [1, 0], 8, 2), 1)
        self.assertEqual(daily.choose_card(["符华·渡尘", "华·学生"], [2, 3], [1, 0], 8, 4), 1)

    def test_first_shop_prefers_affordable_upgrade_then_missing_defender(self):
        self.build.update(["黄金庭院-男生宿", "狂战", "护卫"], WEATHER)
        self.assertEqual(self.build.style, "黄金庭院-男生宿舍")
        self.assertEqual(self.build.choose_card(FIRST_SHOP, [1] * 5, [0, 0, 1, 0, 0], 7, 1), 2)
        self.assertEqual(self.build.choose_card(FIRST_SHOP, [1, 1, 0, 1, 1], [], 6, 1), 0)

    def test_both_dorms_then_weather_and_hero_upgrades(self):
        self.build.update([], WEATHER)
        self.build.update(["黄金庭院-男生宿", "黄金庭院", "黄金庭院-女生部"])
        self.assertEqual(self.build.style, "黄金庭院")
        self.assertEqual(self.build.choose_card(SECOND_SHOP, [1, 1, 2, 3, 2], [1, 1], 14, 2), 1)
        self.assertEqual(self.build.choose_card(SECOND_SHOP, [0, 0, 2, 3, 2], [], 12, 2), 3)
        self.assertEqual(self.build.choose_card(SECOND_SHOP, [0, 0, 2, 3, 2], [], 2, 2), 2)

    def test_unknown_sold_and_unaffordable_are_not_purchased(self):
        self.assertIsNone(
            self.build.choose_card(["", "已售", "B", "阿婕塔", "游云"], [1, 1, 1, 0, 5], [True] * 5, 4, 2)
        )
        self.assertIsNone(self.build.choose_card(FIRST_SHOP, [1] * 5, [], 0, 1))
        self.assertIsNone(self.build.choose_card([], [], [], 4, 1))

    def test_do_not_buy_unrelated_bench_pieces(self):
        self.build.update(["七术"])
        self.assertIsNone(self.build.choose_card(["千劫"], [1], [], 5, 3, fill=False))
        self.assertEqual(self.build.choose_card(["千劫"], [1], [], 5, 3), 0)
        self.assertEqual(self.build.choose_card(["千劫"], [1], [True], 5, 3, fill=False), 0)
        self.assertEqual(self.build.choose_card(["千劫", "阿婕塔·赞助商"], [1, 2], [], 5, 3, fill=False), 1)

    def test_incomplete_ocr_does_not_reindex_prices_or_invent_upgrades(self):
        self.assertEqual(self.build.choose_card(["", "灯", "希儿"], [1, 1], [True], 1, 2), 1)
        self.assertIsNone(self.build.choose_card(["灯"], [], [True], 2, 2))

    def test_board_order_and_update_after_replacing_pieces(self):
        self.build.update(["工作狂热", "护卫"])
        self.assertEqual(self.build.style, "工作狂热")
        self.assertEqual(self.build.choose_card(["比安卡", "利托斯特"], [1, 1], [], 3, 2), 1)
        self.build.update(["专属戏注", "2/4/6"])
        self.assertEqual(self.build.style, "工作狂热")
        self.build.update(["摸鱼大师", "辅助"])
        self.assertEqual(self.build.choose_card(["格蕾修", "帕朵菲莉丝·喵"], [1, 1], [], 3, 2), 1)
        self.build.update(["休伯利安１１号", "剑士"])
        self.assertEqual(self.build.style, "休伯利安11号")
        self.assertEqual(self.build.choose_card(["比安卡", "李素裳·逍游"], [1, 1], [], 3, 2), 1)

    def test_su_is_not_susannah(self):
        self.build.update(["黄金庭院-男生宿"])
        self.assertEqual(self.build.choose_card(["苏莎娜", "苏"], [1, 2], [], 3, 2), 1)
        self.build.update(["盐雪圣城"])
        self.assertEqual(self.build.choose_card(["苏", "苏莎娜"], [1, 2], [], 3, 2), 1)

    def test_same_character_has_different_traits_by_variant_and_rarity(self):
        self.build.update(["天命之光"])
        for role, costs in (("李素裳", [1, 4]), ("比安卡", [1, 3]), ("符华", [3, 2])):
            with self.subTest(role=role):
                self.assertEqual(self.build.choose_card([role, role], costs, [], 4, 3), 1)
        self.build.update(["黄金庭院-女生部", "黄金庭院", "枪手"])
        self.assertEqual(self.build.style, "黄金庭院-女生部落")
        self.assertIsNone(self.build.choose_card(["符华·渡尘"], [2], [], 3, 3, fill=False))

    def test_shop_refresh_second_round_keeps_team_role(self):
        names = ["比安卡·天光", "符华·渡尘", "缇米 米朵", "塞西莉亚", "瑟拉珮姆 编剧"]
        for trait, expected in (("护卫", 0), ("狂战", 1), ("剑士", 2), ("工作狂热", 3), ("七术", 4)):
            with self.subTest(trait=trait):
                self.build.update([trait])
                self.assertEqual(self.build.choose_card(names, [1, 2, 2, 1, 2], [], 9, 2), expected)

    def test_weather_can_change_the_pick_and_survives_empty_updates(self):
        self.assertEqual(self.build.choose_card(["娜赫拉", "维尔薇"], [2, 3], [], 4, 2), 0)
        self.build.update([], WEATHER)
        self.build.update([])
        self.assertEqual(self.build.choose_card(["娜赫拉", "维尔薇"], [2, 3], [], 4, 2), 1)
        self.build.update([], "皆大欢喜")
        self.assertEqual(self.build.choose_rune(["基础攻击力最高的棋子伤害提高", "全队伤害提高"]), 1)

    def test_rune_choice_depends_on_stage(self):
        self.build.update([], WEATHER)
        self.assertEqual(self.build.choose_rune(FIRST_RUNES), 0)
        self.build.choose_card(FIRST_SHOP, [1] * 5, [], 6, 5)
        self.assertEqual(self.build.choose_rune(FIRST_RUNES), 1)
        self.assertEqual(self.build.runes, FIRST_RUNES[:2])
        self.assertEqual(Build().runes, [])

    def test_selected_runes_change_style_and_future_shop_decisions(self):
        self.build.update(["狂战", "护卫"])
        self.assertEqual(self.build.choose_rune(["七术羁绊", "护卫羁绊"]), 1)
        self.assertEqual(self.build.style, "护卫")
        self.assertEqual(self.build.choose_card(["千劫", "比安卡"], [1, 1], [], 3, 2), 1)
        self.build.update(["七术", "辅助"])
        self.assertEqual(self.build.style, "七术")
        self.assertEqual(self.build.choose_rune(["", "买一送一"]), 1)
        self.assertEqual(self.build.choose_card(["伊甸", "娜赫拉"], [3, 2], [], 4, 5), 1)

    def test_empty_rune_ocr_does_not_create_false_history(self):
        self.assertIsNone(self.build.choose_rune(["", " ", ""]))
        self.assertEqual(self.build.runes, [])
        self.assertEqual(self.build.choose_rune(["", "提高全体伤害", ""]), 1)
        self.assertEqual(self.build.choose_rune(["", "提高全体伤害", ""]), 1)
        self.assertEqual(self.build.runes, ["提高全体伤害"])

    def test_never_sell_entire_team_for_a_rune(self):
        options = [
            "治愈之泉 辅助棋子施放技能时生命值回复提高60%",
            "绝境意志 后崩坏书触发时使所有棋子的攻击力提高40%",
            "洗洗睡吧 出售备演区和候补区上的所有棋子，获得20金币、10次免费刷新和2个随机蓝色道具",
        ]
        for build in (self.build, Build(daily=True)):
            self.assertNotEqual(build.choose_rune(options), 2)
            self.assertIsNone(build.choose_rune(["出售备演区和候补区上的所有棋子", "洗洗睡吧", ""]))
        daily = Build(daily=True)
        self.assertEqual(daily.refresh_rune(options), 2)
        self.assertFalse(daily.runes)
        self.assertIsNone(daily.refresh_rune(["识从天降 获得8金币", "洗洗睡吧", "绝境意志"]))
        self.assertIsNone(Build(daily=True).choose_rune(["大洗牌", options[2], "洗洗睡吧"]))

    def test_late_guard_prefers_gold_to_low_cost_bench_copy(self):
        self.build.update(["护卫", "黄金庭院-男生宿", "黄金庭院"])
        shop = ["芽衣队长", "维尔薇·发明家", "失序时空", "丽塔·月魂", "虚空万藏"]
        self.assertEqual(self.build.choose_card(shop, [3, 3, 4, 4, 5], [False] * 5, 10, 6, fill=False), 4)
        self.assertEqual(self.build.choose_card(["帕朵菲莉丝", "虚空万藏"], [1, 5], [True, False], 7, 6), 1)

    def test_reroll_board_only_when_falling_behind(self):
        runes = ["赤鸢外包获得2个随机A级紫色稀有度棋子", "大洗牌获得24金币;所有棋子立即随机变化"]
        self.build.progress(4, 4)
        self.assertEqual(self.build.choose_rune(runes), 0)
        self.build.progress(1, 4)
        self.assertEqual(self.build.choose_rune(runes), 1)

    def test_support_means_only_the_next_purple_purchase(self):
        self.build.choose_rune(["支援 获得10金币，购买下一个紫色稀有度棋子时额外获得2张相同棋子"])
        self.build.purchased(1)
        self.assertEqual(self.build.choose_card(["李素裳"], [4], [], 8, 5, fill=False), 0)
        self.build.purchased(4)
        self.assertIsNone(self.build.choose_card(["李素裳"], [4], [], 8, 5, fill=False))

    def test_explicit_target_takes_precedence_over_item_effect(self):
        for item, expected in (
            ("为后排棋子添加护盾", "back"),
            ("候补区棋子升阶", "bench"),
            ("全体前排棋子攻击力增加", "front"),
            ("提升生命值上限", "front"),
            ("增加攻击力和暴击率", "carry"),
            ("缩短技能冷却时间", "carry"),
            ("神来之笔 棋子施放技能时额外回复100%攻击力的生命值", "carry"),
            ("攻击敌方后排棋子时伤害提高", "carry"),
        ):
            with self.subTest(item=item):
                self.assertEqual(self.build.target_order(item), expected)
