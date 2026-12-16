"""回放 OCR 与检测结果，不需要加载 Maa 或连接游戏。"""
import unittest

import numpy as np

from agent.custom.utils.CharacterProfiles import CHARACTER_PROFILES
from agent.custom.utils.ElysianPolicy import (
    RunState, choice_rows, choose_gate, gate_order, read_floor, read_score, score_signet,
    read_shop_coins, shop_rows, sold_in_shop, signet_disabled, signet_detail_open,
    normalize_signet_priority, signet_family, signet_key, signet_reason,
)
from agent.custom.utils.ElysianVision import _components, dormant_anchors, red_portals


def ocr(text, y, x=580):
    return {"text": text, "box": [x, y, 100, 20]}


class SignetTests(unittest.TestCase):
    def test_bianli_signet_trigger_matches_keyboard_rotation(self):
        state = RunState(role="时序之律者", variant="elysian_bianli")
        effect = "释放必杀技后提高全伤害"
        self.assertLess(score_signet(effect, state), 0)
        state.keyboard_ultimate = True
        self.assertGreater(score_signet(effect, state), 0)

    def test_damage_numbers_and_battle_hud_never_close_as_signet_details(self):
        close = ocr("X", 40, 1200)
        body = ocr("伤害提升", 316, 269)
        self.assertTrue(signet_detail_open([close, body]))
        self.assertFalse(signet_detail_open([close, ocr("5846983", 316, 269)]))
        self.assertFalse(signet_detail_open([close, body, ocr("抵达层数-12/17", 10, 94)]))
        self.assertFalse(signet_detail_open([close, body, ocr("战况报告", 202, 6)]))

    def test_required_signet_wins_for_every_profile(self):
        self.assertTrue(CHARACTER_PROFILES)
        for role, data in CHARACTER_PROFILES.items():
            for variant, profile in data["variants"].items():
                with self.subTest(variant=variant):
                    state = RunState(role=role, variant=variant, exclusive_priority=["其他"])
                    name = profile["requires_signet"]
                    title = f"「{name}」的祝福+"
                    self.assertGreater(score_signet(title, state), score_signet("其他", state))
                    state.record(title, "真我")
                    self.assertLess(score_signet(title, state), 0)

    def test_score_effects_from_own_description_only(self):
        rows = choice_rows([
            ocr("请选择英桀的刻印", 115), ocr("LShift ＋1", 200),
            ocr("孤星＋1", 220), ocr("全伤害提高20%", 270),
            ocr("若已获得「华裳」的祝福，则追加火焰伤害", 340),
            ocr("浪潮+1", 380), ocr("回复10点能量", 428),
            ocr("凌空+1", 545), ocr("全伤害提高15%", 600),
        ])
        self.assertEqual([r["text"] for r in rows], ["孤星+1", "浪潮+1", "凌空+1"])
        self.assertNotIn("华裳", rows[1]["detail"])
        state = RunState(buff_priority=["回复能量", "全伤"])
        scores = [score_signet(r["text"], state, r["detail"]) for r in rows]
        self.assertGreater(scores[1], scores[2])
        self.assertGreater(scores[2], scores[0])
        self.assertGreater(score_signet("华裳", state), max(scores))

    def test_core_title_ignores_marker_next_to_type_label(self):
        markers = [ocr("米", 353, 1113), ocr("核心", 352, 1186)]
        rows = choice_rows([ocr("幕间剧「颠末的螺旋」", 350, 638), *markers])
        self.assertEqual([r["text"] for r in rows], ["幕间剧「颠末的螺旋」"])
        self.assertEqual(choice_rows(markers), [])

    def test_title_anchors_and_hints(self):
        rows = choice_rows([
            ocr("「初念」的祝福+", 626), ocr("专属", 630, 1180),
            ocr("LShift", 626, 520), ocr("+3", 626, 555),
            ocr("LShift +1", 190), ocr("核心", 192, 1180),
            ocr("黄金的咏叹", 202), ocr("触发后全伤害+20%", 256),
            ocr("普通", 380, 1180), ocr("攻击时额外回复能量", 435),
        ])
        self.assertEqual([(r["text"], r["point"]) for r in rows],
                         [("黄金的咏叹", (580, 212)), ("「初念」的祝福+", (580, 636))])

    def test_decorated_core_names_and_duplicates(self):
        state = RunState()
        core = "空梦·空集·空我·空欢"
        ocr_name = "空梦，空集 空我•空欢"
        self.assertEqual(score_signet(ocr_name, state), score_signet(core, state))
        state.record(ocr_name, "空梦")
        state.record(core, "空梦")
        self.assertEqual(state.families, {"空梦": 1})
        self.assertLess(score_signet(core, state), 0)
        self.assertGreaterEqual(gate_order(state).index("空梦"), 6)

    def test_dragon_ocr_signet_alias_matches_recommended_blessing(self):
        state = RunState(role="逆命魔龙·降临！", variant="elysian_coraliedragon")
        self.assertEqual(score_signet("「煥世」的祝福+", state), 1800)
        state.record("「煥世」的祝福+", "真我")
        self.assertTrue(state.has("焕世"))

    def test_elysia_ocr_signet_aliases(self):
        state = RunState(role="真我·人之律者", variant="elysian_cjcn")
        core = "鏖斗·鏖战·鏖杀·麋灭"
        self.assertEqual(score_signet(core, state), 1500)
        state.record(core, "鏖灭")
        self.assertTrue(state.has("鏖斗·鏖战·鏖杀·鏖灭"))
        self.assertGreaterEqual(gate_order(state).index("鏖灭"), 6)
        state.record("唯神·唯我·唯—＋1", "鏖灭")
        state.record("唯神·唯我·唯一+1", "鏖灭")
        self.assertEqual(state.families["鏖灭"], 2)
        self.assertFalse(state.has("唯神·唯我·唯一+2"))

    def test_disabled_overrides_custom_preference_and_shop(self):
        state = RunState(disabled_families=["鏖灭"], exclusive_priority=["剑锋"],
                         buff_priority=["全伤"])
        self.assertTrue(signet_disabled("任意名称", state, "鏖灭"))
        row, = shop_rows([ocr("普通", 164, 1150), ocr("剑锋，剑冢", 165),
                          ocr("全伤害提高20%", 200), ocr("250", 220, 1150)])
        self.assertLess(score_signet(row["title"], state, row["text"]), 0)
        self.assertLess(score_signet("未知+1", state, "触发燃血解放时全伤害提高"), 0)

    def test_role_actions_affect_scoring(self):
        rita = RunState()
        ely = RunState(role="真我·人之律者", variant="elysian_cjcn")
        teri = RunState(role="天命难逃", variant="elysian_zhouliu")
        for effect, state in (("冰冻伤害提高", ely), ("普攻全伤害提高", ely),
                              ("必杀技全伤害提高", teri)):
            with self.subTest(effect=effect):
                self.assertGreater(score_signet(effect, state), score_signet(effect, rita))
        self.assertGreater(score_signet("武器技伤害提高", rita), score_signet("武器技伤害提高", ely))
        self.assertLess(score_signet("物理穿透提高", ely), 0)
        self.assertGreater(score_signet("元素穿透提高", ely), 0)

    def test_damage_reduction_is_not_a_damage_bonus(self):
        state = RunState(role="真我·人之律者", variant="elysian_cjcn", buff_priority=["全伤"])
        title = "其二，不可欺瞒+1"
        detail = title + " 每秒增加规诫计数，角色获得一定比例的全伤害减免，创建召唤物时扣除规诫计数"
        self.assertEqual(score_signet(title, state, detail), 20)
        self.assertIn("降低自身", signet_reason(title, state, detail))
        self.assertEqual(score_signet("全伤害减免提高", RunState()), 20)
        self.assertNotIn("降低自身", signet_reason(title, state, "降低敌人的全伤害减免"))
        self.assertEqual(score_signet(title, state, "获得全伤害减免，造成的全伤害提高"), 1000)

    def test_unavailable_triggers_take_precedence_over_buff_keywords(self):
        state = RunState(role="真我·人之律者", variant="elysian_cjcn",
                         buff_priority=["全伤", "双伤", "易伤", "回复能量"])
        cases = [
            ("施予者的金杯+1", "施予者的金杯+1 开启必杀技后，全伤害提高", "必杀技"),
            ("求道者的法衣", "开启必杀技后，每秒回复能量", "必杀技"),
            ("黄色的，暖暖的", "黄色的，暖暖的+3 使用必杀技时，敌人受到的全伤害提高", "必杀技"),
            ("第三幕「矛盾」", "第三幕「矛盾」+2 使用武器技后，角色造成的全伤害提高", "武器技"),
            ("红色的，热热的+3", "红色的，热热的+3使用武器技时，受到的物理和元素伤害提高", "武器技"),
        ]
        for title, detail, skill in cases:
            with self.subTest(title=title):
                score = score_signet(title, state, detail)
                self.assertGreater(score, -1000)  # 三选一时仍可兜底
                self.assertLess(score, 0)
                self.assertIn("未使用" + skill, signet_reason(title, state, detail))

    def test_trigger_check_respects_alternatives_and_enabled_skills(self):
        state = RunState(role="真我·人之律者", variant="elysian_cjcn",
                         buff_priority=["全伤", "回复能量"])
        for effect in ("普攻或使用武器技后，全伤害提高", "使用武器技或普攻后，全伤害提高",
                       "必杀技全伤害提高", "人偶使用必杀技时，全伤害提高"):
            with self.subTest(effect=effect):
                self.assertEqual(score_signet("孤星", state, effect), 1000)
        self.assertEqual(score_signet("初绽", state, "释放蓄力攻击减少必杀技冷却时间且回复能量"), 980)
        rita = RunState(buff_priority=["全伤"])
        teri = RunState(role="天命难逃", variant="elysian_zhouliu", buff_priority=["全伤"])
        self.assertEqual(score_signet("孤星", rita, "使用武器技后，全伤害提高"), 1000)
        self.assertEqual(score_signet("孤星", teri, "开启必杀技后，全伤害提高"), 1000)

    def test_explicit_signet_or_family_still_beats_trigger_penalty(self):
        state = RunState(role="真我·人之律者", variant="elysian_cjcn",
                         signet_priority=["施予者的金杯", "螺旋"], buff_priority=["全伤"])
        named = score_signet("施予者的金杯+1", state, "开启必杀技后，全伤害提高")
        family = score_signet("第三幕「矛盾」+2", state, "使用武器技后，全伤害提高", "螺旋")
        self.assertGreater(named, family)
        self.assertGreater(family, score_signet("全伤害提高", state))


