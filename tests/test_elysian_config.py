"""用实际任务选项和 Maa 资源回放刻印优先级设置，不需要游戏。"""
from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import Mock

import jsonc
from maa.resource import Resource

from agent.custom.action.ElysianIntegration import ElysianConfigure, parse_signet_priority, read_settings


ASSETS = Path(__file__).resolve().parents[1] / "assets"
PRIORITY = "往世乐土-刻印名称优先级"
CONFIG = "乐土关内-刻印名称配置"


class SignetPriorityTests(unittest.TestCase):
    def test_old_resources_and_empty_input_keep_existing_strategy(self):
        ctx = Mock()
        ctx.get_node_data.return_value = None
        self.assertEqual(read_settings(ctx)["signet_priority"], [])
        for value in ("", " | ｜ ； ", "{刻印名称列表}"):
            self.assertEqual(parse_signet_priority(value), [])

    def test_order_and_punctuation_in_titles(self):
        value = " 初见｜浮生茫茫，百态皆苦 | 初见；剑锋·剑冢;浮生茫茫,百态皆苦\r\n剑锋剑冢|黄金的咏叹"
        self.assertEqual(parse_signet_priority(value),
                         ["初见", "浮生茫茫，百态皆苦", "剑锋·剑冢", "黄金的咏叹"])

    def test_invalid_names_are_not_broad_matches(self):
        for raw in ("初见|冰", "「月」", ".*", 123, ["初念"]):
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, "刻印名称"):
                parse_signet_priority(raw)

    def test_real_ui_overrides_reach_stage_on_both_controllers(self):
        task = jsonc.loads((ASSETS / "tasks/周常/往世乐土.json").read_text(encoding="utf-8"))
        options = task["option"]
        self.assertIn(PRIORITY, task["task"][0]["option"])
        field = options[PRIORITY]
        entry, = field["inputs"]
        self.assertEqual(entry["default"], "")
        self.assertEqual(entry["pipeline_type"], "string")
        for controller, shop, buy in (
            ("桌面端", "往世乐土-商店处理策略", "乐土商店处理-正常购买"),
            ("安卓端", "往世乐土-商店处理策略-安卓", "自动购买"),
        ):
            with self.subTest(controller=controller):
                self.assertIn(controller, field["controller"])
                resource = Resource()
                self.assertTrue(resource.post_bundle(ASSETS / "resource/base").wait().status.succeeded)
                if controller == "桌面端":
                    self.assertTrue(resource.post_bundle(ASSETS / "resource/resource_win32").wait().status.succeeded)
                self.assertEqual(read_settings(resource)["signet_priority"], [])
                for key, value in (("往世乐土-关内角色", "真我·人之律者"),
                                   ("往世乐土-关内流派", "往世乐土-深层序列-真我·人之律者-初见+初念"),
                                   (shop, buy), ("往世乐土-禁用刻印", "鏖灭")):
                    case = next(c for c in options[key]["cases"] if c["name"] == value)
                    self.assertTrue(resource.override_pipeline(case["pipeline_override"]))
                self.assertTrue(resource.override_pipeline(field["pipeline_override"]))
                self.assertEqual(read_settings(resource)["signet_priority"], [])
                patch = deepcopy(field["pipeline_override"])
                params = patch[CONFIG]["action"]["param"]["custom_action_param"]
                self.assertEqual(params["signet_priority"], "{" + entry["name"] + "}")
                params["signet_priority"] = "初念|初见|商店|鏖灭|空梦|商店"
                self.assertTrue(resource.override_pipeline(patch))
                self.assertTrue(ElysianConfigure().run(resource, None))
                stage = resource.get_node_data("乐土关内-接管")["action"]["param"]["custom_action_param"]
                self.assertEqual(stage["signet_priority"], ["初念", "初见", "商店", "鏖灭", "空梦"])
                self.assertEqual(stage["disabled_families"], ["鏖灭"])
                self.assertTrue(stage["shop_enabled"])
                entry_node = resource.get_node_data("往世乐土-开始任务层")
                self.assertEqual([item["name"] for item in entry_node["next"]], ["往世乐土-入口分流"])
                routes = resource.get_node_data("往世乐土-入口分流")
                self.assertEqual(routes["next"][0]["name"], "乐土关内-接管")
                self.assertIn("往世乐土-总任务层", [item["name"] for item in routes["next"]])
                only = next(c for c in options["往世乐土-接管方式"]["cases"]
                            if c["name"] == "仅接管当前局")
                self.assertTrue(resource.override_pipeline(only["pipeline_override"]))
                self.assertTrue(ElysianConfigure().run(resource, None))
                strict = resource.get_node_data("往世乐土-入口分流")
                self.assertEqual([item["name"] for item in strict["next"]],
                                 ["乐土关内-接管", "往世乐土-有未完成的进度-直接结算"])
                self.assertEqual(strict["on_error"][0]["name"], "乐土关内-失败停止")
                self.assertEqual(strict["timeout"], 30000)
