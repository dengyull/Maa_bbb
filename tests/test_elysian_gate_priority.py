"""回放乐土门前提示和同帧门标。仅模拟识别与输入，保留实际寻路和进门判断。"""

import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from agent.custom.action.ElysianRun import ElysianRun
from agent.custom.utils.ElysianPolicy import RunState
from agent.custom.utils.ElysianVision import red_portals


def gate(label, cx=640, score=.85):
    return {"cls_index": label, "score": score, "box": [cx - 40, 185, 80, 160]}


def row(text, x, y):
    return {"text": text, "box": [x, y, 100, 20]}


class GatePriorityTests(unittest.TestCase):
    def navigation(self, floor=1, *, trial=False):
        r = ElysianRun(threading.Event(), Mock(), Mock(), ".")
        r.state = RunState(
            trial=trial, shop_enabled=not trial, shop_after=[7, 15],
            role_verified=True, build_verified=True,
            gate_priority=["黄金", "繁星", "天慧", "空梦"],
        )
        r.context = SimpleNamespace(
            tasker=SimpleNamespace(stopping=False, controller=Mock()),
            get_node_data=lambda name: {"action": "KeyDown"} if "Alt" in name else None,
        )
        r.frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        r.phase = Mock(side_effect=lambda phase, detail="": setattr(r.state, "phase", phase))
        r.save = Mock()
        r.motion.walk = Mock()
        r.swipe = Mock()
        r.click = Mock(return_value=True)
        r.hit = Mock(return_value=None)
        r.detect_gates = Mock(return_value=[])
        r.stop_event.wait = Mock(return_value=False)
        r.enter_pending = None
        r.final_clear = r.final_exit = r.settlement_requested = False
        r.items = [row(f"{floor}/17", 30, 15)]
        r.text = r.items[0]["text"]
        r.update_floor()
        r.update_floor()
        self.assertEqual(r.state.floor, floor)
        return r

    def observe(self, r, prompt, *detections):
        r.items = [row(f"{r.state.floor}/17", 30, 15)]
        if prompt:
            r.items.extend((row(prompt, 90, 260), row("前往", 1090, 425)))
        r.text = "".join(item["text"] for item in r.items)
        r.detect_gates.return_value = list(detections)
        r.navigate()

    def assert_no_entry(self, r):
        self.assertIsNone(r.enter_pending)
        r.click.assert_not_called()
        r.context.tasker.controller.post_click_key.assert_not_called()

    def assert_entered(self, r, name):
        self.assertEqual(r.state.target, name)
        self.assertEqual(r.enter_pending, r.state.floor)
        self.assertEqual(r.click.call_count + r.context.tasker.controller.post_click_key.call_count, 1)

    def test_higher_priority_gate_beats_nearby_prompt(self):
        r = self.navigation()
        # 已靠近空梦，黄金在右侧另一扇门上。先调整方向，抵达后才按前往。
        self.observe(r, "空梦", gate(3), gate(19, 925))
        self.assert_no_entry(r)
        self.assertEqual(r.state.target, "黄金")
        self.assertTrue(r.swipe.called or r.motion.walk.called)
        self.observe(r, "黄金", gate(19), gate(3, 320))
        self.assert_entered(r, "黄金")

    @patch("agent.custom.action.ElysianRun.MoveInput.available", return_value=True)
    def test_nearby_prompt_blocks_turn_short_strafe_once_then_reread(self, _):
        for side in (1, -1):
            r = self.navigation()
            other = gate(19, 640 + 199 * side)
            self.observe(r, "空梦", gate(3), other)
            self.observe(r, "空梦", gate(3), other)
            r.swipe.assert_called_once()
            r.motion.walk.assert_called_once_with(r.context, 76 * side, .25, dy=0)
            self.assert_no_entry(r)
            self.observe(r, "黄金", gate(19), gate(3, 320))
            self.assert_entered(r, "黄金")

    def test_third_floor_trial_prefers_shop_over_configured_first_choice(self):
        r = self.navigation(3, trial=True)
        self.observe(r, "黄金", gate(19), gate(10, 925))
        self.assert_no_entry(r)
        self.assertEqual(r.state.target, "商店")
        self.assertTrue(r.swipe.called or r.motion.walk.called)
        self.observe(r, "菲莉丝的商店", gate(10), gate(19, 320))
        self.assert_entered(r, "商店")
        self.assertEqual(r.trial_shop_floor, 4)

    def test_weak_disabled_or_lower_priority_detection_cannot_divert_prompt(self):
        for current, label, other in (
            ("空梦", 3, gate(19, 925, .31)),
            ("空梦", 3, gate(1, 925, .97)),
            ("黄金", 19, gate(3, 925, .97)),
        ):
            with self.subTest(current=current, other=other):
                r = self.navigation()
                r.state.gate_priority.insert(0, "鏖灭")
                r.state.disabled_families = ["鏖灭"]
                self.observe(r, current, gate(label), other)
                self.assert_entered(r, current)
                r.swipe.assert_not_called()
                r.motion.walk.assert_not_called()

    @patch("agent.custom.action.ElysianRun.time.monotonic")
    def test_occlusion_preserves_target_then_allows_a_confirmed_fallback(self, clock):
        clock.return_value = 100.
        r = self.navigation()
        self.observe(r, None, gate(3), gate(19, 925))
        self.assertEqual(r.state.target, "黄金")
        # 转向时角色挡住黄金门标，左侧面板仍显示身边的空梦。
        clock.return_value += 1
        self.observe(r, "空梦", gate(0), gate(3, 425))
        self.assert_no_entry(r)
        self.assertEqual(r.state.target, "黄金")
        # 优先门一直没再出现时，不应无限守着旧位置。
        for _ in range(20):
            clock.return_value += 1
            self.observe(r, "空梦", gate(3))
            if r.enter_pending is not None:
                break
        self.assert_entered(r, "空梦")

    def test_required_boss_and_scheduled_shop_keep_priority(self):
        for floor, prompt, label, target in (
            (16, "首领", 23, "首领"),
            (7, "菲莉丝的商店", 10, "商店"),
            (15, "菲莉丝的商店", 10, "商店"),
        ):
            with self.subTest(floor=floor):
                r = self.navigation(floor)
                self.observe(r, prompt, gate(label), gate(19, 925, .98))
                self.assert_entered(r, target)

    def test_trial_cannot_take_shop_before_third_floor(self):
        r = self.navigation(2, trial=True)
        self.observe(r, "黄金", gate(19), gate(10, 925, .98))
        self.assert_entered(r, "黄金")
        self.assertIsNone(r.trial_shop_floor)

    def test_disabled_prompt_never_allows_an_interaction(self):
        r = self.navigation()
        r.state.disabled_families = ["鏖灭"]
        self.observe(r, "鏖灭", gate(1), gate(19, 925))
        self.assert_no_entry(r)

    @patch("agent.custom.action.ElysianRun.MoveInput.available", return_value=True)
    def test_scan_once_then_lock_best_newly_visible_gate(self, _available):
        r = self.navigation()
        self.observe(r, None, gate(3, 960), gate(15, 1110))
        r.swipe.assert_called_once()
        r.motion.walk.assert_not_called()
        self.observe(r, None, gate(3, 570), gate(19, 681))
        self.assertEqual(r.state.target, "黄金")
        self.assertEqual(r.swipe.call_count, 1)
        self.assertEqual(r.motion.walk.call_count, 1)

    def test_overlapping_prediction_does_not_override_gate_text(self):
        r = self.navigation()
        self.observe(r, "空梦", gate(19, 645, .99))
        self.assert_entered(r, "空梦")

    def test_detours_cannot_block_entry_indefinitely(self):
        r = self.navigation()
        for _ in range(5):
            self.observe(r, "空梦", gate(3), gate(19, 940))
            if r.enter_pending:
                break
        self.assert_entered(r, "空梦")

    def test_partial_shop_anchor_stops_within_reach_and_waits_for_button(self):
        # 12:15:07 读到左侧说明，右侧「前往」漏识别；旧版继续向前冲出交互区。
        r = self.navigation(15)
        r.items.extend([row("启动传送锚点", 30, 282), row("下一层将前往菲莉丝的商店", 38, 320)])
        r.text = "".join(item["text"] for item in r.items)
        r.frame_target = [gate(8)]
        r.navigate()
        self.assertEqual(r.state.phase, "复核门前提示")
        self.assert_no_entry(r)
        r.motion.walk.assert_not_called()
        r.swipe.assert_not_called()
        self.observe(r, "菲莉丝的商店", gate(19, 900))
        self.assert_entered(r, "商店")

    def test_missing_button_rechecks_before_fallback_and_honors_shop_priority(self):
        r = self.navigation(15)
        r.detect_gates.return_value = [gate(10, 920)]
        for _ in range(3):
            r.items = [row("启动传送锚点", 30, 282), row("下一层奖励黄金", 38, 320)]
            r.text = "".join(item["text"] for item in r.items)
            r.navigate()
        self.assert_no_entry(r)
        self.assertEqual(r.state.target, "商店")

    @patch("agent.custom.action.ElysianRun.MoveInput.available", return_value=True)
    def test_single_frame_turns_before_w_and_slows_near_gate(self, _available):
        r = self.navigation(15)
        # 12:13:47 起单门 x≈928→760，键盘 W 无法沿摇杆 dx 分量横移。
        for cx in (928, 760):
            marker = gate(8, cx)
            marker["box"] = [cx-24, 225, 48, 93]
            self.observe(r, None, marker)
        self.assertEqual(r.swipe.call_count, 2)
        r.motion.walk.assert_not_called()
        self.observe(r, None, gate(8, 640))
        r.motion.walk.assert_called_once_with(r.context, 0, .3)
        self.assert_no_entry(r)

    def test_lost_frame_restarts_search_after_one_short_step_without_occlusion(self):
        r = self.navigation(15)
        self.observe(r, None, gate(8))
        self.observe(r, None)
        self.observe(r, None)
        self.assertEqual(r.motion.walk.call_count, 2)
        r.motion.walk.assert_called_with(r.context, 0, .3)
        r.swipe.assert_called_once()
        self.assert_no_entry(r)

    def test_near_frame_disappearing_after_walk_reverses_but_after_turn_does_not(self):
        r = self.navigation(15)
        large = gate(8)
        large["box"] = [586, 170, 108, 240]
        self.observe(r, None, large)
        self.observe(r, None)
        r.motion.walk.assert_called_with(r.context, 0, .25, dy=76)
        self.assertEqual(r.frame_backsteps, 1)
        large["box"][0] = 830
        self.observe(r, None, large)
        self.observe(r, None)
        r.motion.walk.assert_called_with(r.context, 0, .3)
        self.assertEqual(r.frame_backsteps, 1)
        self.assert_no_entry(r)

    def test_pink_rock_cracks_are_not_portals(self):
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        frame[140:340, 540:610] = (210, 70, 235)
        frame[210:260, 565:585] = (255, 233, 255)
        frame[230:240, 565:585] = 255
        self.assertFalse(red_portals(frame))
        frame[210:260, 565:585] = 255
        self.assertEqual(len(red_portals(frame)), 1)
