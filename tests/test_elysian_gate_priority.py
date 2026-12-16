"""回放乐土门前提示和同帧门标。仅模拟识别与输入，保留实际寻路和进门判断。"""

import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from agent.custom.action.ElysianRun import ElysianRun
from agent.custom.utils.ElysianPolicy import RunState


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