class SignetPriorityTests(unittest.TestCase):
    def test_normalization_removes_levels_decorations_and_repeated_names(self):
        names = [" 唯神·唯我·唯—＋1 ", "唯神，唯我，唯一+2", "「初见」的祝福+",
                 "初见", "空", "「空」+2", ".*", "+3", "  ", None, "浮生茫茫"]
        expected = ["唯神·唯我·唯—＋1", "「初见」的祝福+", "浮生茫茫"]
        self.assertEqual(normalize_signet_priority(names), expected)
        self.assertEqual(RunState(signet_priority=names).signet_priority, expected)
        self.assertEqual(signet_key("「初见」的祝福+专属"), "初见")
        self.assertEqual(signet_key("黃金的咏叹＋2核心"), "黄金的咏叹")
        self.assertFalse(normalize_signet_priority("孤星"))
        self.assertFalse(RunState().signet_priority)

    def test_mandatory_exclusive_and_disabled_rules_outrank_custom_names(self):
        state = RunState(signet_priority=["孤星", "剑锋·剑冢", "浪潮"],
                         exclusive_priority=["尽善"], disabled_families=["鏖灭"])
        self.assertGreater(score_signet("「华裳」的祝福+", state), score_signet("孤星+1", state))
        self.assertIn("必需专属", signet_reason("华裳", state))
        self.assertLess(score_signet("剑锋·剑冢+3", state), 0)
        self.assertIn("禁用", signet_reason("浪潮", state, "提升燃血解放时的伤害"))
        self.assertGreater(score_signet("浪潮+1", state), score_signet("尽善", state))
        state.record("孤星+1")
        self.assertLess(score_signet("孤星+2", state), 0)
        self.assertIn("已获得", signet_reason("孤星", state))

    def test_short_names_match_known_cores_only_not_body_or_ordinary_substrings(self):
        state = RunState(signet_priority=["空集·空我", "星", "浪潮"])
        core = "空梦，空集 空我，空欢"
        self.assertGreater(score_signet(core, state), score_signet("浪潮+1", state))
        self.assertIn("第 1 名", signet_reason(core, state))
        self.assertIn("第 2 名", signet_reason("浪潮+3", state))
        self.assertNotIn("自定义", signet_reason("孤星+1", state, "若已获得浪潮"))
        self.assertNotIn("自定义", signet_reason("浪潮来袭+1", state))
        state.record(core)
        self.assertLess(score_signet("空梦·空集·空我·空欢", state), 0)

    def test_same_order_for_shop_and_reward_independent_of_screen_order(self):
        shop = shop_rows([
            ocr("普通", 170, 1150), ocr("孤星", 169), ocr("全伤害提高", 212),
            ocr("250", 220, 1150), ocr("增幅", 300, 1150), ocr("浪潮", 299),
            ocr("回复生命", 342), ocr("300", 350, 1150),
        ])
        rewards = choice_rows([ocr("浪潮+2", 205), ocr("回复生命", 250),
                               ocr("孤星+1", 387), ocr("全伤害提高", 430)])
        for order in (["孤星", "浪潮"], ["浪潮", "孤星"]):
            state = RunState(signet_priority=order, buff_priority=["全伤"])
            best_offer = max(shop, key=lambda r: score_signet(r["title"], state, r["text"]))
            best_reward = max(rewards, key=lambda r: score_signet(r["text"], state, r["detail"]))
            self.assertEqual(best_offer["title"], order[0])
            self.assertEqual(signet_key(best_reward["text"]), order[0])

    def test_default_reason_explains_skill_adjustment(self):
        state = RunState()
        self.assertIn("穿透", signet_reason("孤星", state, "元素穿透提高"))
        self.assertIn("未使用", signet_reason("孤星", state, "必杀技伤害提高"))
        self.assertEqual(score_signet("孤星", state, "全伤害提高"), 300)

    def test_family_preference_works_in_shop_and_reward(self):
        state = RunState(signet_priority=["黄金", "浪潮", "浮生"],
                         signet_families={signet_key("孤星+1"): "黄金"})
        shop = score_signet("孤星+3", state)
        self.assertEqual(shop, score_signet("新刻印", state, family="黄金"))
        self.assertGreater(shop, score_signet("浪潮", state))
        self.assertGreater(score_signet("浪潮", state), score_signet("浮生茫茫，百态皆苦", state))
        self.assertIn("黄金", signet_reason("孤星", state))
        self.assertIn("浮生", signet_reason("孤星", state, family="浮生"))
        self.assertGreater(score_signet("华裳", state, family="真我"), shop)
        state.disabled_families = ["鏖灭"]
        self.assertLess(score_signet("孤星", state, family="鏖灭"), 0)
        state.signet_families["浪潮"] = "鏖灭"
        self.assertLess(score_signet("浪潮", state), 0)

    def test_gates_follow_unacquired_names_then_fall_back_to_gate_settings(self):
        state = RunState(role="真我·人之律者", variant="elysian_cjcn",
                         signet_priority=["孤星+2", "初见", "浮生茫茫，百态皆苦", "逆转的螺旋", "商店"],
                         signet_families={"孤星": "黄金"}, gate_priority=["救世"])
        self.assertEqual(gate_order(state)[:6], ["黄金", "真我", "浮生", "螺旋", "商店", "救世"])
        self.assertEqual(signet_family("「初见」的祝福+", state), "真我")
        self.assertEqual(signet_family("幕间剧「逆转的螺旋」", state), "螺旋")
        self.assertFalse(signet_family("不明的螺旋", state))
        state.acquired = ["孤星+1", "「初见」的祝福+", "浮生茫茫百态皆苦", "幕间剧逆转的螺旋"]
        self.assertEqual(gate_order(state)[:2], ["商店", "救世"])

    def test_explicit_family_stays_active_without_bypassing_disabled_or_boss(self):
        state = RunState(signet_priority=["鏖灭", "黄金", "商店"],
                         acquired=["黄金的咏叹"], disabled_families=["鏖灭"])
        self.assertNotIn("鏖灭", gate_order(state))
        self.assertEqual(gate_order(state)[:2], ["黄金", "商店"])
        gates = [{"cls_index": i, "score": .9} for i in (1, 10, 19, 23)]
        self.assertEqual(choose_gate(gates, state)["cls_index"], 19)
        state.floor = 16
        self.assertEqual(choose_gate(gates, state)["cls_index"], 23)


