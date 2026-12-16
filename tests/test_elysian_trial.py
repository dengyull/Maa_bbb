"""试跑仅回放关内 OCR、门与摊位检测，所有鼠标和键盘操作均使用模拟对象。"""
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from agent.custom.action.ElysianRun import ElysianRun, RunHalt, matches_armor
from agent.custom.utils.ElysianPolicy import RunState, gate_order, shop_due, visit_stall


def row(text, x, y):
    return {"text": text, "box": [x, y, 100, 20]}


def gate(label, x=600):
    return {"cls_index": label, "score": .9, "box": [x, 230, 80, 120]}


class TrialTests(unittest.TestCase):
    def setUp(self):
        r = self.r = ElysianRun(threading.Event(), Mock(), Mock(), ".")
        r.state = RunState(trial=True, shop_enabled=False, role_verified=True, build_verified=True)
        r.context = SimpleNamespace(tasker=SimpleNamespace(stopping=False, controller=Mock()),
                                    get_node_data=lambda name: None)
        r.read = r.phase = r.save = Mock()
        r.motion.walk = Mock()
        r.swipe = Mock()
        r.hit = Mock(return_value=None)
        r.click = Mock(return_value=True)
        r.arena = Mock(return_value=False)
        r.combat.run = Mock(return_value=True)
        r.select_signet = Mock()
        r.shop = Mock()
        r.detect_gates = Mock(return_value=[])
        r.keyboard_layout = Mock(return_value=False)
        r.stop_event.wait = Mock()
        r.enter_pending = r.pending_signet = r.gate_recovery_phase = None
        r.settlement_requested = r.final_clear = r.final_exit = r.fresh_run = False
        r.progress_at = time.monotonic()
        r.combat_args = None

    def frame(self, *items):
        self.r.items = items
        self.r.text = "".join(i["text"] for i in items)

    def floor(self, number):
        self.frame(row(f"{number}/17", 15, 10))
        self.r.update_floor()
        self.r.update_floor()
        self.assertEqual(self.r.state.floor, number)

    def test_recheck_truncated_label_requires_same_floor(self):
        r = self.r
        r.frame = object()
        r.context.run_recognition = Mock()
        for read, expected in (("1/17", "1/17"), ("7/17", "1/1"), ("1/1", "1/1")):
            self.frame(row("抵达层数-1/1", 97, 13))
            r.context.run_recognition.return_value = SimpleNamespace(
                hit=True, filtered_results=[SimpleNamespace(text=read)]
            )
            r.recheck_floor_label()
            self.assertEqual(r.items[0]["text"], "抵达层数-" + expected)

    @patch("agent.custom.action.ElysianRun.MoveInput.available", return_value=True)
    def test_keyboard_corrects_lateral_offset_before_walking(self, _available):
        r = self.r
        r.reset_steering()
        r.nav_steps = 0
        r.approach("刹那", 549, 56, True)
        r.motion.walk.assert_called_once_with(r.context, -76, .28, dy=0)
        r.approach("刹那", 625, 75, True)
        self.assertEqual(r.motion.walk.call_count, 2)
        self.assertNotIn("dy", r.motion.walk.call_args.kwargs)

    @patch("agent.custom.action.ElysianRun.MoveInput.available", return_value=True)
    def test_keyboard_overshoot_switches_to_turns_only_for_this_gate(self, _available):
        r = self.r
        r.nav_steps = 0
        r.approach("旭光", 718, 80, True)
        r.motion.walk.assert_called_once_with(r.context, 76, .28, dy=0)
        r.approach("旭光", 369, 81, True)
        r.approach("旭光", 628, 90, True)
        r.approach("旭光", 532, 95, True)
        self.assertEqual(r.swipe.call_count, 2)
        self.assertEqual(r.motion.walk.call_count, 2)
        self.assertNotIn("dy", r.motion.walk.call_args.kwargs)
        r.approach("无限", 730, 70, True)
        r.motion.walk.assert_called_with(r.context, 76, .28, dy=0)
        r.reset_steering()
        r.approach("旭光", 532, 95, True)
        r.motion.walk.assert_called_with(r.context, -76, .28, dy=0)

    def test_leaf_over_slash_needs_two_actual_fraction_readings(self):
        r = self.r
        r.frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        r.frame[20, 185] = [138, 209, 254]
        for initial, number, expected in (("抵达层数", "6/17", "抵达层数-6/17"),
                                         ("抵达层数-67", "6/17", "抵达层数-6/17"),
                                         ("抵达层数-G/A7", "6/17", "抵达层数-6/17"),
                                         ("抵达层数-6/A17", "6/A17", "抵达层数-6/A17"),
                                         ("抵达层数-6A17", "8/17", "抵达层数-6A17")):
            with self.subTest(initial=initial, number=number):
                r.context.run_recognition = Mock(side_effect=[
                    SimpleNamespace(hit=True, filtered_results=[SimpleNamespace(text=value)])
                    for value in ("抵达层数-6/17", number)])
                self.frame(row(initial, 96, 11))
                r.recheck_floor_label()
                self.assertEqual(r.items[0]["text"], expected)
                self.assertEqual(r.frame[20, 185].tolist(), [138, 209, 254])
                masked = r.context.run_recognition.call_args.args[1]
                self.assertEqual(masked[20, 185].tolist(), [230, 230, 230])

    def test_shop_floor_extra_digit_needs_whole_label_and_number(self):
        r = self.r
        self.floor(5)
        r.trial_shop_floor = 6
        r.frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        def reading(value):
            return SimpleNamespace(hit=True, filtered_results=[SimpleNamespace(text=value)])
        r.context.run_recognition = Mock(side_effect=[reading("抵达层数-6/17"), reading("6/17")])
        self.frame(row("抵达层数-6/17", 96, 11))
        r.update_floor()
        self.assertEqual(r.state.floor, 5)
        self.frame(row("抵达层数16/17", 96, 13))
        r.recheck_floor_label()
        r.update_floor()
        self.assertEqual(r.state.floor, 6)
        self.assertEqual(r.context.run_recognition.call_count, 2)

    def test_shop_floor_recheck_never_truncates_a_real_tens_digit(self):
        r = self.r
        self.floor(5)
        r.frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        for target, reads in ((None, []), (7, []), (6, ["抵达层数16/17"]),
                              (6, ["抵达层数-6/17", "8/17"])):
            with self.subTest(target=target, reads=reads):
                r.trial_shop_floor = target
                r.context.run_recognition = Mock(side_effect=[
                    SimpleNamespace(hit=True, filtered_results=[SimpleNamespace(text=value)])
                    for value in reads])
                self.frame(row("抵达层数16/17", 96, 13))
                r.recheck_floor_label()
                with self.assertRaisesRegex(RunHalt, "楼层标志异常"):
                    r.step()
                self.assertEqual(r.state.floor, 5)
                r.motion.walk.assert_not_called()
                r.combat.run.assert_not_called()

    def test_truncated_floor_waits_for_full_read_without_acting(self):
        r = self.r
        self.floor(1)
        self.frame(row("抵达层数-1/1", 97, 13))
        for _ in range(3):
            r.step()
        self.assertEqual((r.state.floor, r.state.total), (1, 17))
        r.motion.walk.assert_not_called()
        r.click.assert_not_called()
        r.combat.run.assert_not_called()
        self.frame(row("抵达层数-1/17", 97, 13))
        self.assertFalse(r.trial_guard())
        self.frame(row("抵达层数-1/1", 97, 13))
        for _ in range(3):
            self.assertTrue(r.trial_guard())
        with self.assertRaisesRegex(RunHalt, "楼层标志异常"):
            r.step()

    def test_extra_signet_story_is_not_a_card_when_history_is_misread(self):
        r = self.r
        self.floor(4)
        self.frame(row("隐藏", 53, 22), row("万史", 206, 27), row("自动", 1024, 21),
                   row("跳过", 1152, 21), row("限时挑战成功，额外获得一次选择刻印的机会。", 206, 578))
        self.assertFalse(r.signet_page())
        r.step()
        r.select_signet.assert_not_called()
        r.click.assert_called_once_with(1200, 40)
        for _ in range(3):
            r.step()
        with self.assertRaisesRegex(RunHalt, "剧情跳过"):
            r.step()

    def test_single_skip_or_combat_hud_cannot_confirm_dialogue(self):
        self.frame(row("跳过", 1152, 21), row("自动", 1024, 21))
        self.assertFalse(self.r.story_page())
        self.frame(row("隐藏", 53, 22), row("自动", 1024, 21), row("历史", 206, 27),
                   row("跳过", 1152, 21), row("抵达层数-4/17", 97, 13))
        self.assertFalse(self.r.story_page())

    def test_shop_priority_changes_on_three_and_ends_before_ten(self):
        state = self.r.state
        state.gate_priority = ["黄金", "商店"]
        for floor in range(1, 10):
            state.floor = floor
            if floor < 3:
                self.assertNotIn("商店", gate_order(state))
            elif floor < 9:
                self.assertEqual(gate_order(state)[:2], ["商店", "黄金"])
            else:
                self.assertFalse(gate_order(state))

    def test_normal_shop_after_seven_and_fifteen(self):
        state = RunState(shop_after=[7, 15], signet_priority=["商店", "空梦"])
        for floor in range(1, 18):
            state.floor = floor
            with self.subTest(floor=floor):
                # 抵达摊位后先访问，再评估离开这层时的门。
                self.assertEqual(visit_stall(state), floor in (8, 16))
                if visit_stall(state):
                    state.shop_visits.append(floor)
                    self.assertFalse(visit_stall(state))
                self.assertEqual(shop_due(state), floor in (7, 15))
                self.assertEqual(gate_order(state)[0] == "商店", floor in (7, 15))
        state.shop_visits.clear()
        state.floor = 8
        self.assertTrue(shop_due(state))
        self.assertEqual(gate_order(state)[0], "商店")
        state.floor = 9
        self.assertTrue(visit_stall(state))
        state.shop_enabled = False
        self.assertFalse(visit_stall(state))
        state.floor = 15
        self.assertFalse(shop_due(state))

    def test_armor_alias_does_not_match_longer_name(self):
        self.assertTrue(matches_armor("Lv.80 狂热蓝调Δ", "樱桃炸弹"))
        self.assertTrue(matches_armor("破晓强袭", "女武神·强袭"))
        self.assertTrue(matches_armor("暮光骑士月煌", "处刑装·紫苑"))
        self.assertTrue(matches_armor("嗨 爱愿妖精", "嗨♪爱愿妖精♥"))
        self.assertFalse(matches_armor("真理之律者", "理之律者"))

    def test_resume_deduplicates_blessing_name_from_pause_page(self):
        state = RunState(role="空梦·掠集之兽", variant="elysian_felis")
        for text in ("「隐爪」的祝福+", "隐爪", "「猫眼」的祝福+", "猫眼"):
            state.record(text, "真我")
        self.assertEqual(state.acquired, ["「隐爪」的祝福+", "「猫眼」的祝福+"])
        self.assertEqual(state.families["真我"], 2)

    def test_trial_resuming_after_three_cannot_use_an_exit(self):
        r = self.r
        r.state.role_verified = False
        self.floor(6)
        self.assertEqual(r.trial_shop_floor, 6)
        self.frame(row("前往", 1070, 390), row("黄金", 30, 270))
        r.step()
        r.combat.run.assert_not_called()
        r.click.assert_not_called()

    def test_shop_orb_guides_movement_only_in_confirmed_shop(self):
        import numpy as np
        from agent.custom.utils.ElysianVision import merchant_orb
        r = self.r
        self.floor(6)
        r.frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        r.frame[260:290, 776:846] = [245, 175, 160]
        r.frame[290:320, 776:846] = [243, 105, 80]
        self.assertIsNone(merchant_orb(r.frame))
        r.frame[150:230, 862:989] = [81, 136, 190]
        self.assertFalse(r.approach_merchant([]))
        r.trial_shop_floor = 6
        r.approach = Mock()
        self.assertTrue(r.approach_merchant([]))
        r.approach.assert_called_once()
        r.click.assert_not_called()

    def test_first_two_exclusives_do_not_require_a_visible_floor(self):
        for name in ("华裳", "尽善"):
            self.frame(row("请选择英桀的刻印", 550, 90), row("「"+name+"」的祝福+", 545, 205))
            self.r.step()
        self.assertEqual(self.r.select_signet.call_count, 2)
        self.frame(row("选择刻印", 1020, 635), row("黄金+1", 550, 222))
        self.r.step()
        self.assertEqual(self.r.select_signet.call_count, 2)

    def test_panel_waits_for_floor_then_selects_visible_shop(self):
        self.frame(row("3/17", 45, 20), row("请选择下一层传送锚点", 480, 90),
                   row("真我", 300, 200), row("商店", 590, 200), row("黄金", 890, 200))
        self.r.step()
        self.r.click.assert_not_called()
        self.r.step()
        self.r.click.assert_called_once_with(647, 350, .8)
        self.r.step()
        self.assertEqual(self.r.click.call_count, 1)

    def test_panel_never_uses_a_previous_frame_or_conflicting_titles(self):
        r = self.r
        self.floor(4)
        self.frame(row("商店", 300, 200))
        r.gate_panel()
        self.frame(row("商店", 300, 200), row("黄金", 314, 201), row("空梦", 590, 200))
        r.panel_since -= 2
        r.gate_panel()
        r.click.assert_not_called()
        self.frame(row("黄金", 590, 200))
        r.gate_panel()
        r.click.assert_called_once_with(647, 350, .8)

    def test_no_shop_before_nine_allows_only_verified_transitions(self):
        r = self.r
        self.floor(3)
        for floor in range(3, 9):
            self.frame(row("黄金", 100, 256), row("前往", 1080, 410))
            r.navigate()
            self.assertEqual(r.trial_departure, floor)
            self.frame()
            r.step()
            self.frame(row(f"{floor+1}/17", 24, 10))
            r.step()
            self.assertEqual(r.state.floor, floor)
            r.update_floor()
            self.assertEqual(r.state.floor, floor+1)
        self.assertEqual(r.click.call_count, 6)
        r.combat.run.assert_not_called()

    def test_shop_gate_precedes_other_prompts_and_stall(self):
        r = self.r
        self.floor(5)
        self.frame(row("黄金", 55, 275), row("前往", 1080, 410))
        r.detect_gates.return_value = [gate(19), gate(13), gate(10, 710)]
        r.approach = Mock()
        r.navigate()
        self.assertEqual(r.state.target, "商店")
        r.click.assert_not_called()

    def test_shop_transition_only_allows_stall_and_stops_on_shop_page(self):
        r = self.r
        self.floor(5)
        self.frame(row("菲莉丝的商店", 30, 271), row("前往", 1050, 420))
        r.navigate()
        self.assertEqual(r.trial_shop_floor, 6)
        r.click.reset_mock()
        self.frame(row("前往", 1050, 420), row("黄金", 30, 271))
        r.step()
        self.floor(6)
        r.step()
        r.click.assert_not_called()
        self.frame(row("商店", 760, 285))
        r.step()
        r.click.assert_called_once()
        self.frame(row("购买刻印", 32, 111), row("升级刻印", 30, 198), row("购买刻印", 1030, 655))
        with self.assertRaisesRegex(RunHalt, "未购买"):
            r.step()
        self.assertEqual(r.state.result, "试跑已进店")
        r.shop.assert_not_called()
        r.combat.run.assert_not_called()
        self.assertEqual(r.click.call_count, 1)

    def test_shop_dialogue_blocks_stall_navigation_until_shop_is_visible(self):
        r = self.r
        self.floor(6)
        r.trial_shop_floor = 6
        r.merchant_attempts = 1
        r.detect_gates.return_value = [gate(13)]
        self.frame(row("隐藏", 56, 23), row("历史", 197, 25), row("自动", 1026, 23),
                   row("跳过", 1153, 23), row("帕朵菲莉丝", 370, 528))
        r.step()
        r.click.assert_called_once_with(1200, 40)
        self.frame(row("跳过剧情", 510, 265), row("确认", 725, 465))
        r.step()
        self.assertEqual(r.click.call_count, 2)
        self.frame(row("抵达层数-6/17", 98, 14), row("商店", 737, 292))
        r.step()
        self.assertEqual(r.click.call_count, 2)
        self.frame()
        r.step()
        r.motion.walk.assert_not_called()
        r.swipe.assert_not_called()
        r.detect_gates.assert_not_called()
        self.frame(row("购买刻印", 32, 111), row("升级刻印", 30, 198), row("购买刻印", 1030, 655))
        with self.assertRaisesRegex(RunHalt, "未购买"):
            r.step()
        self.assertEqual(r.state.result, "试跑已进店")
        self.assertEqual(r.click.call_count, 2)
        r.shop.assert_not_called()

    def test_shop_rechecks_prompt_after_transition_timeout(self):
        r = self.r
        self.floor(6)
        r.trial_shop_floor = 6
        self.frame(row("抵达层数-6/17", 98, 14), row("商店", 737, 292))
        r.step()
        r.step()
        self.assertEqual(r.merchant_attempts, 1)
        r.merchant_wait_until = time.monotonic() - 1
        r.step()
        self.assertEqual(r.merchant_attempts, 2)

    def test_shop_skip_confirmation_is_bounded(self):
        r = self.r
        self.floor(6)
        r.trial_shop_floor = 6
        self.frame(row("跳过剧情", 510, 265), row("确认", 725, 465))
        for _ in range(4):
            r.step()
        with self.assertRaisesRegex(RunHalt, "确认未生效"):
            r.step()
        self.assertEqual(r.click.call_count, 4)
        r.motion.walk.assert_not_called()

    def test_ninth_floor_cannot_leave_even_for_a_shop_gate(self):
        r = self.r
        self.floor(9)
        self.frame(row("商店", 75, 245), row("前往", 1080, 410))
        r.detect_gates.return_value = [gate(10), gate(13)]
        for _ in range(8):
            r.navigate()
        with self.assertRaisesRegex(RunHalt, "第 9 层"):
            r.navigate()
        with self.assertRaisesRegex(RunHalt, "第 10 层"):
            r.gate_panel()
        self.assertEqual(r.state.result, "试跑未进店")
        r.click.assert_not_called()
        r.context.tasker.controller.post_click_key.assert_not_called()

    def test_visible_stall_prevents_interaction_with_an_adjacent_normal_gate(self):
        r = self.r
        self.floor(6)
        r.detect_gates.return_value = [gate(13)]
        self.frame(row("黄金", 100, 250), row("前往", 910, 365))
        r.navigate()
        r.click.assert_not_called()
        r.motion.walk.assert_called_once()
        self.frame(row("商店", 760, 270))
        r.step()
        r.click.assert_called_once()
        self.assertEqual(r.trial_shop_floor, 6)
        self.frame(row("前往", 850, 385), row("黄金", 90, 271))
        r.step()
        self.assertEqual(r.click.call_count, 1)
        self.frame(row("7/17", 10, 10))
        with self.assertRaisesRegex(RunHalt, "越过预期商店"):
            r.step()

    def test_missing_floor_at_stall_requires_both_text_and_model_while_loading(self):
        r = self.r
        self.floor(8)
        self.frame(row("商店", 30, 245), row("前往", 912, 388))
        r.navigate()
        self.assertEqual(r.trial_shop_floor, 9)
        r.click.reset_mock()
        self.frame(row("商店", 745, 288))
        r.step()
        r.click.assert_not_called()
        r.detect_gates.return_value = [gate(13)]
        r.step()
        r.click.assert_called_once()
        self.assertEqual(r.trial_shop_floor, 9)
        self.frame(row("购买刻印", 56, 86))
        r.step()
        r.shop.assert_not_called()
        self.assertEqual(r.click.call_count, 1)

    def test_conflicting_gate_names_and_shop_coin_descriptions_are_not_authority(self):
        r = self.r
        self.floor(6)
        for label in ("下一层作战可获得商店银币", "黄金商店", "黄金浮生"):
            with self.subTest(label=label):
                self.frame(row(label, 90, 260), row("前往", 1010, 410))
                self.assertIsNone(r.gate_prompt()[1])

    def test_signin_settlement_and_late_floors_do_not_receive_input(self):
        for label in ("每日签到签到奖励", "直接结算", "点击空白处关闭界面", "10/17", "3/3"):
            with self.subTest(label=label):
                self.frame(row(label, 32, 11), row("领取", 630, 640))
                with self.assertRaises(RunHalt):
                    self.r.step()
                self.r.click.assert_not_called()
                self.r.combat.run.assert_not_called()

    def test_same_gate_must_be_confirmed_before_retry(self):
        r = self.r
        self.floor(4)
        self.frame(row("4/17", 15, 10), row("黄金", 100, 250), row("前往", 910, 365))
        r.navigate()
        r.enter_at = time.monotonic() - 5
        r.step()
        r.step()
        self.assertIsNone(r.enter_pending)
        self.assertIsNone(r.trial_departure)
        r.navigate()
        self.assertEqual(r.click.call_count, 2)

    def test_overshoot_repositions_only_with_same_floor_and_refresh_button(self):
        r = self.r
        self.floor(2)
        self.frame(row("2/17", 15, 10), row("天慧", 100, 250), row("前往", 910, 365))
        r.navigate()
        r.enter_at = time.monotonic() - 9
        self.frame(row("2/17", 15, 10))
        r.step()
        r.motion.walk.assert_not_called()
        r.hit.side_effect = lambda name: name == "乐土自动-刷新门"
        self.frame(row("加载中", 1010, 659))
        r.step()
        r.motion.walk.assert_not_called()
        self.frame(row("2/17", 15, 10))
        r.step()
        r.motion.walk.assert_called_once()
        self.assertIsNone(r.trial_departure)
        self.assertIsNone(r.enter_pending)
        self.assertEqual(r.click.call_count, 1)

    def test_lost_shop_gate_does_not_immediately_switch_to_adjacent_gate(self):
        r = self.r
        self.floor(5)
        r.detect_gates.return_value = [gate(10)]
        r.approach = Mock()
        r.navigate()
        r.detect_gates.return_value = [gate(22)]
        r.navigate()
        self.assertEqual(r.state.target, "商店")
        r.motion.walk.assert_called_once()
        r.click.assert_not_called()
