"""检查一槌定暴富的桌面端入口及动作绑定，不连接游戏。"""

import runpy
import sys
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import jsonc
from maa.library import Library
from maa.resource import Resource


ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
TASK = "一槌定暴富"
ENTRY = TASK + "-开始任务层"
ACTION = "AuctionDaily"


def load(path):
    with (ASSETS / path).open(encoding="utf-8") as stream:
        return jsonc.load(stream)


class AuctionResourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.interface = load("interface.json")

    def test_single_manual_task_is_opt_in_on_cn_desktop(self):
        tasks = [
            task
            for path in self.interface["import"]
            for task in load(path).get("task", [])
            if task["name"] == TASK
        ]
        self.assertEqual(len(tasks), 1)
        task = tasks[0]
        self.assertEqual(task["controller"], ["桌面端"])
        self.assertEqual(task["resource"], ["键鼠操作", "纯键盘操作"])
        resources = {r["name"] for r in self.interface["resource"] if "桌面端" in r["controller"]}
        self.assertTrue(set(task["resource"]) <= resources)
        self.assertEqual(task["group"], ["活动"])
        self.assertEqual(task["entry"], ENTRY)
        self.assertIs(task["default_check"], False)

    def test_daily_presets_run_auction_once_before_show_and_exit(self):
        daily = {"日常-简化版", "日常-完整版"}
        presets = {p["name"]: p["task"] for p in self.interface["preset"]}
        self.assertTrue(daily <= presets.keys())
        for name, tasks in presets.items():
            with self.subTest(preset=name):
                names = [t["name"] for t in tasks]
                if name not in daily:
                    self.assertNotIn(TASK, names)
                    continue
                self.assertEqual(names.count(TASK), 1)
                self.assertEqual(names[-4:], ["领取邮箱奖励", TASK, "特别演出大作战", "退出/关闭游戏"])
                self.assertIs(tasks[names.index(TASK)]["enabled"], True)

    def test_only_desktop_bundles_offer_auction_nodes(self):
        for bundle in self.interface["resource"]:
            with self.subTest(resource=bundle["name"]):
                resource = Resource()
                for path in bundle["path"]:
                    self.assertTrue(resource.post_bundle(ASSETS / path).wait().succeeded)
                if "桌面端" not in bundle["controller"]:
                    self.assertFalse(any(name.startswith(TASK + "-") for name in resource.node_list))
                    continue
                entry = resource.get_node_data(ENTRY)
                self.assertEqual(entry["recognition"]["type"], "DirectHit")
                self.assertEqual(entry["action"]["type"], "Custom")
                self.assertEqual(entry["action"]["param"]["custom_action"], ACTION)
                self.assertEqual(entry["next"], [])
                ocr = resource.get_node_data(TASK + "-OCR")["recognition"]
                self.assertEqual(ocr["type"], "OCR")
                self.assertEqual(ocr["param"]["expected"], [".+"])
                self.assertEqual(ocr["param"]["roi"], [0, 0, 0, 0])
                self.assertFalse(ocr["param"]["only_rec"])
                bridge = resource.get_node_data(TASK + "-舰桥")
                self.assertEqual(bridge["recognition"]["param"]["any_of"], ["成功进入游戏主菜单"])
                self.assertEqual(bridge["action"]["type"], "DoNothing")

    def test_custom_action_registered_once(self):
        from agent.custom.action.AuctionDaily import AuctionDaily

        # 仅捕获装饰器注册的实例，不启动 AgentServer 或切换 Maa 的本地 DLL。
        with patch.dict(sys.modules), patch.object(Library, "open"):
            from maa.agent.agent_server import AgentServer

            with (
                patch.object(AgentServer, "register_custom_action", return_value=True) as register,
                patch.object(AgentServer, "register_custom_recognition", return_value=True),
                redirect_stdout(StringIO()),
            ):
                runpy.run_path(str(ROOT / "agent/CustomFile.py"))
        actions = [call.kwargs["action"] for call in register.call_args_list if call.kwargs["name"] == ACTION]
        self.assertEqual(len(actions), 1)
        self.assertIsInstance(actions[0], AuctionDaily)
