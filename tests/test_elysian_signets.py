"""回放多页购买和已获得刻印对下一扇门的影响。"""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, call

import numpy as np

from agent.custom.action.ElysianRun import ElysianRun
from agent.custom.utils.ElysianPolicy import RunState, gate_order, shop_rows, signet_key
from agent.custom.utils.ElysianSignets import ShopInventory, load_families, log_candidates, rank_rows
from agent.custom.utils.ElysianVision import shop_row_selected


class SignetJournalTests(unittest.TestCase):
    def setUp(self):
        self.state = RunState(role="真我·人之律者", variant="elysian_cjcn", floor=9,
                              signet_priority=["初念", "初见", "商店", "旧梦如昨", "溪流的宣叙"])
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name)
        load_families(self.state, self.path / "families.json")

    def test_known_and_learned_families_cover_all_three_decisions(self):
        state = self.state
        state.signet_families.pop("旧梦如昨", None)
        self.assertEqual(gate_order(state)[:3], ["真我", "商店", "黄金"])
        state.record("初念")
        state.record("「初见」的祝福+")
        choices = [{"text": "玄衣不再+1", "detail": "提高元素伤害"},
                   {"text": "旧梦如昨+1", "detail": "每秒提高元素穿透"}]
        ranked = rank_rows(choices, state, "浮生")
        self.assertEqual(ranked[0]["text"], "旧梦如昨+1")
        log_candidates(self.path, state, "选卡", ranked, "浮生")
        saved = json.loads((self.path / "signets.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(len(saved["candidates"]), 2)
        self.assertEqual(gate_order(state)[:3], ["商店", "浮生", "黄金"])
        shop = [{"title": r["text"], "text": r["detail"], "price": 200} for r in choices]
        self.assertEqual(rank_rows(shop, state)[0]["family"], "浮生")
        state.record("旧梦如昨+3")
        self.assertEqual(gate_order(state)[:2], ["商店", "黄金"])

    def test_shop_same_title_with_variant_hui_is_one_product(self):
        inv = ShopInventory()
        a = {"title": "毀谤硫磺之「息」", "text": "提高伤害", "price": 229, "y": 251}
        b = dict(a, title="毁谤硫磺之「息」")
        for row in (a, b, a):
            inv.observe([row])
        self.assertEqual(len(inv.goods), 1)
        self.assertTrue(inv.scanned)
        target = next(iter(inv.goods.values()))
        self.assertEqual(inv.locate(target, [b]), (b, 0))
        self.assertIsNone(inv.locate(target, [dict(b, price=206)])[0])

    def test_shop_global_best_may_be_on_an_earlier_page(self):
        inv = ShopInventory()
        low = {"title": "普通刻印+1", "text": "提高全伤害", "price": 200, "y": 180}
        top = {"title": "旧梦如昨+1", "text": "元素穿透", "price": 280, "y": 180}
        last = {"title": "溪流的宣叙+1", "text": "元素伤害", "price": 180, "y": 180}
        for page in [[low], [top], [last], [last]]:
            inv.observe(page)
            self.assertFalse(inv.scanned)
        inv.observe([last])
        self.assertTrue(inv.scanned)
        best = rank_rows(inv.goods.values(), self.state)[0]
        self.assertEqual(best["title"], "旧梦如昨+1")
        self.assertEqual(inv.locate(best, [last]), (None, -1))
        live = dict(top, y=413)
        self.assertEqual(inv.locate(best, [live]), (live, 0))
        self.assertNotEqual(inv.locate(best, [dict(live, price=400)])[1], 0)

    def test_shop_floor16_reanchors_after_repeated_bottom_and_sales(self):
        def item(name, y):
            return dict(title=name, text=name, y=y, price=229)

        first = [item("不死者的烙印", 115), item("飞鸟的宣叙", 253),
                 item("唯神·唯我·唯一", 392), item("宿命之箴言+2", 534)]
        middle = [item("栖影的「C」", 206), item("与谁言说", 349), item("亵渎不归之「爪」", 490)]
        bottom = [item("毁谤硫磺之「息」", 251), item("红色的，热热的+2", 390), item("白色的，亮亮的+2", 531)]
        inv = ShopInventory()
        for page in (first, middle, bottom, bottom, bottom):
            inv.observe(page)

        def locate(target, visible):
            return inv.locate(inv.goods[signet_key(target["title"])], visible)

        # 第 16 层实录，触底后两次滑动没翻页。成交后可见行跨越最初扫描的两屏。
        self.assertEqual(locate(middle[0], bottom[::2]), (None, -1))
        mixed = [dict(first[3], y=111), dict(middle[0], y=248), dict(middle[1], y=390)]
        self.assertEqual(locate(middle[0], mixed), (mixed[1], 0))
        self.assertEqual(locate(first[0], [dict(first[3], y=113), dict(middle[1], y=420)]), (None, -1))
        self.assertEqual(locate(first[0], first), (first[0], 0))
        self.assertEqual(locate(first[3], first), (first[3], 0))

        # 00:33:13 起，首屏应向后找；底栏遮挡导致「爪」漏读或错价时也不能回首屏。
        claw = middle[2]
        self.assertEqual(locate(claw, first[:3]), (None, 1))
        self.assertEqual(locate(claw, [dict(middle[1], y=383)]), (None, 1))
        clipped = [dict(middle[1], y=377), dict(claw, y=520, price=220)]
        self.assertEqual(locate(claw, clipped), (None, 1))
        live = dict(claw, y=173)
        self.assertEqual(locate(claw, [live]), (live, 0))

    def test_discounted_first_item_stays_above_a_partial_first_page(self):
        # 第 9 层 01:02:33，回滑只露到首屏第二件，前两件标题都未被识别。
        inv = ShopInventory()
        first = [dict(title=name, text=name, price=206, y=y) for name, y in (
            ("施予者的金杯", 113), ("猎杀者的假面", 253), ("飞鸟的宣叙", 394), ("果林的宣叙", 534))]
        middle = [dict(title="狂信·狂人·狂言", text="狂信·狂人·狂言", price=206, y=194)]
        inv.observe(first)
        inv.observe(middle)
        target = inv.goods["施予者的金杯"]
        mixed = [dict(first[2], y=225), dict(first[3], y=366), dict(middle[0], y=505)]
        self.assertEqual(inv.locate(target, mixed), (None, -1))
        self.assertEqual(inv.page, 0)
        self.assertEqual(inv.locate(target, [dict(first[0], price=229), *mixed]), (None, -1))
        self.assertEqual(inv.locate(target, first), (first[0], 0))

    def test_missing_shop_item_is_bounded(self):
        inv = ShopInventory()
        for index in range(12):
            if not inv.scanned:
                inv.observe([{"title": f"测试刻印{index}", "text": "全伤害", "price": 150}])
        self.assertTrue(inv.scanned)
        target = next(iter(inv.goods.values()))
        self.assertIn((None, 0), [inv.locate(target, []) for _ in range(10)])


class ShopTopRowTests(unittest.TestCase):
    @staticmethod
    def selected_frame(bottom):
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        for x in (229, 1241):
            frame[80:bottom-10, x:x+2] = 255
        frame[bottom, 245:1227] = 255
        return frame

    def test_top_row_purchase_replays_first_click_without_reselecting(self):
        # 两次实录中首行已选中，上一版却又点了两次商品，始终没有按购买。
        for floor, title, coins, top, anchor, price_y, bottom in (
                (9, "漏尽之箴言+2", 476, 75, 82, 142, 192),
                (16, "第一幕「魔术」+1", 1238, 83, 88, 152, 200)):
            with self.subTest(floor=floor):
                r = ElysianRun(threading.Event(), Mock(), Mock(), ".")
                r.state.floor = floor
                r.state.signet_priority = [title]
                r.phase = Mock()
                r.click = Mock(return_value=True)
                r.frame = np.zeros((720, 1280, 3), dtype=np.uint8)
                rows = [("购买刻印", 57, 86), ("升级刻印", 57, 152), (str(coins), 1165, 19),
                        (title, 372, top), ("普通", 1190, anchor), ("229", 1180, price_y)]
                r.items = [{"text": t, "box": [x, y, 60, 25]} for t, x, y in rows]
                r.items.append({"text": "购买刻印", "box": [1098, 656, 104, 30]})
                r.text = "".join(i["text"] for i in r.items)
                for _ in range(3):
                    r.inventory.observe(shop_rows(r.items))
                r.read = Mock(side_effect=lambda: setattr(r, "frame", self.selected_frame(bottom)))
                r.shop()
                self.assertEqual(r.click.call_args_list, [
                    call(530, top+15, .65, hold=.14), call(1150, 671, .8, hold=.22)])
                self.assertEqual(r.shop_pending[:3], (title, coins, 229))
                self.assertFalse(r.state.acquired)  # 尚未核对扣款与售罄

    def test_clipped_row_requires_both_sides_and_its_own_bottom(self):
        for y in (100, 108):
            frame = self.selected_frame(y+92)
            self.assertTrue(shop_row_selected(frame, y))
            for x in (229, 1241):
                partial = frame.copy()
                partial[120:140, x:x+2] = 0
                self.assertFalse(shop_row_selected(partial, y))
            self.assertFalse(shop_row_selected(self.selected_frame(y+104), y))
            self.assertFalse(shop_row_selected(np.full_like(frame, 255), y))
            frame[:y+80] = 0
            self.assertFalse(shop_row_selected(frame, y))
        self.assertFalse(shop_row_selected(self.selected_frame(191), 99))


class ShopRetryTests(unittest.TestCase):
    title = "黑色的，暗暗的+2"

    def frame(self, r, coins=1207, price=229, selected=True, sold=False, button=True):
        r.frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        if selected:
            r.frame[185:187, 380:1130] = 255
        # 第 16 层 01:18:31，商品选中、银币未扣，仍有在售价格。
        rows = [("购买刻印", 57, 86), ("升级刻印", 57, 150), (str(coins), 1171, 21),
                (self.title, 372, 199), ("普通", 1188, 199)]
        rows.append(("已售罄", 377, 297) if sold else (str(price), 1177, 266))
        r.items = [{"text": t, "box": [x, y, 60, 25]} for t, x, y in rows]
        if button:
            r.items.append({"text": "购买刻印", "box": [1098, 656, 104, 30]})
        r.text = "".join(item["text"] for item in r.items)

    def ready(self):
        r = ElysianRun(threading.Event(), Mock(), Mock(), ".")
        r.phase = Mock()
        r.click = Mock(return_value=True)
        r.shop_pending = (self.title, 1207, 229, time.monotonic() - 5)
        for _ in range(2):
            self.frame(r)
            r.shop()
        r.click.assert_not_called()
        self.assertIn(signet_key(self.title), r.shop_retries)
        return r

    def test_retry_uses_another_point_inside_current_button_only_once(self):
        r = self.ready()
        self.frame(r)
        r.shop()
        r.click.assert_called_once_with(1124, 671, .8, hold=.32)
        self.assertEqual(r.shop_pending[:3], (self.title, 1207, 229))
        r.shop_pending = (*r.shop_pending[:3], time.monotonic() - 5)
        self.frame(r)
        r.shop()
        self.assertIsNone(r.shop_pending)
        self.assertIn(signet_key(self.title), r.shop_seen)
        self.assertFalse(r.state.acquired)
        self.assertEqual(r.click.call_count, 1)

    def test_late_debit_and_sale_confirm_original_order_without_clicking(self):
        r = self.ready()
        self.frame(r, coins=978, sold=True)
        r.shop()
        r.click.assert_not_called()
        self.assertEqual(r.state.acquired, [self.title])
        self.assertIsNone(r.shop_pending)

    def test_changed_or_unconfirmed_order_never_gets_another_click(self):
        for changes in (dict(coins=978), dict(coins=1206), dict(price=206), dict(selected=False),
                        dict(button=False), dict(sold=True)):
            with self.subTest(**changes):
                r = self.ready()
                self.frame(r, **changes)
                r.shop()
                r.click.assert_not_called()
                self.assertFalse(r.state.acquired)
                self.assertIn(signet_key(self.title), r.shop_seen)
