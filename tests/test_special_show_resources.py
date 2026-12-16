"""回放「特别演出大作战」任务入口及桌面端资源，不连接游戏。"""

import json
import runpy
import sys
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import jsonc
import numpy as np
from maa.controller import CustomController
from maa.library import Library
from maa.resource import Resource
from maa.tasker import Tasker

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
TASK = "特别演出大作战"
ENTRY = "特别演出-开始任务层"
OCR = "特别演出-OCR"
ACTION = "SpecialShowDaily"
MODE = "特别演出-运行方式"


def load(path):
    with path.open(encoding="utf-8") as stream:
        return jsonc.load(stream)


class BlankScreen(CustomController):
    def connect(self):
        return True

    def request_uuid(self):
        return "special-show-entry-replay"

    def screencap(self):
        return np.zeros((720, 1280, 3), dtype=np.uint8)


class SpecialShowResourcesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.interface = load(ASSETS / "interface.json")
        cls.definition = load(ASSETS / "tasks/活动/进行中" / (TASK + ".json"))

    def test_only_one_desktop_task_and_no_automatic_start(self):
        tasks = [
            task
            for path in self.interface["import"]
            for task in load(ASSETS / path).get("task", [])
            if task["name"] == TASK
        ]
        self.assertEqual(len(tasks), 1)
        task = tasks[0]
        self.assertEqual(task["entry"], ENTRY)
        self.assertEqual(task["controller"], ["桌面端"])
        self.assertEqual(task["group"], ["活动"])
        self.assertEqual(task["option"], [MODE])
        self.assertIs(task["default_check"], False)
        for preset in self.interface["preset"]:
            self.assertFalse(any(t["name"] == TASK and t.get("enabled", True) for t in preset["task"]))

    def test_daily_presets_offer_event_once_before_exit(self):
        presets = {p["name"]: p["task"] for p in self.interface["preset"]}
        for name in ("日常-简化版", "日常-完整版"):
            with self.subTest(preset=name):
                names = [t["name"] for t in presets[name]]
                self.assertEqual(names.count(TASK), 1)
                self.assertEqual(names.index(TASK) + 1, names.index("退出/关闭游戏"))
                self.assertFalse(presets[name][names.index(TASK)]["enabled"])

    def test_run_mode_selector_defaults_to_daily(self):
        mode = self.definition["option"][MODE]
        self.assertEqual(mode["controller"], ["桌面端"])
        self.assertEqual(mode["type"], "select")
        self.assertEqual(mode["default_case"], "每日胜场")
        self.assertEqual([case["name"] for case in mode["cases"]], ["每日胜场", "通用接管"])

    def test_all_desktop_layers_keep_direct_entry_and_fullscreen_ocr(self):
        for bundle in self.interface["resource"]:
            if "桌面端" not in bundle["controller"]:
                self.assertNotIn("./resource/resource_win32", bundle["path"])
                continue
            with self.subTest(resource=bundle["name"]):
                resource = Resource()
                for layer in bundle["path"]:
                    self.assertTrue(resource.post_bundle(ASSETS / layer).wait().succeeded)
                entry = resource.get_node_data(ENTRY)
                self.assertEqual(entry["recognition"]["type"], "DirectHit")
                self.assertEqual(entry["action"]["type"], "Custom")
                self.assertEqual(entry["action"]["param"]["custom_action"], ACTION)
                self.assertEqual(entry["next"], [])
                bridge = resource.get_node_data("特别演出-舰桥")["recognition"]
                controls = resource.get_node_data("特别演出-舰桥出击与家园")["recognition"]
                self.assertEqual(bridge["type"], "Or")
                self.assertEqual(controls["type"], "And")
                self.assertEqual(
                    bridge["param"]["any_of"], ["返回主页后强制结束任务", "特别演出-舰桥出击与家园"]
                )
                self.assertEqual(controls["param"]["all_of"], ["点击主菜单处的出击", "点击进入家园"])
                recognition = resource.get_node_data(OCR)["recognition"]
                self.assertEqual(recognition["type"], "OCR")
                self.assertEqual(recognition["param"]["expected"], [".+"])
                self.assertEqual(recognition["param"]["roi"], [0, 0, 0, 0])
                self.assertFalse(recognition["param"]["only_rec"])

    def test_agent_binding_receives_the_entry_once(self):
        from agent.custom.action.SpecialShowDaily import SpecialShowDaily

        # 导入 maa.agent 会把整个进程切到服务端 DLL，导致本地 Resource 不可用。
        # 仅隔离初始化，在真实装饰器注册时截取实例，不启动服务。
        with patch.dict(sys.modules), patch.object(Library, "open"):
            from maa.agent.agent_server import AgentServer

            with (
                patch.object(AgentServer, "register_custom_action", return_value=True) as register,
                patch.object(AgentServer, "register_custom_recognition", return_value=True),
                redirect_stdout(StringIO()),
            ):
                runpy.run_path(str(ROOT / "agent/CustomFile.py"))
        actions = [c.kwargs["action"] for c in register.call_args_list if c.kwargs["name"] == ACTION]
        self.assertEqual(len(actions), 1)
        self.assertIsInstance(actions[0], SpecialShowDaily)
        resource = Resource()
        self.assertTrue(resource.post_bundle(ASSETS / "resource/base").wait().succeeded)
        self.assertNotIn(ENTRY, resource.node_list)
        self.assertTrue(resource.post_bundle(ASSETS / "resource/resource_win32").wait().succeeded)
        self.assertTrue(resource.register_custom_action(ACTION, actions[0]))
        screen = BlankScreen()
        self.assertTrue(screen.post_connection().wait().succeeded)
        tasker = Tasker()
        self.assertTrue(tasker.bind(resource, screen))
        overrides = {
            case["name"]: case["pipeline_override"] for case in self.definition["option"][MODE]["cases"]
        }
        # 直接运行入口和从下拉框切换后，都应由相同的 Maa 动作接收参数。
        for name, params in ((None, {}), ("通用接管", {"mode": "assist"}), ("每日胜场", {"mode": "daily"})):
            with self.subTest(mode=name), patch.object(actions[0], "run", return_value=True) as run:
                job = tasker.post_task(ENTRY, overrides[name] if name else {}).wait()
                self.assertTrue(job.succeeded)
                run.assert_called_once()
                argv = run.call_args.args[1]
                self.assertEqual(argv.node_name, ENTRY)
                self.assertEqual(argv.custom_action_name, ACTION)
                self.assertEqual(json.loads(argv.custom_action_param), params)
