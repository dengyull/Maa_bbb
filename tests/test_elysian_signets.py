"""回放多页购买和已获得刻印对下一扇门的影响。"""
import json
import tempfile
import unittest
from pathlib import Path
from agent.custom.utils.ElysianPolicy import RunState, gate_order
from agent.custom.utils.ElysianSignets import ShopInventory, load_families, log_candidates, rank_rows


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

    def test_missing_shop_item_is_bounded(self):
        inv = ShopInventory()
        for index in range(12):
            if not inv.scanned:
                inv.observe([{"title": f"测试刻印{index}", "text": "全伤害", "price": 150}])
        self.assertTrue(inv.scanned)
        target = next(iter(inv.goods.values()))
        self.assertIn((None, 0), [inv.locate(target, []) for _ in range(10)])