class ShopTests(unittest.TestCase):
    def test_four_line_shop_sale_matches_only_its_own_title(self):
        # 第 9 层实测，上一件也已售罄。「爪」购买后标价消失，第四行下方出现售罄。
        title = "亵渎不归之『爪』"
        items = [
            ocr("其六，不可沉沦+1", 113, 370), ocr("普通", 120, 1192), ocr("229", 182, 1173),
            ocr("第五幕「蛛丝」", 255, 373), ocr("普通", 260, 1192), ocr("已售罄", 354, 377),
            ocr("亵渎不归之「爪」", 423, 373), ocr("普通", 428, 1192),
            ocr("普通攻击，分支攻击，蓄力攻击命中敌人时", 460, 370),
            ocr("层撕裂状态对目标每秒造成25%攻击力自适应伤害", 487, 372),
            ocr("限为70层，具有1秒的触发间隔", 514, 373),
            ocr("的敌人造成的物理和元素伤害提高30%", 541, 372),
        ]
        price = ocr("229", 533, 1173)
        self.assertFalse(sold_in_shop(items + [price], title))
        sold = items + [ocr("已售罄", 574, 377)]
        self.assertTrue(sold_in_shop(sold[::-1], title))
        self.assertTrue(sold_in_shop(sold, "第五幕「蛛丝」"))
        self.assertFalse(sold_in_shop(sold, "其六，不可沉沦+1"))
        self.assertFalse(sold_in_shop(sold + [price], title))
        self.assertFalse(sold_in_shop(sold + [ocr(title, 100, 373)], title))

    def test_shop_sale_never_crosses_a_row_or_bridges_missing_lines(self):
        title = "孤星"
        row = [ocr(title, 150, 373), ocr("普通", 155, 1192)]
        lines = [ocr("说明", y, 372) for y in (190, 216, 242, 269)]
        mark = ocr("已售罄", 301, 377)
        self.assertFalse(sold_in_shop(row + lines + [ocr("增幅", 247, 1192), mark], title))
        self.assertFalse(sold_in_shop(row + [lines[0], ocr("浪潮", 245, 373), mark], title))
        self.assertFalse(sold_in_shop(row[:1] + lines + [mark], title))
        self.assertFalse(sold_in_shop(row + [ocr("核心", 218, 1192), ocr("已售罄", 265, 377)], title))

    def test_balance_uses_only_top_right_corner(self):
        other = [ocr("18000", 60, 15), ocr("300", 220, 1150), ocr("1/3", 10, 1120)]
        for text, expected in (("0", 0), ("1187", 1187), ("银币：1，187", 1187)):
            with self.subTest(text=text):
                self.assertEqual(read_shop_coins([*other, ocr(text, 50, 1175)]), expected)
        self.assertIsNone(read_shop_coins(other))
        self.assertIsNone(read_shop_coins([ocr("350", 40, 1100), ocr("50", 37, 1190)]))
        for text in ("100 星石", "25O", "20 00", "1,23", "+100", "200/300", "75%"):
            with self.subTest(text=text):
                self.assertIsNone(read_shop_coins([ocr(text, 25, 1175)]))

    def test_scrollbar_digit_is_never_a_price(self):
        items = [ocr("猎杀者的假面+1", 228, 369), ocr("普通", 234, 1189),
                 ocr("5", 332, 1229), ocr("普通", 375, 1190)]
        self.assertEqual(shop_rows(items), [])
        row, = shop_rows(items + [ocr("229", 296, 1153)])
        self.assertEqual(row["price"], 229)

    def test_scrolled_rows_keep_title_description_and_price_together(self):
        items = [
            ocr("1187", 50, 1175), ocr("购买刻印", 95, 50), ocr("升级刻印", 200, 50),
            ocr("普通", 165, 1150), ocr("LShift +1", 160, 445), ocr("黄金的咏叹", 164),
            ocr("全伤害提高20%", 205), ocr("250", 220, 1150),
            ocr("增幅", 301, 1150), ocr("银币：300", 361, 1140),
            ocr("元素穿透提高", 342), ocr("空梦之歌+1", 307),
            ocr("核心", 455, 1150), ocr("无限的「M」", 452), ocr("350", 502, 1150),
            ocr("购买刻印", 656, 1120),
        ]
        rows = shop_rows(list(reversed(items)))
        self.assertEqual([(r["title"], r["price"], r["y"]) for r in rows], [
            ("黄金的咏叹", 250, 189), ("空梦之歌+1", 300, 332), ("无限的「M」", 350, 477),
        ])
        self.assertEqual(rows[0]["text"], "黄金的咏叹全伤害提高20%")
        self.assertEqual(rows[1]["text"], "空梦之歌+1元素穿透提高")

    def test_unavailable_item_does_not_hide_next_row(self):
        for state in ("已售罄", "已售空", "售完", "已购买", "不可购买", "银币不足", "Sold Out"):
            with self.subTest(state=state):
                rows = shop_rows([
                    ocr("普通", 160, 1150), ocr("孤星+1", 165),
                    ocr("250", 220, 1150), ocr(state, 220, 890),
                    ocr("增幅", 290, 1150), ocr("浪潮+1", 292), ocr("300", 342, 1150),
                ])
                self.assertEqual([r["title"] for r in rows], ["浪潮+1"])

    def test_unconfirmed_rows_are_not_purchasable(self):
        label = ocr("普通", 160, 1150)
        title = ocr("孤星+1", 165)
        price = ocr("250", 225, 1150)
        for items in (
            [title, price], [label, price, ocr("伤害提高", 205)],
            [label, title, ocr("0", 226, 1150)],
            [label, title, ocr("120 300", 226, 1150)],
            [label, title, price, ocr("200", 250, 1150)],
            [label, title, ocr("浪潮+1", 161, 790), price],
            [label, title, ocr("第二件商品", 320), ocr("250", 365, 1150)],
            [ocr("核心", 606, 1150), ocr("黄金的咏叹", 605), ocr("250", 656, 1150)],
        ):
            with self.subTest(items=items):
                self.assertEqual(shop_rows(items), [])


