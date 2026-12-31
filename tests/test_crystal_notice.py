"""每日水晶以本轮首个可信的舰桥读数为准，跨任务和弹窗往返保持不变。"""
import json
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, call

import jsonc
from maa.define import OCRResult, Rect
from maa.resource import Resource
import numpy as np

from agent.custom.action.Notice import Notice


ASSETS = Path(__file__).resolve().parents[1] / "assets"
LOGIN = "登录方式选择接口"
BRIDGE = "成功进入游戏主菜单"


class CrystalNoticeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.resource = Resource()
        assert cls.resource.post_bundle(ASSETS / "resource/base").wait().succeeded

    def setUp(self):
        self.notice = Notice()
        self.action("reset_crystal")

    def action(self, name, text="", *, score=.999, home=True, raw=None):
        # 每项任务使用独立 Context，真实 Maa Resource 在任务之间复用。
        ctx = Mock()
        ctx.tasker.resource = self.resource
        ctx.get_node_object = self.resource.get_node_object
        result = OCRResult(Rect(1100, 21, 119, 31), score, text)
        ctx.run_recognition.side_effect = [NS(hit=home), NS(hit=True, best_result=result)]
        arg = NS(custom_action_param=json.dumps({"action": name}), reco_detail=NS(raw_image=raw))
        self.assertTrue(self.notice.run(ctx, arg).success)
        return ctx

    def start(self):
        return self.resource.get_node_object("资源变量").focus["start_crystal"]

    def test_monthly_and_daily_gains_survive_repeated_bridge_visits(self):
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        first = self.action("set_crystal", "19810", raw=frame)
        first.tasker.controller.post_screencap.assert_not_called()
        self.assertEqual(first.run_recognition.call_args_list, [
            call(BRIDGE, frame), call("识别水晶", frame)])
        for value in ("19870", "19910"):
            revisit = self.action("set_crystal", value)
            revisit.tasker.controller.post_screencap.assert_not_called()
            revisit.run_recognition.assert_not_called()
            self.assertEqual(self.start(), "19810")
        end = self.action("show_crystal", "19910")
        message = end.override_pipeline.call_args.args[0]["custom通知"]["focus"]
        self.assertEqual(message["Node.Recognition.Succeeded"],
                         "初始水晶: 19810, 结束水晶: 19910, 收益: 100")
        self.assertEqual(self.start(), "")
        self.action("show_crystal", "19910").run_task.assert_not_called()

    def test_new_login_forgets_aborted_run(self):
        self.action("set_crystal", "110")
        self.action("reset_crystal")
        self.assertEqual(self.start(), "")
        self.action("set_crystal", "280")
        self.assertEqual(self.start(), "280")

    def test_only_trusted_bridge_readings_can_start_or_end_a_run(self):
        for kwargs in (dict(text="800", home=False), dict(text="19O10"),
                       dict(text="100", score=.7), dict(text="")):
            with self.subTest(**kwargs):
                self.action("set_crystal", **kwargs)
                self.assertEqual(self.start(), "")
                self.action("set_crystal", "19810")
                self.assertEqual(self.start(), "19810")
                self.action("show_crystal", **kwargs).run_task.assert_not_called()
                self.assertEqual(self.start(), "")

    def test_login_resets_before_qr_and_fast_start_options(self):
        gui = jsonc.loads((ASSETS / "tasks/游戏启动.json").read_text(encoding="utf8"))
        self.assertEqual(gui["task"][0]["entry"], LOGIN)
        node = self.resource.get_node_data(LOGIN)
        self.assertEqual(node["action"]["param"]["custom_action"], "Notice")
        self.assertEqual(node["action"]["param"]["custom_action_param"],
                         {"action": "reset_crystal"})
        route, = node["next"]
        target = route["name"]
        self.assertEqual(self.resource.get_node_data(target)["next"][0]["name"], "启动并进入游戏")
        for name in ("登录打开二维码", "不自行启动游戏"):
            for case in gui["option"][name]["cases"]:
                override = case["pipeline_override"]
                self.assertNotIn(LOGIN, override)
                self.assertIn(target, override)
