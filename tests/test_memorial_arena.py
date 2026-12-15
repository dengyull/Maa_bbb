"""只回放内存中的记忆战场画面，不连接游戏或输入设备。"""
from pathlib import Path
import re
import unittest

import jsonc
from maa.controller import CustomController
from maa.resource import Resource
from maa.tasker import Tasker
import numpy as np
from PIL import Image


ASSETS = Path(__file__).resolve().parents[1] / "assets"
BASE = ASSETS / "resource/base"
ARENA = "记忆战场-"
ZERO = ARENA + "挑战次数是否为0"
FIGHT = ARENA + "讨伐模式-第一只怪"
ACTIVE = ARENA + "可以减负"
DONE = [ARENA + f"第{n}只怪-减负完毕" for n in "一二三"]


class ArenaScreen(CustomController):
    def connect(self):
        return True

    def request_uuid(self):
        return "memorial-arena-replay"

    def screencap(self):
        return self.frame

    def get_features(self):
        return 0

    def click(self, x, y):
        self.clicks.append((x, y))
        if self.frames:
            self.frame = self.frames.pop(0)
            return True
        return False


class MemorialArenaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with (ASSETS / "tasks/周常/记忆战场.json").open(encoding="utf-8") as stream:
            cls.options = jsonc.load(stream)["option"]
        with Image.open(BASE / "image/周常/记忆战场/记忆战场-选中框.png") as icon:
            cls.border = np.asarray(icon.convert("RGB"))[:, :, ::-1]
        cls.resource = Resource()
        if not cls.resource.post_bundle(BASE).wait().succeeded:
            raise RuntimeError("加载基础资源失败")
        cls.screen = ArenaScreen()
        cls.screen.frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        if not cls.screen.post_connection().wait().succeeded:
            raise RuntimeError("初始化内存画面失败")
        cls.tasker = Tasker()
        if not cls.tasker.bind(cls.resource, cls.screen):
            raise RuntimeError("绑定内存控制器失败")

    def setUp(self):
        self.screen.frames = []
        self.screen.clicks = []

    def probe(self, *targets):
        # 只测试原生识别，禁止真实点击或进入出击分支。
        end = {"next": [], "action": "DoNothing", "pre_delay": 0, "post_delay": 0}
        probe = {name: end for name in (*targets, "未命中")}
        probe["回放"] = {**end, "next": [*targets, "未命中"]}
        job = self.tasker.post_task("回放", probe).wait()
        self.assertTrue(job.succeeded)
        return job.get().nodes[-1].name

    def select(self, index):
        self.screen.frame.fill(0)
        h, w = self.border.shape[:2]
        y = (90, 199, 308)[index]
        self.screen.frame[y:y+h, 20:20+w] = self.border

    def test_exhausted_notice_belongs_to_arena_card_only(self):
        exhausted = ARENA + "入口处发现次数已耗尽"
        entrance = ARENA + "点击进入进入记忆战场"
        steps = [n["name"] for n in self.resource.get_node_data(ARENA + "开始任务层")["next"]]
        self.assertLess(steps.index(exhausted), steps.index(entrance))
        self.assertLess(steps.index(entrance), steps.index("启动并进入游戏"))
        for notice_x in (300, 600):
            self.screen.frame.fill(0)
            for name, x, y in (("记忆战场入口", 300, 245), ("入口处次数耗尽", notice_x, 639)):
                with Image.open(BASE / f"image/周常/记忆战场/{name}.png") as icon:
                    w, h = icon.size
                    self.screen.frame[y:y+h, x:x+w] = np.asarray(icon.convert("RGB"))[:, :, ::-1]
            self.assertEqual(self.probe(exhausted, entrance), exhausted if notice_x == 300 else entrance)

    def test_button_tolerates_capture_drift_and_advances_only_selected_boss(self):
        for index, done in enumerate(DONE):
            with self.subTest(boss=index + 1):
                self.select(index)
                for bgr in ([255, 195, 0], [249, 196, 5]):
                    self.screen.frame[650:700, 840:991] = bgr
                    self.assertEqual(self.probe(*DONE, ACTIVE), ACTIVE)
                for gray in (156, 157):
                    self.screen.frame[650:700, 840:991] = gray
                    self.assertEqual(self.probe(ACTIVE, *DONE), done)

    def test_missing_selection_and_unrelated_pixels_do_not_finish_a_boss(self):
        self.screen.frame.fill(0)
        self.screen.frame[650:700, 840:991] = 156
        self.assertEqual(self.probe(*DONE), "未命中")
        self.select(0)
        for bgr in ([78, 78, 78], [0, 195, 255], [255, 255, 255]):
            self.screen.frame[650:700, 840:991] = bgr
            self.assertEqual(self.probe(*DONE, ACTIVE), "未命中")

    def test_full_sweep_skips_already_disabled_middle_boss(self):
        for i in range(3):
            self.select(i)
            for bgr in ([[253, 190, 2], 157] if i != 1 else [157]):
                self.screen.frame[650:700, 840:991] = bgr
                self.screen.frames.append(self.screen.frame.copy())
        self.screen.frame = self.screen.frames.pop(0)
        entry = ARENA + "已进入记忆战场"
        steps = [entry, ACTIVE, *DONE]
        steps += [ARENA + f"{action}第{n}只怪" for action in ("已选中", "点击选中") for n in "一二三"]
        patch = {name: {"pre_delay": 0, "post_delay": 0, "timeout": 500, "rate_limit": 0}
                 for name in steps}
        # 仅去掉入场检测与弹窗 OCR，让真实减负判定和选怪分支运行到第三只。
        patch[entry]["recognition"] = "DirectHit"
        patch[DONE[-1]]["next"] = []
        for overlay in ("开启通知处理", "高难挑战已开启处理", "确认减负"):
            patch[ARENA + overlay] = {"enabled": False}
        job = self.tasker.post_task(entry, patch).wait()
        self.assertTrue(job.succeeded)
        names = [n.name for n in job.get().nodes]
        self.assertEqual([n for n in names if n in DONE], DONE)
        self.assertEqual(names.count(ACTIVE), 2)
        self.assertEqual(len(self.screen.clicks), 4)
        for (x, y), (left, top, right, bottom) in zip(self.screen.clicks, [
                (840, 650, 991, 700), (58, 230, 252, 282),
                (65, 338, 241, 392), (840, 650, 991, 700)]):
            self.assertTrue(left <= x <= right and top <= y <= bottom, (x, y))

    def test_zero_counter_requires_label_and_returns_home(self):
        node = self.resource.get_node_data(ZERO)
        pattern = "|".join(node["recognition"]["param"]["expected"])
        for value in ("挑战次数：0/6", "剩余次数 0", "挑戰次數: 0/6"):
            self.assertRegex(value, pattern)
        for value in ("0/6", "挑战次数：10/10", "挑战次数：6/6", "挑战次数：01"):
            self.assertIsNone(re.search(pattern, value))
        steps = [n["name"] for n in node["next"]]
        self.assertIn("点击返回主菜单", steps)
        self.assertNotIn(FIGHT, steps)

    def test_switch_defaults_match_base_android_and_desktop_bundles(self):
        resource = Resource()
        for layer in ("base", "resource_win32", "resource_win32_jp", "resource_tw"):
            self.assertTrue(resource.post_bundle(ASSETS / "resource" / layer).wait().succeeded)
            for name, target in (("尝试打最后一层", FIGHT), ("是否检查挑战次数是否为0", ZERO)):
                with self.subTest(layer=layer, option=name):
                    switch = self.options[ARENA + name]
                    self.assertEqual(switch["default_case"], "No")
                    self.assertFalse(resource.get_node_data(target)["enabled"])
                    for choice in ("Yes", "No"):
                        case = next(c for c in switch["cases"] if c["name"] == choice)
                        self.assertTrue(resource.override_pipeline(case["pipeline_override"]))
                        self.assertEqual(resource.get_node_data(target)["enabled"], choice == "Yes")
