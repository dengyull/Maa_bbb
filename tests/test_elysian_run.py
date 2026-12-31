"""回放乐土画面切换，并用真实 Maa 资源检查桌面端任务覆盖。不连接控制器。"""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import jsonc
import numpy as np
from maa.resource import Resource
from maa.tasker import LoggingLevelEnum, Tasker

from agent.custom.action.ElysianIntegration import ElysianConfigure, ElysianInStage, handover_patch
from agent.custom.action.ElysianRun import ElysianRun, RunHalt, read_keyboard_energy, read_keyboard_sp
from agent.custom.utils.ElysianVision import shop_row_selected


def line(text, x, y):
    return {"text": text, "box": [x, y, 110, 20]}


def gate(label, cx=640, width=80):
    return {"cls_index": label, "score": .9, "box": [cx - width // 2, 185, width, 170]}


class RunTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        r = self.runner = ElysianRun(threading.Event(), Mock(), Mock(), folder.name)
        r.output = Path(folder.name)
        r.context = SimpleNamespace(tasker=SimpleNamespace(stopping=False))
        r.read = Mock()
        r.click = Mock(return_value=True)
        r.arena = Mock(return_value=False)
        r.choice_signature = ""
        r.exclusive_refresh = 0
        r.pending_signet = None
        r.state.floor = 1
        r.shop_seen = set()
        r.shop_pending = None

    def frame(self, *lines):
        self.runner.items = lines
        self.runner.text = "".join(row["text"] for row in lines)

    def navigation(self):
        """通过真实的连续两帧换层逻辑初始化寻路，仅替换识别、等待和输入。"""
        r = self.runner
        r.context.tasker.controller = Mock()
        r.context.tasker.controller.post_click_key.return_value.wait.return_value.succeeded = True
        r.context.get_node_data = lambda name: {"action": "KeyDown"} if "Alt" in name else None
        r.stop_event.wait = Mock()
        r.motion.walk = Mock()
        r.swipe = Mock()
        r.hit = Mock(return_value=None)
        r.detect_gates = Mock(return_value=[])
        r.state.floor = 0
        r.enter_pending = None
        r.final_clear = r.settlement_requested = False
        self.frame(line("1/17", 50, 20))
        r.update_floor()
        r.update_floor()
        return r

    def test_dragon_does_not_look_for_gates_during_dark_ultimate_animation(self):
        r = self.navigation()
        r.state.role, r.state.variant = "逆命魔龙·降临！", "elysian_coraliedragon"
        r.state.floor = 12
        r.state.role_verified = r.state.build_verified = True
        r.final_exit = r.fresh_run = False
        r.arena = Mock(side_effect=[True, False])
        r.combat_args = SimpleNamespace(custom_action_param={})
        r.navigate = Mock()
        self.frame(line("抵达层数-12/17", 97, 13), line("得分6300", 42, 92),
                   line("MHT-3B天堂使者", 365, 10), line("x9", 855, 23))
        with patch("agent.custom.action.ElysianRun.time.monotonic", return_value=100) as clock:
            r.combat.run = Mock(side_effect=lambda *_: setattr(clock, "return_value", 106) or True)
            r.step()
            clock.return_value = 111
            r.step()
            r.navigate.assert_not_called()
            self.assertEqual(r.state.phase, "等待领奖")
            clock.return_value = 115
            r.navigate_after_battle()
            r.navigate.assert_called_once()

    def test_peregrine_requires_consistent_energy_capacity(self):
        cap = line("84/168", 786, 689)
        self.assertEqual(read_keyboard_energy([cap, line("360/600", 1000, 485)]), (84, 168))
        self.assertEqual(read_keyboard_energy([cap, line("84/237", 780, 690)]), (None, None))

    def test_huashang_sp_reads_only_complete_and_unambiguous_keyboard_hud(self):
        sp = line("115/265", 755, 691)
        self.assertEqual(read_keyboard_sp([sp, line("600/600", 1000, 485)]), 115)
        self.assertEqual(read_keyboard_sp([line("99／187", 755, 691)]), 99)
        self.assertIsNone(read_keyboard_sp([sp, line("75/265", 755, 691)]))
        for text in ("115265", "214/180", "188/20", "1/3"):
            self.assertIsNone(read_keyboard_sp([line(text, 755, 691)]))

    def test_huashang_stops_on_score_or_save_even_without_starting_score(self):
        r = self.navigation()
        r.state.role, r.state.variant = "窈窕谍影", "elysian_huashang"
        r.state.floor = 8
        r.combat_score = 3500
        self.frame(line("得分4900", 33, 87))
        self.assertTrue(r.score_reward_pending((8, 17)))
        r.combat_score, r.score_wait_until = None, 0
        self.frame(line("当前层数已保存", 540, 183))
        self.assertTrue(r.score_reward_pending(None))
        self.frame(line("抵达层数-8/17", 55, 20))
        self.assertTrue(r.score_reward_pending((8, 17)))
        self.assertFalse(r.final_clear)

    def test_bianli_stops_input_when_kill_score_precedes_disabled_buttons(self):
        r = self.navigation()
        r.state.role, r.state.variant = "时序之律者", "elysian_bianli"
        r.state.floor = 8
        r.combat_score = 3500
        self.frame(line("抵达层数-8/17", 55, 20), line("得分4900", 33, 87))
        self.assertTrue(r.score_reward_pending((8, 17)))
        self.assertFalse(r.final_clear)

    def test_dragon_waits_for_results_after_score_rises_with_active_skills(self):
        r = self.navigation()
        r.state.role = "逆命魔龙·降临！"
        r.state.variant = "elysian_coraliedragon"
        r.state.floor = 8
        r.state.role_verified = r.state.build_verified = True
        r.final_exit = r.fresh_run = False
        r.arena = Mock(return_value=True)
        r.combat.run = Mock()
        self.frame(line("抵达层数-8/17", 55, 20), line("得分3500", 33, 87))
        self.assertFalse(r.score_reward_pending((8, 17)))
        self.frame(line("抵达层数-8/17", 55, 20), line("得分4900", 33, 87))
        r.step()
        r.combat.run.assert_not_called()
        self.assertEqual(r.state.phase, "等待领奖")
        self.assertFalse(r.final_clear)
        r.score_wait_until = time.monotonic() - 1
        self.assertFalse(r.score_reward_pending((8, 17)))
        self.frame(line("抵达层数-9/17", 55, 20), line("得分5250", 33, 87))
        r.update_floor()
        r.update_floor()
        self.assertFalse(r.score_reward_pending((9, 17)))

    def test_panel_merges_partial_titles_and_ignores_body_and_disabled_gate(self):
        r = self.navigation()
        r.state.gate_priority = ["鏖灭", "真我", "黄金", "空梦"]
        r.state.disabled_families = ["鏖灭"]
        r.enter_pending = 1
        r.enter_at = time.monotonic()
        header = line("请选择下一层传送锚点", 520, 70)
        # 实际标题中心约为 (350,210)、(640,210)、(940,210)。忽略角色名和卡片正文。
        self.frame(header, line("「黄金」", 295, 200), line("真我·人之律者", 585, 200),
                   line("真我", 885, 410))
        r.step()
        self.assertIsNone(r.enter_pending)
        self.assertEqual(r.panel_cards, {0: "黄金"})
        r.click.assert_not_called()
        self.frame(header, line("空梦", 585, 200), line("鏖灭", 885, 200))
        r.step()
        r.click.assert_called_once_with(352, 350, .8)
        self.assertFalse(r.panel_cards)

    def test_panel_bounds_unreadable_titles_and_failed_clicks(self):
        r = self.navigation()
        r.state.disabled_families = ["鏖灭"]
        self.frame(line("鏖灭", 295, 200))
        r.panel_since = time.monotonic() - 8
        with self.assertRaisesRegex(RunHalt, "可用的传送锚点"):
            r.gate_panel()
        r.click.assert_not_called()
        r.reset_panel()
        self.frame(line("黄金", 295, 200), line("真我", 585, 200), line("空梦", 885, 200))
        with self.assertRaisesRegex(RunHalt, "未切换"):
            for _ in range(6):
                r.gate_panel()
        self.assertEqual(r.click.call_count, 5)
        r.click.assert_called_with(647, 350, .8)

    def test_near_gate_loss_steps_back_then_retargets(self):
        r = self.navigation()
        r.detect_gates.return_value = [gate(19, width=120)]
        r.navigate()
        self.assertEqual(r.state.target, "黄金")
        r.detect_gates.return_value = [gate(3)]
        r.navigate()
        r.motion.walk.assert_called_with(r.context, 0, .25, dy=76)
        r.navigate()
        self.assertEqual(r.state.target, "空梦")
        self.assertEqual(r.lost_frames, 0)
        r.swipe.assert_not_called()

    def test_occlusion_after_a_turn_does_not_reverse_the_approach(self):
        r = self.navigation()
        r.detect_gates.return_value = [gate(15, cx=749, width=114)]
        r.navigate()
        r.swipe.assert_called_once()
        r.detect_gates.return_value = [gate(14, cx=345)]
        r.navigate()
        r.motion.walk.assert_called_once_with(r.context, 0, .25)
        self.assertEqual(r.state.target, "繁星")

    def test_keyboard_signet_uses_only_a_visible_matching_hint(self):
        r = self.navigation()
        r.context.get_node_data = lambda name: {"action": {"param": {
            "key": [73 if name.endswith("ultimate") else 70]}}}
        ctrl = r.context.tasker.controller
        r.stop_event.wait.return_value = False
        self.frame(line("LShift + 1", 540, 178), line("LShift + 2", 540, 330),
                   line("「华裳」的祝福+", 637, 349), line("选择刻印", 1097, 656))
        self.assertFalse(r.select_with_hint(525))
        r.select_signet()
        ctrl.post_key_down.assert_called_once_with(160)
        ctrl.post_key_up.assert_called_once_with(160)
        self.assertEqual(ctrl.post_click_key.call_args_list, [call(50), call(73)])
        r.click.assert_not_called()
        ctrl.post_click_key.side_effect = RuntimeError("lost")
        with self.assertRaises(RuntimeError):
            r.select_with_hint(364)
        self.assertEqual(ctrl.post_key_up.call_count, 2)

    def test_settlement_cache_cannot_exit_another_run(self):
        r = self.navigation()
        r.final_exit = False
        old = dict(state=dict(r.state.to_dict(), floor=18), result_seen=True)
        self.frame(line("抵达层数-1/17", 60, 20))
        r.pending_settlement = old
        r.resume_settlement()
        self.assertFalse(r.final_exit or r.final_clear or r.settlement_requested)
        self.frame(line("命定的歧路", 1080, 180), line("深层序列", 1020, 100))
        r.pending_settlement = old
        r.resume_settlement()
        self.assertTrue(r.settlement_requested and r.settlement_result_seen)
        self.assertFalse(r.final_exit)
        r.click.assert_not_called()

    def test_does_not_forfeit_progress_on_partial_ocr(self):
        r = self.navigation()
        self.frame(line("当前挑战进度", 770, 150), line("直接结算", 1020, 590))
        with self.assertRaisesRegex(RunHalt, "保留本局"):
            r.frontend()
        r.click.assert_not_called()

    def test_stuck_turns_switch_to_pure_strafe_and_release_target(self):
        r = self.navigation()
        r.detect_gates.return_value = [gate(19, cx=980)]
        for _ in range(4):
            r.navigate()
        self.assertEqual(r.swipe.call_count, 3)
        r.motion.walk.assert_called_once_with(r.context, 76, .55, dy=0)
        self.assertIsNone(r.target)
        self.assertEqual(r.state.target, "")
        self.assertEqual(r.nav_recoveries, 1)
        r.nav_recoveries = 4
        with self.assertRaisesRegex(RunHalt, "连续无变化"):
            for _ in range(4):
                r.navigate()

    def test_distant_frames_and_overshoot_use_smaller_turns(self):
        r = self.navigation()
        # 实机战后，未展开的门被角色遮挡，偏差会从 -248 跳到 +122。
        for error in (-248, 122):
            r.approach("待展开", 640 + error, 39, False)
        r.swipe.assert_called_once()
        r.motion.walk.assert_called_once()
        r.approach("鏖灭", 640 - 240, 65, True)
        r.approach("鏖灭", 640 + 240, 65, True)
        before, after = [abs(c.args[2]-c.args[0]) for c in r.swipe.call_args_list[-2:]]
        self.assertLess(after, before)

    def test_waits_for_opening_then_aims_at_frame_not_gap(self):
        r = self.navigation()
        r.shop_passing = True
        r.detect_gates.return_value = [gate(9, cx=320), gate(9, cx=920)]
        r.navigate()
        self.assertFalse(r.shop_passing)
        r.navigate()
        r.motion.walk.assert_not_called()
        r.swipe.assert_not_called()
        r.navigate()
        r.swipe.assert_called_once()
        x1, _, x2, *_ = r.swipe.call_args.args
        self.assertGreater(x2, x1)
        r.motion.walk.assert_not_called()
        r.detect_gates.return_value = [gate(19)]
        r.navigate()
        self.assertEqual(r.opening_reads, 0)

    def test_bypass_merchant_but_keep_shop_entry_and_prefer_boss(self):
        r = self.navigation()
        r.state.shop_enabled = False
        self.frame(line("商店", 730, 285))
        r.detect_gates.return_value = [gate(13)]
        r.navigate()
        r.click.assert_not_called()
        self.assertTrue(r.shop_passing)
        self.assertEqual(r.shop_steps, 1)
        r.detect_gates.return_value = [gate(13), gate(8, cx=950)]
        r.navigate()
        self.assertFalse(r.shop_passing)
        self.assertEqual(r.shop_steps, 1)
        r.detect_gates.return_value = [gate(13), gate(10)]
        r.navigate()
        self.assertEqual(r.target["cls_index"], 10)
        r.state.floor = 16
        r.detect_gates.return_value = [gate(10), gate(13), gate(23)]
        r.navigate()
        r.navigate()
        self.assertEqual(r.state.target, "首领")

    def test_occluded_frame_keeps_heading_before_resuming_search(self):
        r = self.navigation()
        # 第 15 层门框从右侧转向中央后，人物连续四帧挡住门。
        r.state.floor = 15
        r.turns = 8
        r.frame = None
        r.save = Mock()
        r.detect_gates.side_effect = [
            [gate(8, 1033, 47)], [gate(8, 870, 45)],
            [gate(0, 638, 466)], [gate(0, 679, 338)],
            [gate(0, 631, 391)], [gate(0, 641, 318)],
            [gate(10, 560, 70)],
        ]
        with unittest.mock.patch("agent.custom.action.ElysianRun.red_portals", return_value=[]), \
                unittest.mock.patch("agent.custom.action.ElysianRun.dormant_anchors", return_value=[]):
            for _ in range(6):
                r.navigate()
            r.motion.walk.assert_called_with(r.context, -76, .45, dy=0)
            self.assertEqual((r.turns, r.peek_steps, r.nav_steps), (8, 1, 4))
            self.assertIsNone(r.frame_target)
            r.navigate()
        self.assertEqual(r.state.target, "商店")
        self.assertEqual(r.swipe.call_count, 2)

    def test_peek_needs_model_frame_and_occlusion_and_is_bounded(self):
        r = self.navigation()
        r.last_gate = ("待展开", -90, 42)
        r.frame_target = [{"box": [529, 260, 42, 80]}]
        self.assertFalse(r.peek_past_character([gate(0, 580, 320)]))
        r.frame_target = [gate(8, 550, 42)]
        self.assertFalse(r.peek_past_character([gate(0, 770, 120)]))
        r.peek_steps = 2
        self.assertFalse(r.peek_past_character([gate(0, 580, 320)]))
        r.motion.walk.assert_not_called()
        r.reset_steering()
        self.assertEqual(r.peek_steps, 0)

    def test_disabled_door_refuses_even_visible_prompt(self):
        r = self.navigation()
        r.state.disabled_families = ["鏖灭"]
        r.state.target = "黄金"
        r.target = gate(19)
        self.frame(line("麈灭的刻印", 100, 280), line("前往", 1100, 425))
        r.navigate()
        r.motion.walk.assert_called_once_with(r.context, 0, .45, dy=76)
        self.assertIsNone(r.target)
        self.assertIsNone(r.enter_pending)
        r.click.assert_not_called()
        r.context.tasker.controller.post_click_key.assert_not_called()

    def test_floor_twelve_fading_prompts_do_not_spend_gate_attempts(self):
        r = self.navigation()
        r.state.floor = 12
        r.keyboard_layout = Mock(return_value=True)
        r.detect_gates.return_value = [gate(9)]
        floor = line("抵达层数-12/17", 98, 14)
        # 20261216-002022，00:25:18、31 两个残影均在下一次观察时消失。
        for box in ([740, 295, 24, 10], [738, 292, 28, 15]):
            self.frame(floor, {"text": "前往", "box": box})
            r.navigate()
            self.assertEqual(r.state.phase, "复核前往提示")
            self.frame(floor)
            r.navigate()
            self.assertEqual(r.enter_attempts, 0)
            self.assertIsNone(r.enter_pending)
            r.click.assert_not_called()
            r.context.tasker.controller.post_click_key.assert_not_called()
        # 00:25:41 出现锚点说明和完整提示，应立即交互。
        self.frame(floor, line("启动传送锚点", 28, 283), line("下一层战斗结束后获得「鏖灭」的刻", 40, 315),
                   {"text": "前往", "box": [720, 291, 48, 18]})
        r.navigate()
        self.assertEqual((r.state.target, r.enter_attempts, r.enter_pending), ("鏖灭", 1, 12))
        r.context.tasker.controller.post_click_key.assert_called_once_with(82)
        self.assertNotIn("首领", (r.output / "events.log").read_text(encoding="utf-8"))

    def test_unnamed_prompt_needs_two_independent_frames_and_stays_unnamed(self):
        r = self.navigation()
        self.frame(line("前往", 1100, 425))
        r.navigate()
        r.navigate()  # 同一帧重读不能作为第二次确认。
        r.click.assert_not_called()
        self.frame(line("前往", 1100, 425))
        r.navigate()
        r.click.assert_called_once_with(1195, 435, 1.2)
        self.assertEqual(r.enter_pending, 1)
        self.assertEqual(r.state.target, "")
        self.assertIn("门名未确认", r.last_message)

    def test_desktop_retries_with_r_only_after_same_floor_confirmed(self):
        r = self.navigation()
        # 恰好最后一步到门前时，必须还能交互。
        r.nav_steps = 40
        self.frame(line("黄金", 120, 280), line("前往", 1100, 425))
        r.navigate()
        r.click.assert_called_once_with(1195, 435, 1.2)
        self.assertEqual(r.enter_pending, 1)
        r.enter_at = time.monotonic() - 4
        self.frame(line("1/17", 50, 20), line("前往", 1100, 425))
        self.assertTrue(r.wait_gate_entry())
        self.assertEqual(r.enter_pending, 1)
        self.assertTrue(r.wait_gate_entry())
        self.assertIsNone(r.enter_pending)
        r.context.tasker.controller.post_click_key.assert_not_called()
        r.navigate()
        r.context.tasker.controller.post_click_key.assert_called_once_with(82)
        self.assertEqual(r.click.call_count, 1)
        self.assertEqual(r.enter_pending, 1)

    def test_keyboard_mode_prefers_r_and_retries_by_mouse(self):
        r = self.navigation()
        r.keyboard_layout = Mock(return_value=True)
        self.frame(line("刹那", 120, 280), line("前往", 745, 290))
        r.navigate()
        r.context.tasker.controller.post_click_key.assert_called_once_with(82)
        r.click.assert_not_called()
        r.enter_pending = None
        r.navigate()
        r.click.assert_called_once()

    def test_reduced_hud_retries_only_on_expected_floor(self):
        r = self.navigation()
        self.frame(line("抵达层数-减负层", 45, 30), line("前往", 1100, 425))
        r.enter_pending = r.state.floor = 6
        r.enter_at = time.monotonic() - 4
        r.enter_attempts = 1
        r.wait_gate_entry()
        r.wait_gate_entry()
        self.assertEqual(r.enter_pending, 6)
        for floor in (7, 8):
            r.enter_pending = r.state.floor = floor
            r.wait_gate_entry()
            self.assertEqual(r.enter_pending, floor)
            r.wait_gate_entry()
            self.assertIsNone(r.enter_pending)
        r.motion.walk.assert_not_called()

    def test_blind_interaction_requires_three_matching_names(self):
        r = self.navigation()
        r.detect_gates.return_value = [gate(19)]
        for name in ("空梦", "黄金", "黄金"):
            self.frame(line(name, 120, 280))
            r.navigate()
        r.context.tasker.controller.post_click_key.assert_not_called()
        r.navigate()  # 同一帧不重复累计。
        r.context.tasker.controller.post_click_key.assert_not_called()
        self.frame(line("黄金", 120, 280))
        r.navigate()
        r.context.tasker.controller.post_click_key.assert_called_once_with(82)
        self.assertEqual(r.state.target, "黄金")
        r.click.assert_not_called()

    def test_confirmed_floor_resets_navigation_and_pending_interaction(self):
        r = self.navigation()
        r.detect_gates.return_value = [gate(19, cx=940)]
        r.navigate()
        r.navigate()
        r.enter_pending = 1
        r.prompt_missing = r.shop_steps = r.opening_reads = 2
        r.shop_passing = True
        r.panel_cards = {1: "黄金"}
        r.panel_attempts = 3
        self.frame(line("2/17", 50, 20))
        r.update_floor()
        self.assertEqual(r.state.floor, 1)
        self.assertEqual(r.state.target, "黄金")
        r.update_floor()
        self.assertEqual(r.state.floor, 2)
        self.assertIsNone(r.enter_pending)
        self.assertIsNone(r.target)
        self.assertIsNone(r.last_gate)
        self.assertFalse(r.shop_passing)
        self.assertFalse(r.panel_cards)
        self.assertEqual((r.stalled, r.opening_reads, r.prompt_missing,
                          r.shop_steps, r.panel_attempts), (0, 0, 0, 0, 0))

    def test_missing_button_uses_header_then_verifies_reward(self):
        r = self.runner
        self.frame(line("请选择英桀的刻印", 500, 110), line("「华裳」的祝福+", 590, 200))
        self.assertTrue(r.signet_page())
        r.select_signet()
        self.assertTrue(r.commit_signet())
        self.frame()
        r.commit_signet()
        self.assertFalse(r.state.build_verified)
        self.frame(line("抵达层数1/17", 30, 25))
        r.commit_signet()
        r.commit_signet()
        self.assertTrue(r.state.build_verified)
        self.assertEqual(r.state.acquired, ["「华裳」的祝福+"])

    def test_switching_away_before_confirmation_cancels_second_click(self):
        r = self.runner
        self.frame(line("选择刻印", 1110, 650), line("「华裳」的祝福+", 590, 200))
        r.read.side_effect = lambda: self.frame(line("战况报告", 50, 220))
        r.select_signet()
        r.click.assert_called_once_with(580, 210, delay=.3)
        self.assertIsNone(r.pending_signet)

    def test_change_in_one_card_does_not_prove_success(self):
        r = self.runner
        r.pending_signet = ("华裳的祝福", "真我", "华裳的祝福|尽善的祝福")
        r.choice_at = time.monotonic()
        self.frame(line("选择刻印", 1110, 650), line("尽善的祝福", 600, 355))
        self.assertTrue(r.commit_signet())
        self.assertEqual(r.state.acquired, [])

    def test_double_reward_can_keep_the_other_card(self):
        r = self.runner
        r.pending_signet = ("怎堪梦醒，难觅归途", "浮生", "怎堪梦醒，难觅归途|日月蹉跎+1")
        r.choice_at = time.monotonic()
        self.frame(line("选择刻印", 1110, 650), line("如羽随风，似浪逐流", 637, 201),
                   line("增幅", 1180, 201), line("日月蹉跎+1", 637, 355))
        r.commit_signet()
        self.assertEqual(r.state.acquired, ["怎堪梦醒，难觅归途"])
        self.assertIsNone(r.pending_signet)

    def test_rank_effect_from_description_and_ignore_blocked_effect(self):
        r = self.runner
        r.state.disabled_families = ["鏖灭"]
        r.state.buff_priority = ["全伤"]
        self.frame(line("选择刻印", 1110, 650),
                   line("第一项+1", 570, 210), line("燃血解放 全伤害提高", 570, 245),
                   line("第二项+1", 570, 360), line("回复能量", 570, 390),
                   line("第三项+1", 570, 510), line("全伤害提高", 570, 551))
        r.select_signet()
        self.assertEqual(r.pending_signet[0], "第三项+1")

    def test_resume_second_blessing_reads_owned_before_reroll(self):
        r = self.navigation()
        r.state.role = "真我·人之律者"
        r.state.variant = "elysian_cjcn"
        r.state.signet_priority = ["初念", "初见", "商店"]
        cards = [line("「真我」的刻印", 520, 95), line("选择刻印", 1097, 656),
                 line("当前刻印", 600, 650), line("重置刻印", 830, 650),
                 line("「初绽」的祝福+", 645, 197), line("「初醒」的祝福+", 645, 430)]
        self.frame(*cards)
        r.select_signet()
        r.click.assert_called_once_with(655, 660, .8)
        self.assertEqual(r.exclusive_refresh, 0)
        self.frame(line("刻印列表", 570, 20), line("「真我」的刻印", 50, 90),
                   line("「初念」的祝福+", 205, 138), line("返回", 52, 18))
        r.step()
        self.assertTrue(r.state.build_verified)
        self.frame(*cards)
        r.select_signet()
        self.assertEqual(r.exclusive_refresh, 1)
        self.frame(*cards[:-1], line("「初见」的祝福+", 645, 430))
        r.select_signet()
        self.assertEqual(r.pending_signet[0], "「初见」的祝福+")

    def test_already_selected_gold_frame_only_confirms(self):
        import numpy as np
        r = self.navigation()
        r.keyboard_layout = Mock(return_value=True)
        r.frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        r.frame[655:685, 1022:1048] = (136, 206, 251)
        r.frame[185, 630:1120] = (136, 206, 251)
        self.frame(line("选择刻印", 1090, 652), line("黄色的，暖暖的+3", 637, 201),
                   line("全伤害提高", 637, 240), line("白色的，亮亮的+3", 637, 349))
        r.select_signet()
        r.click.assert_not_called()
        r.context.tasker.controller.post_key_down.assert_called_once_with(73)
        r.context.tasker.controller.post_key_up.assert_called_once_with(73)

    def test_retry_only_if_same_goods_are_still_for_sale_twice(self):
        r = self.navigation()
        r.shop_pending = ("美酒的宣叙+1", 1460, 229, time.monotonic()-5)
        self.frame(line("购买刻印", 50, 88), line("升级刻印", 55, 170),
                   line("1460", 1168, 21), line("普通", 1190, 375),
                   line("美酒的宣叙+1", 372, 369), line("229", 1181, 438))
        r.shop()
        self.assertTrue(r.shop_pending)
        r.shop()
        self.assertIsNone(r.shop_pending)
        self.assertIn("美酒的宣叙", r.shop_retries)
        self.assertFalse(r.shop_seen)
        r.shop_pending = ("美酒的宣叙+1", 1460, 229, time.monotonic()-5)
        r.shop()
        self.assertIn("美酒的宣叙", r.shop_seen)
        self.assertFalse(r.state.acquired)
        r.click.assert_not_called()

    def test_shop_overrides_boss_until_purchase_then_exits(self):
        r = self.navigation()
        r.state.floor = 16
        r.keyboard_layout = Mock(return_value=True)
        r.detect_gates.return_value = [gate(13, cx=425, width=255), gate(23)]
        r.navigate()
        self.assertEqual(r.merchant_steps, 1)
        self.assertIsNone(r.target)
        r.swipe.assert_called_once()
        self.frame(line("商店", 745, 282))
        r.navigate()
        r.context.tasker.controller.post_click_key.assert_called_once_with(82)
        self.assertIsNone(r.enter_pending)
        r.shop_done = True
        r.navigate()
        self.assertEqual(r.state.target, "首领")

    def test_shop_keeps_priority_over_other_named_doors(self):
        r = self.navigation()
        r.state.floor = 15
        r.detect_gates.return_value = [gate(19)]
        r.navigate()
        r.detect_gates.return_value = [gate(19), gate(10)]
        r.navigate()
        self.assertEqual(r.target["cls_index"], 10)
        self.frame(line("菲莉丝的商店", 103, 272), line("前往", 750, 290))
        r.navigate()
        self.assertEqual(r.enter_pending, 15)

    def test_only_purchase_a_stable_affordable_item_once(self):
        r = self.navigation()
        def inventory(price, balance):
            r.frame = np.zeros((720, 1280, 3), dtype=np.uint8)
            self.frame(line("购买刻印", 40, 105), line("升级刻印", 40, 200),
                       line(str(balance), 1140, 25), line("普通", 1150, 165),
                       line("黄金的咏叹", 520, 165), line("全伤害提高20%", 510, 205),
                       line(str(price), 1150, 219), line("购买刻印", 1100, 650))
        inventory(200, 310)
        def after_click():
            inventory(250, 310)
            r.frame[151:153, 380:1130] = 255
        r.read.side_effect = after_click
        r.shop()
        r.shop()
        r.click.assert_not_called()
        r.shop()
        self.assertIsNone(r.shop_pending)
        self.assertEqual(r.click.call_count, 1)
        # 恢复后新一轮扫描采用新的标价。
        r.inventory.goods.clear()
        r.frame[:] = 0
        r.inventory.scanned = False
        r.shop()
        r.shop()
        r.shop()
        self.assertEqual(r.shop_pending[:3], ("黄金的咏叹", 310, 250))
        self.assertEqual(r.click.call_count, 3)
        inventory(250, 60)
        self.frame(*r.items, line("已售罄", 377, 235))
        r.shop()
        self.assertTrue(r.state.has("黄金的咏叹"))
        r.shop()
        self.assertTrue(r.shop_done)
        self.assertEqual(r.click.call_count, 3)

    def test_missing_currency_and_unchanged_balance_never_count_as_purchase(self):
        r = self.runner
        r.shop_pending = ("黄金的咏叹", 500, 200, time.monotonic())
        self.frame()
        r.shop()
        self.frame(line("500", 1130, 25))
        r.shop()
        self.assertFalse(r.state.acquired)
        r.click.assert_not_called()
        self.frame(line("300", 1130, 25), line("黄金的咏叹", 372, 165), line("已售罄", 377, 235))
        r.shop()
        self.assertEqual(r.state.acquired, ["黄金的咏叹"])

    def test_shop_neighbor_border_and_equal_price_sale_do_not_confirm_target(self):
        r = self.navigation()
        r.frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        r.frame[176:178, 380:1130] = 255
        r.frame[304:306, 380:1130] = 255
        self.assertTrue(shop_row_selected(r.frame, 215))
        self.assertFalse(shop_row_selected(r.frame, 355))
        self.frame(line("购买刻印", 40, 105), line("升级刻印", 40, 200),
                   line("1322", 1140, 25), line("普通", 1150, 330),
                   line("其六，不可沉沦+1", 370, 330), line("全伤害提高45%", 370, 371),
                   line("229", 1178, 391), line("购买刻印", 1100, 650))
        r.state.signet_priority = ["其六，不可沉沦"]
        for _ in range(5):
            r.shop()
        self.assertIsNone(r.shop_pending)
        self.assertEqual(r.click.call_count, 3)
        self.assertTrue(all(c.args[0] < 900 for c in r.click.call_args_list))
        r.shop_pending = ("其六，不可沉沦+1", 1322, 229, time.monotonic() - 4)
        self.frame(line("1093", 1166, 21), line("其五，不可伪言+1", 372, 190),
                   line("已售罄", 377, 288), line("其六，不可沉沦+1", 370, 356))
        r.shop()
        self.assertFalse(r.state.acquired)
        self.assertIsNone(r.shop_pending)

    def test_desktop_shop_click_releases_even_if_wait_is_interrupted(self):
        r = self.navigation()
        controller = r.context.tasker.controller
        r.stop_event.wait.side_effect = RuntimeError("interrupted")
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            ElysianRun.click(r, 568, 346, hold=.14)
        controller.post_touch_down.assert_called_once_with(568, 346)
        r.stop_event.wait.assert_called_once_with(.14)
        controller.post_touch_up.assert_called_once_with()
        controller.post_click.assert_not_called()

    def test_bottom_sale_scrolls_once_to_verify_without_repurchase(self):
        r = self.navigation()
        title = "栖影的「C」+1"
        r.shop_pending = (title, 635, 229, time.monotonic() - 5)
        tabs = (line("购买刻印", 58, 90), line("升级刻印", 60, 150), line("406", 1180, 21))
        self.frame(*tabs, line(title, 369, 509), line("已售罄", 376, 304))
        r.shop()
        self.assertFalse(r.state.acquired)
        r.swipe.assert_called_once()
        self.frame(*tabs, line(title, 369, 350), line("已售罄", 376, 449))
        r.shop()
        self.assertTrue(r.state.has(title))
        self.assertIsNone(r.shop_pending)
        r.click.assert_not_called()

    def test_bottom_four_line_sale_requires_three_matching_glyphs_and_exact_debit(self):
        r = self.navigation()
        tabs = (line("购买刻印", 58, 90), line("升级刻印", 60, 150))
        title = "撕裂暗空之「角」"
        # 第 16 层末件，固定底栏只露出红字顶部。用不同笔画模拟同店的三个字。
        row = (line(title, 370, 460), line("普通", 1189, 464),
               line("使用必杀技时", 369, 498), line("秒造成25%攻击力", 372, 528),
               line("触发间隔", 373, 554), line("害提高20%", 372, 579))
        glyphs = np.zeros((7, 66, 3), dtype=np.uint8)
        glyphs[:2, :19] = glyphs[:, 16:19] = (116, 138, 255)
        glyphs[1::2, 24:42] = glyphs[:, 27:30] = (116, 138, 255)
        glyphs[2:5, 45:65] = glyphs[:, 45:65:5] = (116, 138, 255)
        r.frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        r.frame[615:622, 380:446] = glyphs
        self.frame(*tabs, line("508", 1177, 21), *row)
        self.assertFalse(r.confirmed_shop_sale(title))  # 还没有完整样本
        r.frame[497:504, 380:446] = glyphs
        self.frame(*tabs, line("737", 1177, 21), line("栖影的「C」", 372, 393),
                   line("已售罄", 377, 493))
        r.shop_pending = ("栖影的「C」", 966, 229, time.monotonic())
        r.shop()
        self.assertTrue(r.state.has("栖影的「C」"))
        self.frame(*tabs, line("508", 1177, 21), *row)
        for index in range(3):
            r.frame[615:622, 380:446] = glyphs
            r.frame[615:622, 380+22*index:402+22*index] = 0
            self.assertFalse(r.confirmed_shop_sale(title))
        r.frame[615:622, 380:446] = (116, 138, 255)
        self.assertFalse(r.confirmed_shop_sale(title))
        r.frame[615:622, 380:446] = glyphs
        for items in (row[:-1], row + (line("229", 1153, 571),),
                      row + (line("普通", 1190, 573),), row + (line(title, 373, 160),)):
            self.frame(*tabs, line("508", 1177, 21), *items)
            self.assertFalse(r.confirmed_shop_sale(title))
        self.frame(*tabs, line("508", 1177, 21), *row)
        r.shop_pending = (title, 737, 228, time.monotonic())
        r.shop()
        self.assertFalse(r.state.has(title))
        r.shop_pending = (title, 737, 229, time.monotonic())
        r.shop()
        self.assertTrue(r.state.has(title))
        self.assertIsNone(r.shop_pending)
        r.click.assert_not_called()
        r.swipe.assert_not_called()
        self.frame(line("2/17", 50, 20))
        r.update_floor()
        r.update_floor()
        self.assertIsNone(r.inventory.sale_glyphs)

    def test_bad_currency_read_is_bounded(self):
        r = self.runner
        self.frame()
        with self.assertRaisesRegex(RunHalt, "银币"):
            for _ in range(5):
                r.shop()
        r.click.assert_not_called()

    def test_no_movement_during_loading_or_unconfirmed_floor(self):
        r = self.runner
        r.enter_pending = 1
        r.enter_at = time.monotonic() - 8
        r.motion.walk = Mock()
        r.swipe = Mock()
        for rows in [[], [line("2/17", 60, 15)]]:
            self.frame(*rows)
            self.assertTrue(r.wait_gate_entry())
            self.assertEqual(r.enter_pending, 1)
        r.motion.walk.assert_not_called()
        r.swipe.assert_not_called()
        self.frame(line("1/17", 60, 15))
        self.assertTrue(r.wait_gate_entry())
        r.motion.walk.assert_called_once()
        self.assertIsNone(r.enter_pending)

    def test_transition_releases_attack_before_navigation(self):
        r = self.runner
        r.combat.release = Mock(return_value=True)
        r.phase("战斗")
        r.combat.release.assert_not_called()
        r.phase("选择刻印")
        r.combat.release.assert_called_once_with(r.context)
        r.combat.release.return_value = False
        with self.assertRaises(RunHalt):
            r.phase("靠近传送门")

    def test_disabled_hud_still_checks_boss_score_and_shop_exit(self):
        r = self.runner
        r.final_clear = False
        r.shop_exit_steps = 1
        r.motion.walk = Mock()
        r.navigate = Mock()
        self.frame(line("得分：18000", 33, 87))
        r.navigate_after_battle()
        self.assertFalse(r.final_clear)
        r.motion.walk.assert_called_once_with(r.context, 0, .25, dy=76)
        r.navigate.assert_not_called()
        r.state.floor = 17
        r.navigate_after_battle()
        self.assertTrue(r.final_clear)
        r.navigate.assert_called_once()

    def failed_boss(self, floor=12):
        r = self.navigation()
        r.state.floor = floor
        r.state.role_verified = r.state.build_verified = bool(floor)
        r.fresh_run = r.final_exit = r.final_gate_clicked = False
        r.combat_args = SimpleNamespace(custom_action_param={})
        r.frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        self.retry_button = line("重新挑战本层", 790, 647)
        self.retry_button["box"][2:] = [187, 37]
        self.direct = line("直接结算", 1068, 645)
        self.score = line("挑战得分", 786, 363)
        self.frame(self.score, self.retry_button, self.direct)
        return r

    def return_to_boss(self, floor=12):
        r = self.runner
        self.frame(line(f"抵达层数-{floor}/17", 50, 20), line("得分9900", 35, 86))
        r.arena.return_value = True
        r.step()
        self.assertTrue(r.retry.requested)
        r.step()
        self.assertIsNone(r.retry.started)
        r.arena.return_value = False

    def test_full_run_retries_twice_and_records_each_loss_once(self):
        r = self.failed_boss()
        r.reduced_run = True
        r.state.acquired = ["逸兴"]
        r.state.shop_visits = [9]
        r.floor_since = time.monotonic() - 370
        r.combat.entry_progress[12] = 3
        r.combat.recent_actions.extend(["weapon", "branch"])
        r.retry.last_status.update(hp=.15, sp=.98, sword_stacks=4)
        r.battle_finished = True
        r.score_wait_until = r.await_reward_until = time.monotonic() + 7
        for attempt in (1, 2):
            old = r.combat
            self.frame(line("战斗失败", 321, 154))
            r.step()
            r.step()
            self.assertEqual(r.retry.defeats, attempt)
            r.click.assert_called_once_with(640, 650, 1)
            r.click.reset_mock()
            # Tower 第 12 层的初帧，得分标题稍后才出现。
            self.frame(self.retry_button, line("晦暗无光之地IV", 820, 295), self.direct)
            r.step()
            r.click.assert_not_called()
            self.frame(self.score, self.retry_button, self.direct)
            r.step()
            r.step()
            self.frame()
            r.step()
            r.click.assert_called_once_with(883.5, 665.5, 1.5, hold=.14)
            r.click.reset_mock()
            self.return_to_boss()
            self.assertIsNot(r.combat, old)
            self.assertEqual(r.combat.entry_progress, {})
            self.assertFalse(r.battle_finished or r.await_reward_until or r.score_wait_until)
            self.assertLess(time.monotonic() - r.floor_since, 5)
            self.assertTrue(r.state.build_verified and r.state.role_verified and r.reduced_run)
            self.assertEqual(r.state.acquired, ["逸兴"])
            self.assertEqual(r.state.shop_visits, [9])
            self.assertEqual(r.retry.defeats, attempt)
        self.frame(self.score, self.retry_button, self.direct)
        with self.assertRaisesRegex(RunHalt, "同层连续战败 3 次"):
            r.step()
        self.assertFalse(r.settlement_requested)
        r.click.assert_not_called()
        rows = [json.loads(s) for s in (r.output/"defeats.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([row["attempt"] for row in rows], [1, 2, 3])
        self.assertEqual(rows[0]["last_status"], dict(hp=.15, sp=.98, sword_stacks=4))
        self.assertEqual(rows[0]["recent_actions"], ["weapon", "branch"])
        self.assertEqual(rows[1]["recent_actions"], [])
        self.assertEqual(rows[1]["last_status"], {})
        self.assertTrue(all((r.output / row["frame"]).exists() for row in rows))

    def test_retry_from_score_page_preserves_budget_until_real_floor_change(self):
        r = self.failed_boss(0)
        r.step()
        self.return_to_boss(10)
        self.assertEqual((r.state.floor, r.retry.defeats), (10, 1))
        self.assertFalse(r.state.role_verified or r.state.build_verified)
        self.frame(line("11/17", 50, 20))
        r.update_floor()
        self.assertEqual(r.retry.defeats, 1)
        r.update_floor()
        self.assertEqual((r.state.floor, r.retry.defeats), (11, 0))

    def test_same_floor_requires_consecutive_hud_after_retry_and_restarts_combat(self):
        r = self.failed_boss()
        r.step()
        r.click.reset_mock()
        r.arena.return_value = True
        old = r.combat
        old.run = Mock()
        for count in (12, 13, 13, 12):
            self.frame(line(f"{count}/17", 50, 20))
            r.step()
        self.assertTrue(r.retry.requested)
        old.run.assert_not_called()
        self.assertEqual(r.state.floor, 12)
        r.step()
        r.combat.run = Mock(return_value=True)
        self.frame(line("12/17", 50, 20), line("300/1200", 340, 629), line("84/168", 760, 686))
        r.step()
        r.combat.run.assert_called_once()
        self.assertEqual(r.retry.last_status["hp"], .25)
        self.assertEqual(r.retry.last_status["sp"], .5)
        r.click.assert_not_called()

    def test_retry_does_not_guess_at_buttons_on_timeout(self):
        r = self.failed_boss()
        self.frame(self.retry_button, self.direct)
        r.step()
        r.retry.started -= 16
        with self.assertRaisesRegex(RunHalt, "安全的重试入口"):
            r.step()
        r.click.assert_not_called()

    def test_retry_click_remains_single_even_when_loading_times_out(self):
        r = self.failed_boss()
        r.step()
        r.retry.started -= 61
        with self.assertRaisesRegex(RunHalt, "原层战斗画面"):
            r.step()
        r.click.assert_called_once()
        self.assertFalse(r.settlement_requested)

    def test_retry_never_clicks_settlement_or_starts_a_fresh_run(self):
        r = self.failed_boss()
        self.frame(self.direct)
        with self.assertRaisesRegex(RunHalt, "保留本局"):
            r.step()
        self.frame(self.score, line("重新挑战本层", 1068, 645), line("直接结算", 790, 647))
        r.step()
        self.frame(line("出战位", 10, 25), line("支援位", 112, 30), line("开始战斗", 1050, 632))
        r.step()
        r.click.assert_not_called()
        self.assertFalse(r.settlement_requested)

    def test_retry_requires_release_and_respects_stop(self):
        r = self.failed_boss()
        r.stop_event.set()
        r.step()
        self.assertEqual(r.retry.defeats, 0)
        r.stop_event.clear()
        r.combat.release = Mock(return_value=False)
        with self.assertRaisesRegex(RunHalt, "松开普攻"):
            r.step()
        r.click.assert_not_called()

    def test_failure_template_alone_cannot_click_or_issue_battle_inputs(self):
        r = self.failed_boss()
        r.hit = Mock(side_effect=lambda name: name == "往世乐土-战斗-战斗失败")
        self.frame()
        r.step()
        r.step()
        self.frame(self.retry_button)
        r.step()
        r.click.assert_not_called()
        self.frame(self.score, self.retry_button, self.direct)
        r.step()
        self.assertEqual(r.retry.defeats, 1)
        r.click.assert_called_once_with(883.5, 665.5, 1.5, hold=.14)

    def test_timeout_warning_split_across_lines_is_not_a_loss(self):
        r = self.failed_boss()
        r.arena.return_value = True
        r.combat.run = Mock(return_value=True)
        self.frame(line("12/17", 50, 20), line("超时会导致", 317, 170), line("战斗失败", 321, 195))
        r.step()
        self.assertEqual(r.retry.defeats, 0)
        r.combat.run.assert_called_once()
        r.click.assert_not_called()

    def test_failure_prompt_can_resume_existing_progress_only_once(self):
        r = self.failed_boss()
        self.frame(line("战斗失败", 321, 154))
        r.step()
        r.click.reset_mock()
        self.frame(line("当前挑战进度", 770, 150), line("直接结算", 639, 515), line("继续挑战", 933, 515))
        r.step()
        r.step()
        r.click.assert_called_once_with(988, 525, 1.5, hold=.14)
        self.return_to_boss()
        self.assertEqual(r.retry.defeats, 1)

    def test_trial_and_extra_floor_never_retry_or_settle_a_loss(self):
        for trial, floor in ((True, 6), (False, 18)):
            with self.subTest(trial=trial):
                r = self.failed_boss(floor)
                r.state.trial = trial
                with self.assertRaises(RunHalt):
                    r.step()
                r.click.assert_not_called()
                self.assertEqual(r.retry.defeats, 0)
                self.assertFalse(r.settlement_requested)

    def test_currency_cap_does_not_mark_weekly_clear_or_abandon_progress(self):
        r = self.failed_boss()
        self.frame(line("锈蚀之徽掉落已达上限", 420, 300), line("确认", 580, 406))
        r.step()
        r.click.assert_called_once_with(635, 416, .45)
        self.assertFalse(r.settlement_requested or r.final_clear)
        self.assertEqual((r.state.result, r.state.floor, r.retry.defeats), ("运行中", 12, 0))

    def test_settlement_never_restarts_a_failed_challenge(self):
        r = self.runner
        r.settlement_requested = True
        self.frame(line("重新挑战本层", 780, 660), line("直接结算", 350, 660))
        self.assertFalse(r.frontend())
        r.click.assert_not_called()

    def test_merged_buttons_do_not_trigger_coordinate_fallback(self):
        r = self.navigation()
        for buttons in ("直接结算继续挑战", "直接结算重新挑战本层"):
            self.frame(line(buttons, 800, 650))
            with self.assertRaisesRegex(RunHalt, "未单独识别"):
                r.frontend()
        r.final_exit = False
        self.frame(line("是否放弃并结算", 500, 310), line("战况报告", 50, 210))
        with self.assertRaisesRegex(RunHalt, "放弃确认框"):
            r.step()
        r.click.assert_not_called()
        self.frame(line("直接结算", 325, 510), line("继续挑战", 930, 520))
        r.step()
        r.click.assert_called_once_with(985, 530, 1)

    def test_ice_retry_reports_observed_immunity_only_on_failure(self):
        r = self.navigation()
        r.fresh_run = False
        r.state.floor = 17
        r.final_exit = False
        r.state.role_verified = r.state.build_verified = False
        r.profile = Mock(return_value={"damage_type": "冰冻", "requires_signet": "初念"})
        r.arena.return_value = True
        self.frame(line("奔狼的领主", 385, 12), line("免疫", 545, 266))
        for _ in range(3):
            r.step()
        r.arena.return_value = False
        self.frame(line("挑战失败", 600, 305))
        with self.assertRaisesRegex(RunHalt, "奔狼的领主.*免疫"):
            r.step()
        self.assertFalse(r.settlement_requested)

    def test_reduced_battle_result_requires_extra_floor_and_actual_score(self):
        r = self.navigation()
        self.frame(line("挑战结束（减负战斗）", 597, 131), line("到达层数", 398, 193),
                   line("18", 410, 228), line("挑战积分", 1081, 193),
                   line("22000", 1058, 227), line("点击空白处关闭界面", 540, 614))
        self.assertTrue(r.result_matches(22000))
        self.assertFalse(r.result_matches(19800))
        self.frame(*(row for row in r.items if row["text"] != "18"))
        self.assertFalse(r.result_matches(22000))

    def test_reduced_score_cannot_end_an_unverified_or_normal_run(self):
        r = self.navigation()
        r.state.floor = 17
        r.final_gate_clicked = r.final_exit = False
        r.navigate = Mock()
        self.frame(line("17/17", 55, 20), line("得分：15400", 33, 87))
        r.navigate_after_battle()
        self.assertFalse(r.final_clear)
        self.frame(line("18/17", 55, 20), line("得分：15400", 33, 87))
        r.update_floor()
        r.step()
        self.assertFalse(r.final_clear or r.final_exit)
        self.frame(line("挑战成功", 980, 130), line("15400", 1080, 230),
                   line("点击空白处关闭界面", 560, 640))
        self.assertFalse(r.result_matches(15400))

    def test_reduced_boss_actual_score_is_lower_than_entrance_estimate(self):
        r = self.navigation()
        r.state.floor = 17
        r.state.role_verified = r.state.build_verified = True
        r.final_gate_clicked = r.final_exit = False
        r.navigate = Mock()
        self.frame(line("17/17", 55, 20), line("得分10850", 60, 96))
        r.update_floor()
        self.frame(line("17/17", 55, 20), line("得分14000", 60, 96))
        r.navigate_after_battle()
        self.assertFalse(r.final_clear)
        r.reduced_run = True
        r.navigate_after_battle()
        self.assertEqual(r.clear_score, 14000)
        r.final_gate_clicked = True
        self.frame(line("18/18", 55, 20), line("得分15400", 60, 96))
        r.update_floor()
        r.update_floor()
        self.assertFalse(r.final_exit)
        self.frame(line("18/18", 55, 20), line("得分14000", 60, 96))
        r.update_floor()
        self.assertTrue(r.final_exit)
        self.frame(line("挑战结束（减负战斗）", 597, 131), line("到达层数", 398, 193),
                   line("18", 410, 228), line("挑战积分", 1081, 193),
                   line("14000", 1058, 227), line("点击空白处关闭界面", 540, 614))
        self.assertTrue(r.result_matches(14000))
        self.assertFalse(r.result_matches(15400))

    def test_reduced_x175_requires_boss_score_and_matching_extra_room(self):
        r = self.navigation()
        r.state.floor = 0
        r.state.role_verified = r.state.build_verified = True
        r.final_gate_clicked = r.final_exit = r.settlement_result_seen = False
        r.navigate = Mock()
        self.frame(line("抵达层数-减负层", 55, 20))
        r.step()
        self.frame(line("抵达层数-第8层", 55, 20))
        r.step()
        r.step()
        self.assertEqual(r.state.floor, 8)
        self.assertFalse(r.reduced_hud)
        r.state.floor = 17
        self.frame(line("17/17", 55, 20), line("得分：10850", 33, 87))
        r.update_floor()
        self.frame(line("17/17", 55, 20), line("得分：15300", 33, 87))
        r.navigate_after_battle()
        self.assertFalse(r.final_clear)
        self.frame(line("17/17", 55, 20), line("得分：15400", 33, 87))
        r.navigate_after_battle()
        self.assertTrue(r.final_clear)
        self.assertEqual(r.clear_score, 15400)
        r.final_gate_clicked = True
        self.frame(line("18/17", 55, 20), line("得分：15400", 33, 87))
        r.update_floor()
        self.assertFalse(r.final_exit)
        self.frame(line("18/17", 55, 20), line("得分：15300", 33, 87))
        r.step()
        self.assertFalse(r.final_exit)
        r.click.assert_not_called()
        self.frame(line("18/17", 55, 20), line("得分：15400", 33, 87))
        r.step()
        self.assertTrue(r.final_exit)
        r.click.assert_called_once_with(43, 36)
        r.checkpoint = r.output / "pending.json"
        self.frame(line("是否放弃并结算", 390, 350), line("放弃", 420, 460))
        r.step()
        self.assertTrue(r.settlement_requested)
        self.frame(line("挑战结束（减负战斗）", 597, 131), line("到达层数", 398, 193),
                   line("18", 410, 228), line("挑战积分", 1081, 193),
                   line("15400", 1058, 227), line("点击空白处关闭界面", 540, 614))
        r.step()
        self.assertTrue(r.settlement_result_seen)
        self.frame(line("命定的歧路", 1080, 180), line("深层序列", 1020, 100))
        with self.assertRaisesRegex(RunHalt, "已完成"):
            r.step()
        self.assertEqual(r.state.result, "通关")

    def test_settlement_does_not_dismiss_result_while_lobby_background_loads(self):
        r = self.navigation()
        r.state.floor = r.state.total = 18
        r.state.role_verified = r.state.build_verified = r.reduced_run = True
        r.final_clear = r.final_exit = True
        r.clear_score = 14000
        r.settlement_animation_waits = 0
        r.settlement_result_seen = False
        r.checkpoint = r.output / "pending.json"
        r.progress_at = time.monotonic() - 60  # 已花较长时间核对暂停菜单中的刻印
        self.frame(line("是否放弃并结算", 390, 350), line("放弃", 420, 460))
        r.step()
        self.frame(line("战斗失败", 600, 305))
        r.step()
        self.assertEqual(r.retry.defeats, 0)
        r.click.reset_mock()
        self.frame()
        r.step()
        self.frame(line("命定的歧路", 1050, 300), line("深层序列", 1060, 122))
        r.step()
        self.frame(line("点击空白处关闭界面", 540, 614))
        for _ in range(3):
            r.step()
        with self.assertRaisesRegex(RunHalt, "保留成绩页"):
            r.step()
        r.context.tasker.controller.post_click_key.assert_not_called()
        r.click.assert_not_called()
        self.assertFalse(r.settlement_result_seen)

    def test_end_room_requires_confirmed_floor_and_matching_result_score(self):
        r = self.navigation()
        r.state.floor = 17
        r.state.role_verified = r.state.build_verified = True
        r.final_gate_clicked = r.final_exit = r.settlement_result_seen = False
        r.navigate = Mock()
        self.frame(line("得分19800", 50, 100))
        r.navigate_after_battle()
        self.assertTrue(r.final_clear)
        self.assertEqual(r.clear_score, 19800)
        r.final_gate_clicked = True
        self.frame(line("18/17", 55, 20))
        r.update_floor()
        self.assertFalse(r.final_exit)
        r.update_floor()
        self.assertTrue(r.final_exit)
        r.checkpoint = r.output / "pending.json"
        self.frame(line("是否放弃并结算", 390, 350), line("放弃", 420, 460),
                   line("状态列表", 55, 644), line("战况报告", 45, 210), line("往世乐土", 55, 130))
        r.step()
        self.assertTrue(r.settlement_requested)
        self.assertTrue(r.checkpoint.exists())
        r.settlement_animation_waits = 0
        for score in ("18000", "19800"):
            self.frame(line("点击空白处关闭界面", 560, 640), line("挑战成功", 980, 130),
                       line(score, 1080, 230))
            r.step()
            self.assertEqual(r.settlement_result_seen, score == "19800")
        self.frame(line("命定的歧路", 1050, 300), line("深层序列", 1060, 122))
        with self.assertRaisesRegex(RunHalt, "已完成"):
            r.step()
        self.assertEqual(r.state.result, "通关")
        self.assertFalse(r.checkpoint.exists())


class DesktopResources(unittest.TestCase):
    def test_resume_after_boss_with_broken_single_line_health_ocr(self):
        context = Mock()
        hud = SimpleNamespace(hit=False)
        rows = [SimpleNamespace(**line("抵达层数-12/17", 94, 10)),
                SimpleNamespace(**line("4144/5848", 361, 637))]
        context.run_recognition.side_effect = lambda node, image: (
            SimpleNamespace(hit=True, all_results=rows) if node == "乐土自动-OCR" else hud)
        argv = SimpleNamespace(image=None)
        self.assertIsNotNone(ElysianInStage().analyze(context, argv))
        self.assertEqual(context.run_recognition.call_count, 1)
        rows[1] = SimpleNamespace(**line("600/600", 1005, 478))
        self.assertIsNone(ElysianInStage().analyze(context, argv))

    def test_normalized_handover_and_options(self):
        Tasker.set_stdout_level(LoggingLevelEnum.Off)
        assets = Path(__file__).resolve().parents[1] / "assets"
        options = jsonc.loads((assets / "tasks/周常/往世乐土.json").read_text(encoding="utf-8"))["option"]
        resource = Resource()
        for directory in ("base", "resource_win32"):
            self.assertTrue(resource.post_bundle(assets / "resource" / directory).wait().status.succeeded)
        for option in ("往世乐土-关内角色", "往世乐土-关内流派", "往世乐土-商店处理策略"):
            data = options[option]
            case = next(c for c in data["cases"] if c["name"] == data.get("default_case", data["cases"][0]["name"]))
            self.assertTrue(resource.override_pipeline(case["pipeline_override"]))
        self.assertTrue(ElysianConfigure().run(resource, None))
        node = resource.get_node_data("乐土关内-接管")
        self.assertTrue(node["enabled"])
        config = node["action"]["param"]["custom_action_param"]
        self.assertFalse(config["shop_enabled"])
        self.assertEqual(config["variant"], "elysian_huashang")
        self.assertFalse(handover_patch(resource, stop=False))
        self.assertTrue(resource.override_pipeline(options["往世乐土-商店处理策略"]["cases"][1]["pipeline_override"]))
        self.assertTrue(ElysianConfigure().run(resource, None))
        self.assertTrue(resource.get_node_data("乐土关内-接管")["action"]["param"]["custom_action_param"]["shop_enabled"])
        # 重复覆盖后保留唯一的继续入口，且不会跳回大厅去触发直接结算。
        pending = "往世乐土-有未完成的进度-直接结算"
        resume = "往世乐土-继续未完成的挑战"
        lobby = resource.get_node_data("往世乐土-已进入往世乐土")["next"]
        self.assertEqual([n["jump_back"] for n in lobby if n["name"] == pending], [False])
        self.assertEqual([n["name"] for n in resource.get_node_data(pending)["next"]], [resume])
        self.assertEqual(resource.get_node_data(resume)["recognition"]["param"]["expected"], ["^继续挑战$"])
        self.assertEqual(resource.get_node_data(resume)["next"][0]["name"], "乐土关内-接管")
