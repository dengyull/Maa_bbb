"""只喂 OCR 和模拟时钟，检查同一层内的恢复、前进和重试上限。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from agent.custom.action.ElysianIntegration import ElysianStage
from agent.custom.action.ElysianRun import RunHalt, normalize_stage_text


def row(text, x, y):
    return {"text": text, "box": [x, y, 100, 20]}


HUD = [row("抵达层数-12/17", 65, 18), row("得分6300", 60, 90), row("7654/8010", 325, 636)]
NEXT = [row("抵达层数-13/17", 65, 18)] + HUD[1:]
SHOP = [row("返回", 40, 22), row("购买刻印", 45, 108), row("升级刻印", 45, 200)]
PANEL = [row("请选择下一层传送锚点", 520, 70), row("黄金", 295, 200),
         row("真我", 585, 200), row("空梦", 885, 200)]
DEFEAT = [row("挑战得分", 786, 363), row("重新挑战本层", 790, 647), row("直接结算", 1068, 645)]
PROGRESS = [row("当前挑战进度", 705, 163), row("直接结算", 283, 521), row("继续挑战", 795, 521)]


class NavigationLimits(unittest.TestCase):
    def setUp(self):
        self.clock = self.enterContext(patch("time.monotonic", return_value=1000))
        r = self.runner = ElysianStage()
        r.output = Path(self.enterContext(TemporaryDirectory()))
        r.context = SimpleNamespace(tasker=SimpleNamespace(stopping=False, controller=Mock()),
                                    get_node_data=lambda _: None)
        r.read = r.save = r.report = r.stop_event.wait = Mock()
        r.hit = r.keyboard_layout = r.arena = Mock(return_value=False)
        r.motion.walk, r.swipe, r.navigate_after_battle = Mock(), Mock(), Mock()
        r.combat.run = Mock(return_value=True)
        r.combat_args = SimpleNamespace(custom_action_param={})
        r.click = Mock(return_value=True)
        r.detect_gates = Mock(return_value=[])
        r.state.floor, r.state.total = 12, 17
        r.state.shop_enabled = False
        r.state.role_verified = r.state.build_verified = True
        r.state.record(r.required_signet())
        r.reduced_hud = r.fresh_run = False
        r.detail_attempts = 0
        r.enter_pending = r.pending_signet = r.floor_candidate = None
        self.frame(HUD)
        r.reset_attempt()

    def frame(self, rows):
        r = self.runner
        r.items = list(rows)
        r.text = normalize_stage_text("".join(item["text"] for item in rows))

    def step(self, rows, seconds):
        self.clock.return_value = 1000 + seconds
        self.frame(rows)
        self.runner.step()

    def test_retry_reenters_through_progress_once_then_checks_original_floor(self):
        r = self.runner
        before = r.combat
        self.step(DEFEAT, 0)
        self.step(PROGRESS, 1)
        self.step(PROGRESS, 2)
        self.assertEqual(r.click.call_args_list, [call(840, 657, 1.5, hold=.14), call(845, 531, 1.5, hold=.14)])
        self.assertEqual(r.retry.started, 1000)
        r.arena = Mock(return_value=True)
        self.step(HUD, 3)
        self.step(NEXT, 4)
        self.step(HUD, 5)
        self.assertTrue(r.retry.requested)
        self.step(HUD, 6)
        self.assertFalse(r.retry.requested)
        self.assertEqual((r.state.floor, r.retry.defeats, r.floor_since), (12, 1, 1006))
        self.assertTrue(r.state.has(r.required_signet()))
        before.run.assert_not_called()
        self.assertIsNot(r.combat, before)

    def test_retry_rejects_ambiguous_progress_and_keeps_deadline(self):
        r = self.runner
        self.step(DEFEAT, 0)
        self.step(PROGRESS[:1] + PROGRESS[2:], 1)
        self.step(PROGRESS[:1] + [row("直接结算", 750, 521)] + PROGRESS[2:], 2)
        self.step(PROGRESS + DEFEAT, 3)
        self.assertEqual(r.click.call_count, 1)
        self.step(PROGRESS, 58)
        with self.assertRaisesRegex(RunHalt, "未确认原层"):
            self.step(PROGRESS, 61)
        self.assertEqual(r.click.call_count, 2)
        self.assertFalse(r.settlement_requested)

    def test_failed_entry_forgets_old_prompt_and_gate_but_preserves_limits(self):
        r = self.runner
        for age in (6, 31):
            with self.subTest(age=age):
                self.frame(HUD)
                r.nav_started, r.nav_steps, r.turns = 821, 6, 3
                r.enter_pending, r.enter_at, r.enter_attempts = 12, 1000 - age, 2
                r.enter_recovery = 0 if age == 6 else 20
                r.state.target = r.last_prompt_name = "商店"
                r.target = r.frame_target = r.last_gate = {"box": [512, 311, 83, 121]}
                r.unnamed_prompt_frame = [row("前往", 790, 281)]
                self.assertTrue(r.wait_gate_entry())
                self.assertIsNone(r.enter_pending)
                self.assertFalse(r.target or r.frame_target or r.last_gate or r.state.target)
                self.assertEqual((r.nav_started, r.nav_steps, r.turns, r.enter_attempts), (821, 6, 3, 2))
                self.frame(HUD + [row("前往", 790, 281)])
                r.navigate()
                self.assertEqual(r.state.phase, "复核前往提示")
                r.click.assert_not_called()
        self.clock.return_value += 2
        with self.assertRaisesRegex(RunHalt, "找门超过 180 秒"):
            r.navigate()

    def test_panel_flickering_hud_is_not_a_floor_change(self):
        r = self.runner
        for i in range(5):
            self.step(PANEL, 2*i)
            self.step(HUD, 2*i+1)
        with self.assertRaisesRegex(RunHalt, "锚点连续 5 次"):
            self.step(PANEL, 10)
        self.assertEqual(r.click.call_count, 5)
        self.step(NEXT, 11)
        self.step(NEXT, 12)
        self.assertEqual(r.panel_attempts, 0)
        self.step(PANEL, 13)
        self.assertEqual(r.click.call_count, 6)

    def test_gate_load_deadline_waits_for_next_floor_confirmation(self):
        r = self.runner
        r.enter_pending, r.enter_at = 12, 1000
        self.step(NEXT, 30)
        self.assertEqual(r.enter_pending, 12)
        r.navigate_after_battle.assert_not_called()
        self.step(NEXT, 31)
        self.assertIsNone(r.enter_pending)
        self.assertEqual(r.state.floor, 13)
        r.click.assert_not_called()
        r.motion.walk.assert_not_called()

    def test_unverified_pause_is_bounded_even_if_combat_buttons_flicker(self):
        r = self.runner
        r.state.role_verified = False
        r.arena = Mock()
        for t in range(30):
            r.arena.return_value = bool(t % 2)
            self.step(HUD, t)
        with self.assertRaisesRegex(RunHalt, "未打开暂停"):
            self.step(HUD, 30)
        self.assertEqual(r.click.call_args_list, [call(43, 36)] * 4)
        r.navigate_after_battle.assert_not_called()
        r.combat.run.assert_not_called()

    def test_stall_loading_stops_navigation_without_blocking_shop(self):
        r = self.runner
        r.state.shop_enabled = True
        self.frame(HUD + [row("菲莉丝商店", 745, 333)])
        self.assertTrue(r.approach_merchant([{"cls_index": 13, "score": .96}]))
        self.step(HUD + [row("前往", 790, 281)], 2)
        self.assertEqual(r.state.phase, "等待商店页面")
        r.navigate_after_battle.assert_not_called()
        r.motion.walk.assert_not_called()
        r.shop = Mock()
        self.step(SHOP, 3)
        r.shop.assert_called_once()
        self.step(HUD, 6)
        r.navigate_after_battle.assert_called_once()

    def test_shop_flicker_never_refreshes_exit_or_gate_budget(self):
        r = self.runner
        self.step(SHOP, 0)
        r.shop_exit_steps, r.nav_started, r.nav_steps = 0, 1001, 9
        for i in range(1, 4):
            self.step(HUD, 2*i-1)
            self.step(SHOP, 2*i)
        self.assertEqual((r.shop_exit_steps, r.nav_started, r.nav_steps), (0, 1001, 9))
        self.assertEqual(r.state.shop_visits, [12])
        self.assertEqual(r.click.call_args.kwargs.get("hold"), .22)
        self.step(HUD, 7)
        with self.assertRaisesRegex(RunHalt, "商店返回"):
            self.step(SHOP, 8)
        self.assertEqual(r.click.call_count, 4)
        self.step(NEXT, 9)
        self.step(NEXT, 10)
        self.assertEqual(r.shop_returns, 0)

    def test_alternating_screens_cannot_clear_attempt_deadline(self):
        r = self.runner
        for i in range(0, 600, 20):
            self.step(PROGRESS, i)
            self.step(HUD, i+10)
        clicks = r.click.call_count
        with self.assertRaisesRegex(RunHalt, "10 分钟"):
            self.step(PROGRESS, 600)
        self.assertEqual(r.click.call_count, clicks)
        self.assertNotEqual(r.state.result, "通关")

    def test_floor_and_retry_confirmation_can_cross_deadline(self):
        r = self.runner
        self.step(NEXT, 599)
        self.step(NEXT, 600)
        self.assertEqual((r.state.floor, r.floor_since), (13, 1600))
        self.step(DEFEAT, 1198)
        r.arena = Mock(return_value=True)
        self.step(NEXT, 1199)
        self.step(NEXT, 1200)
        self.assertEqual((r.retry.defeats, r.floor_since), (1, 2200))