class NavigationTests(unittest.TestCase):
    def test_floor_ocr(self):
        self.assertEqual(read_floor([ocr("17", 21, 150), ocr("／", 20, 120),
                                     ocr("3", 22, 95)]), (3, 17))
        self.assertEqual(read_floor([ocr("第12层", 24, 100)]), (12, 17))
        self.assertEqual(read_floor([ocr("7/17", 25, 124), ocr("1", 23, 100)]), (17, 17))
        self.assertEqual(read_floor([ocr("10/90", 20, 5), ocr("11/17", 21, 130)]), (11, 17))
        self.assertIsNone(read_floor([ocr("101/170", 30, 85), ocr("2/17", 30, 650)]))

    def test_extra_room_is_the_only_overflow(self):
        self.assertEqual(read_floor([ocr("抵达层数18／17", 20, 40)]), (18, 17))
        self.assertEqual(read_floor([ocr("8/17", 20, 100), ocr("1", 21, 80)]), (18, 17))
        for bad in ("19/17", "17/16", "18/16", "118/17", "18/170"):
            with self.subTest(bad=bad):
                self.assertIsNone(read_floor([ocr(bad, 20, 50)]))

    def test_score_reads_only_labelled_number_in_hud(self):
        self.assertEqual(read_score([ocr("得分：18000", 87, 33)]), 18000)
        self.assertEqual(read_score([ocr("得 分 : 0", 87, 33)]), 0)
        self.assertEqual(read_score([ocr("18000", 84, 110), ocr("：", 88, 80),
                                     ocr("得分", 86, 32), ocr("17/17", 20, 10)]), 18000)
        self.assertEqual(read_score([ocr("得分1800", 86, 32), ocr("0", 86, 145)]), 1800)
        self.assertEqual(read_score([ocr("得分", 86, 32), ocr("17000", 88, 115),
                                     ocr("18000", 125, 115)]), 17000)

    def test_score_rejects_ambiguous_or_unrelated_digits(self):
        for items in (
            [ocr("18000", 88, 65)], [ocr("得分18000", 88)], [ocr("得分18000", 250, 33)],
            [ocr("得分", 86, 32), ocr("18000", 110, 115)],
            [ocr("得分", 86, 12), ocr("18000", 85, 190)],
            [ocr("得分：1800 0", 86, 32)], [ocr("得分：18/17", 86, 32)],
            [ocr("得分18000", 88, 33), ocr("得分16000", 118, 33)],
        ):
            with self.subTest(items=items):
                self.assertIsNone(read_score(items))

    def test_gate_filter_and_order(self):
        state = RunState(gate_priority=["鏖灭", "黄金"], disabled_families=["鏖灭"])
        gates = [{"cls_index": 1, "score": .98}, {"cls_index": 19, "score": .54}]
        self.assertIsNone(choose_gate(gates, state))
        gates.extend([{"cls_index": 2, "score": .98}, {"cls_index": 19, "score": .73}])
        self.assertIs(choose_gate(gates, state), gates[-1])

    def test_completed_gates_fall_behind_unfinished(self):
        state = RunState(acquired=["尽善", "华裳", "黄金的咏叹", "空梦空集空我空欢"])
        order = gate_order(state)
        self.assertLess(order.index("鏖灭"), order.index("黄金"))
        self.assertLess(order.index("黄金"), order.index("空梦"))
        self.assertLess(order.index("空梦"), order.index("真我"))


class VisionTests(unittest.TestCase):
    def test_components_join_across_rows_but_not_corner(self):
        mask = np.zeros((9, 13), dtype=bool)
        mask[1, [1, 6]] = True
        mask[4, 3:5] = True
        mask[4, 9] = True
        self.assertEqual(list(_components(mask, 1)), [(0, 0, 8, 6, 30), (8, 3, 3, 3, 9)])

    def test_portal_needs_white_glyph_and_handles_short_frame(self):
        frame = np.zeros((290, 490, 3), dtype=np.uint8)
        frame[180:290, 460:490] = (160, 10, 190)
        self.assertFalse(red_portals(frame))
        frame[220:240, 470:480] = 255
        portal, = red_portals(frame)
        self.assertEqual(portal["box"], [457, 177, 33, 113])

    def test_three_anchors_in_order(self):
        frame = np.zeros((250, 500, 3), dtype=np.uint8)
        for left in (100, 260, 450):
            frame[240:, left:left+50] = (210, 145, 55)
        self.assertEqual([i["box"][0] for i in dormant_anchors(frame)], [98, 258, 448])


if __name__ == "__main__":
    unittest.main()
