"""战前增益仅依据列表位置，不使用每周的增益描述。"""
from pathlib import Path
import unittest
from unittest.mock import Mock

import jsonc
from maa.resource import Resource

from agent.custom.action.ElysianBuffSync import ElysianBuffSync, LAST_TWO_TARGETS
from agent.custom.action.ElysianIntegration import setting

ASSETS = Path(__file__).resolve().parents[1] / "assets"


class BuffPositionTests(unittest.TestCase):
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

    def test_old_choices_cleared_before_selecting_last_two(self):
        for initial in ([True, False, True, True, True, False, False], [False] * 7, list(LAST_TWO_TARGETS)):
            with self.subTest(initial=initial):
                action = ElysianBuffSync()
                values = list(initial)
                action.edge = Mock()
                action.logger = Mock()
                action.row_state = lambda index: (values[index], (1186, index))
                action.confirm = lambda index, wanted: values[index] == wanted

                def click(point, hold=0):
                    index = point[1]
                    if index >= 5:
                        self.assertFalse(any(values[:5]))
                    values[index] = not values[index]

                action.click = click
                self.assertEqual(tuple(action.sync_last_two()), LAST_TWO_TARGETS)
                self.assertEqual([call.args[0] for call in action.edge.call_args_list], [True, False] * 2)

    def test_unconfirmed_selection_blocks_entry(self):
        action = ElysianBuffSync()
        action.edge = Mock()
        action.set_row = Mock(return_value=False)
        with self.assertRaises(RuntimeError):
            action.sync_last_two()
        action.set_row.return_value = True
        action.row_state = Mock(return_value=(True, (1186, 0)))
        with self.assertRaises(RuntimeError):
            action.sync_last_two()

    def test_bottom_uses_grid_even_with_one_missing_number(self):
        action = ElysianBuffSync()
        action.hit = Mock(return_value=True)
        action.cost_rows = Mock(return_value=[(5, 181), (5, 242), (10, 364), (15, 425), (15, 486)])
        self.assertEqual([action.row_y(i, None) for i in (5, 6)], [425, 486])
