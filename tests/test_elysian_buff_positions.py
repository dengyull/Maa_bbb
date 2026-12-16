"""战前增益仅依据列表位置，不使用每周的增益描述。"""
from pathlib import Path
import unittest
from unittest.mock import Mock, call

import jsonc
import numpy as np
from maa.resource import Resource

from agent.custom.action.ElysianBuffSync import ElysianBuffSync, LAST_TWO_TARGETS
from agent.custom.action.ElysianIntegration import ElysianConfigure, setting

ASSETS = Path(__file__).resolve().parents[1] / "assets"


class BuffPositionTests(unittest.TestCase):
    def test_bottom_marker_standalone_integrated_and_legacy_bundle(self):
        marker = "往世乐土-增益选择-已滑动至最下方"
        for desktop in (False, True):
            with self.subTest(desktop=desktop):
                resource = Resource()
                self.assertTrue(resource.post_bundle(ASSETS / "resource/base").wait().succeeded)
                if desktop:
                    self.assertTrue(resource.post_bundle(ASSETS / "resource/resource_win32").wait().succeeded)
                standalone = resource.get_node_data(marker)["recognition"]
                self.assertEqual(standalone["type"], "ColorMatch")
                params = standalone["param"]
                self.assertEqual(params["roi"], [1230, 509, 12, 20])
                self.assertTrue(params["connected"])
                self.assertEqual(params["count"], 12)  # 1280×720 底栏实测只有 16 个连续像素
                self.assertTrue(resource.override_pipeline({"乐土关内-角色配置": {"enabled": True}}))
                self.assertTrue(ElysianConfigure().run(resource, None))
                self.assertEqual(resource.get_node_data(marker)["recognition"], standalone)
                self.assertTrue(resource.override_pipeline({
                    marker: {"recognition": {"type": "ColorMatch", "param": {"count": 30}}}}))
                self.assertTrue(ElysianConfigure().run(resource, None))
                self.assertEqual(resource.get_node_data(marker)["recognition"], standalone)

    def test_default_mode_and_legacy_cases(self):
        options = jsonc.loads((ASSETS / "tasks/周常/往世乐土.json").read_text(encoding="utf-8"))["option"]
        mode = options["往世乐土-战前增益选择"]
        self.assertEqual(mode["default_case"], "仅最后两条")
        self.assertEqual(list(LAST_TWO_TARGETS), [False] * 5 + [True, True])
        resource = Resource()
        self.assertTrue(resource.post_bundle(ASSETS / "resource/base").wait().succeeded)
        cases = {case["name"]: case for case in mode["cases"]}
        for name, enabled, tail in (("仅最后两条", True, True), ("Yes", True, False), ("No", False, False)):
            with self.subTest(case=name):
                self.assertTrue(resource.override_pipeline(cases[name]["pipeline_override"]))
                self.assertEqual(setting(resource, "乐土战前-同步配置"), {"enabled": enabled, "last_two": tail})

    def scene(self, values):
        # 01:45:24、01:45:27 实测负荷中心。到底后第 1 条只有勾选框下半部可见。
        bottom = [(5, 181), (5, 241), (10, 303), (10, 364), (15, 425), (15, 486)]
        above = [(0, 175), (5, 236), (5, 297), (10, 359), (10, 420), (15, 481)]
        action = ElysianBuffSync()
        action.logger = action.wait = Mock()
        action.bottom = False
        action.cost_rows = lambda frame: bottom if action.bottom else above

        def scroll(x, start, end):
            action.bottom = start > end

        def capture():
            frame = np.zeros((720, 1280, 3), dtype=np.uint8)
            frame[140:142, 1173:1201] = frame[201:203, 1173:1201] = (25, 34, 45)
            if values[0]:
                frame[126:130, 1181:1187] = (128, 210, 250)
            return frame

        def index(y):
            return round((y - (120 if action.bottom else 175)) / 61)

        def hit(name, frame, override=None):
            if name.endswith("已滑动至最下方"):
                return action.bottom
            self.assertEqual(name, "乐土战前-勾选检测")
            roi = override[name]["recognition"]["param"]["roi"]
            return values[index(roi[1] + roi[3] / 2)]

        def click(point, hold=0):
            i = index(point[1])
            if i >= 5:
                self.assertFalse(any(values[:5]))
            self.assertEqual(action.bottom, i != 0)
            values[i] = not values[i]

        action.scroll_list = Mock(side_effect=scroll)
        action.capture = capture
        action.hit = hit
        action.click = Mock(side_effect=click)
        return action

    def test_bottom_alone_handles_empty_visible_old_and_already_correct_choices(self):
        for values in ([False] * 7, [False, True, True, True, True, False, False], list(LAST_TWO_TARGETS)):
            with self.subTest(initial=values.copy()):
                action = self.scene(values)
                expected = sum(a != b for a, b in zip(values, LAST_TWO_TARGETS))
                self.assertEqual(tuple(action.sync_last_two()), LAST_TWO_TARGETS)
                self.assertEqual(action.click.call_count, expected)
                action.scroll_list.assert_called_once_with(600, 403, 163)

    def test_clipped_old_first_choice_is_cleared_before_selecting_last_two(self):
        values = [True, False, True, True, True, False, False]
        action = self.scene(values)
        self.assertEqual(tuple(action.sync_last_two()), LAST_TWO_TARGETS)
        self.assertEqual(tuple(values), LAST_TWO_TARGETS)
        self.assertEqual(action.scroll_list.call_args_list,
                         [call(600, 403, 163), call(600, 350, 410), call(600, 403, 163)])
        self.assertEqual([c.args[0][1] for c in action.click.call_args_list], [242, 303, 364, 175, 425, 486])

    def test_blank_first_checkbox_requires_a_full_row_check(self):
        action = self.scene(list(LAST_TWO_TARGETS))
        action.capture = lambda: np.zeros((720, 1280, 3), dtype=np.uint8)
        self.assertEqual(tuple(action.sync_last_two()), LAST_TWO_TARGETS)
        self.assertIn(call(600, 350, 410), action.scroll_list.call_args_list)
        action.click.assert_not_called()

    def test_unconfirmed_selection_blocks_entry(self):
        action = self.scene([False] * 7)
        action.set_row = Mock(return_value=False)
        with self.assertRaises(RuntimeError):
            action.sync_last_two()
        action.set_row.return_value = True
        with self.assertRaisesRegex(RuntimeError, "仅最后两条"):
            action.sync_last_two()

    def test_uncertain_bottom_never_clicks(self):
        action = self.scene([False] * 7)
        action.hit = Mock(return_value=False)
        with self.assertRaisesRegex(RuntimeError, "未到底部"):
            action.bottom_positions(action.capture())
        action.click.assert_not_called()
        for rows in ([(5, 181), (10, 303), (10, 364), (15, 425)],
                     [(5, 181), (10, 303), (10, 364), (15, 486)],
                     [(5, 181), (5, 303), (10, 364), (15, 425), (15, 486)]):
            with self.subTest(rows=rows):
                action = self.scene([False] * 7)
                action.cost_rows = Mock(return_value=rows)
                with self.assertRaises(RuntimeError):
                    action.sync_last_two()
                action.click.assert_not_called()

    def test_bottom_uses_grid_even_with_one_missing_number(self):
        action = ElysianBuffSync()
        action.hit = Mock(return_value=True)
        action.cost_rows = Mock(return_value=[(5, 181), (5, 242), (10, 364), (15, 425), (15, 486)])
        self.assertEqual([action.row_y(i, None) for i in (5, 6)], [425, 486])
        self.assertEqual(action.bottom_positions(None)[-2:], [425, 486])
