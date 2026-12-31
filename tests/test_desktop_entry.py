"""使用 Maa 内存控制器回放桌面端标题页和舰桥，不连接游戏。"""
from pathlib import Path
import unittest

from maa.controller import CustomController
from maa.resource import Resource
from maa.tasker import Tasker
import numpy as np
from PIL import Image


ROOT = Path(__file__).resolve().parents[1] / "assets/resource"
TITLE = "点击任意位置进入游戏"
BRIDGE = "成功进入游戏主菜单"
ICON = "主页UI/休伯利安主界面.png"
ATTACK = "通用/主页的出击.png"
HOME = "主页UI/家园.png"


class ReplayScreen(CustomController):
    def connect(self):
        return True

    def request_uuid(self):
        return "desktop-entry-replay"

    def screencap(self):
        return self.frame

    def stamp(self, path, x, y):
        with Image.open(ROOT / "base/image" / path) as image:
            bgr = np.asarray(image.convert("RGB"))[:, :, ::-1]
        h, w = bgr.shape[:2]
        self.frame[y:y+h, x:x+w] = bgr

    def touch_down(self, contact, x, y, pressure):
        self.events.append(("down", contact, x, y))
        return True

    def touch_up(self, contact):
        self.events.append(("up", contact))
        self.presses_left -= 1
        if self.presses_left <= 0:
            self.frame.fill(0)
            self.stamp(ICON, 955, 350)
        return True


class DesktopEntryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.resource = Resource()
        for layer in ("base", "resource_win32", "resource_win32_jp"):
            assert cls.resource.post_bundle(ROOT / layer).wait().succeeded
        cls.screen = ReplayScreen()
        cls.screen.frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        assert cls.screen.post_connection().wait().succeeded
        cls.tasker = Tasker()
        assert cls.tasker.bind(cls.resource, cls.screen)

    def setUp(self):
        self.screen.frame.fill(0)
        self.screen.events = []
        self.screen.presses_left = 1

    def test_desktop_layers_keep_notice_and_recheck_before_retry(self):
        resource = Resource()
        self.assertTrue(resource.post_bundle(ROOT / "base").wait().succeeded)
        self.assertEqual(resource.get_node_data(TITLE)["action"]["type"], "Click")
        for layer in ("resource_win32", "resource_win32_jp"):
            with self.subTest(layer=layer):
                self.assertTrue(resource.post_bundle(ROOT / layer).wait().succeeded)
                node = resource.get_node_data(TITLE)
                self.assertEqual(node["action"]["type"], "LongPress")
                self.assertEqual(node["action"]["param"]["duration"], 120)
                self.assertEqual(node["repeat"], 1)
                self.assertGreaterEqual(node["post_delay"], 1000)
                chain = resource.get_node_data("启动并进入游戏")["next"]
                self.assertTrue(any(n["name"] == TITLE and n["jump_back"] for n in chain))
                notice = resource.get_node_data(BRIDGE)["action"]["param"]
                self.assertEqual(notice["custom_action"], "Notice")
                self.assertEqual(notice["custom_action_param"]["action"], "set_crystal")

    def test_startup_overrides_keep_ad_guard_before_bridge(self):
        for pack in ("resource_bilibili", "resource_win32", "resource_tw"):
            with self.subTest(pack=pack):
                resource = Resource()
                for layer in ("base", pack):
                    self.assertTrue(resource.post_bundle(ROOT / layer).wait().succeeded)
                chain = resource.get_node_data("启动并进入游戏")["next"]
                names = [item["name"] for item in chain]
                i = names.index(BRIDGE)
                self.assertEqual(names[i-2:i], ["舰桥-关闭活动广告", "舰桥-等待活动广告消失"])
                wait = resource.get_node_data("舰桥-等待活动广告消失")["next"]
                self.assertEqual(wait[0]["name"], "舰桥-关闭活动广告")
                self.assertTrue(wait[0]["jump_back"])

    def test_title_requires_entry_prompt_in_logged_region(self):
        params = self.resource.get_node_data(TITLE)["recognition"]["param"]
        x, y, w, h = params["roi"]
        # 标题页的文字框为 [537, 536, 165, 22]。
        self.assertTrue(x <= 537 and y <= 536 and x+w >= 702 and y+h >= 558)
        pattern = "|".join(params["expected"])
        for text in ("点击任意处进入游戏", "點擊任意處進入遊戲", "任意位置进入游戏"):
            self.assertRegex(text, pattern)
        for text in ("任意", "点击任意处关闭", "任意位置继续", "进入游戏", "真的要退出游戏吗"):
            self.assertNotRegex(text, pattern)

    def replay(self):
        # 本地无需 OCR 模型。用已随仓库提供的图案代替入口文字，保留真实按压和跳回。
        end = {"pre_delay": 0, "post_delay": 0, "next": [], "action": "DoNothing"}
        probe = {
            "入口回放": {**end, "next": [BRIDGE, "[JumpBack]" + TITLE, "未命中"]},
            TITLE: {"recognition": "TemplateMatch", "template": [ATTACK],
                    "roi": [430, 480, 420, 120], "post_delay": 0, "max_hit": 4},
            BRIDGE: end, "未命中": end,
        }
        job = self.tasker.post_task("入口回放", probe).wait()
        self.assertTrue(job.succeeded)
        return job.get().nodes[-1].name

    def test_retry_on_still_visible_prompt_only(self):
        for count in (1, 3):
            with self.subTest(presses=count):
                self.screen.events.clear()
                self.screen.presses_left = count
                self.screen.frame.fill(0)
                self.screen.stamp(ATTACK, 540, 510)
                self.assertEqual(self.replay(), BRIDGE)
                self.assertEqual(self.screen.events, [("down", 0, 640, 360), ("up", 0)] * count)

    def test_darkened_bridge_behind_overlay_is_not_home(self):
        self.screen.stamp(ATTACK, 1100, 330)
        self.screen.stamp(HOME, 1000, 635)
        self.screen.stamp(ICON, 955, 350)
        self.screen.frame //= 3
        self.assertEqual(self.replay(), "未命中")
        self.assertFalse(self.screen.events)

    def test_bridge_fallback_requires_both_controls_without_clicking(self):
        self.assertEqual(self.replay(), "未命中")
        self.screen.stamp(ATTACK, 1100, 330)
        self.assertEqual(self.replay(), "未命中")
        self.screen.stamp(HOME, 1000, 635)
        self.assertEqual(self.replay(), BRIDGE)
        self.screen.frame[:600] = 0
        self.assertEqual(self.replay(), "未命中")
        self.assertFalse(self.screen.events)
