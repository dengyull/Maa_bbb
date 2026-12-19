"""舰桥轮播、活动列表及切换活动时的入口回放。"""
import unittest

from agent.custom.utils.AuctionEntry import route


MENU = ("主菜单", 249, 33)
TAB = ("槌定暴富！", 140, 128)
TITLE = ("一槌定暴富！", 450, 134)
GO = ("前往活动", 1142, 300)


class AuctionEntryTest(unittest.TestCase):
    def test_banner_does_not_replace_the_bridge_button(self):
        rows = [("活动", 156, 188), ("槌定暴富！", 881, 145), ("槌定暴富！", 1052, 185)]
        self.assertEqual(route(rows, True, False), ("打开活动", 96, 188))
        self.assertIsNone(route(rows, True, True))
        self.assertIsNone(route(rows, False, False))
        self.assertIsNone(route(rows[1:], True, False))

    def test_same_go_button_on_other_activity_selects_tab_first(self):
        rows = [MENU, TAB, ("特別演出", 371, 117), ("大作战", 393, 156), GO]
        self.assertEqual(route(rows, False, False), ("选择一槌定暴富", 140, 128))
        self.assertEqual(route(rows, False, True), ("返回舰桥", 249, 33))

    def test_only_the_main_entry_on_the_selected_auction(self):
        rows = [MENU, TAB, TITLE, ("领取", 1141, 420), ("前往", 1141, 564)]
        self.assertIsNone(route(rows, False, False))
        self.assertEqual(route(rows + [GO], False, False), ("进入一槌定暴富", 1142, 300))
        self.assertEqual(route([MENU, TAB, ("一锤定暴富!", 450, 134), GO], False, False),
                         ("进入一槌定暴富", 1142, 300))

    def test_incomplete_or_covered_hub_is_ignored(self):
        hub = [MENU, TAB, TITLE, GO]
        for rows in ([MENU, TITLE, GO], [TAB, TITLE, GO], hub + [("确认", 620, 510)],
                     hub + [("槌定暴富！", 143, 230)]):
            self.assertIsNone(route(rows, False, False))
            self.assertIsNone(route(rows, False, True))
        self.assertIsNone(route(hub + [("前往活动", 1140, 270)], False, False))
