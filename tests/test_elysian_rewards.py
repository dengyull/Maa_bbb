"""用 Maa 内存控制器回放周常领奖切页，不连接游戏。"""
from pathlib import Path
import unittest

from maa.controller import CustomController
from maa.resource import Resource
from maa.tasker import Tasker
import numpy as np
from PIL import Image


ROOT = Path(__file__).resolve().parents[1] / "assets/resource"
PREFIX = "往世乐土-打完领奖-"
LOBBY = PREFIX + "按住alt"
HOLD = PREFIX + "按住alt后点击进入-按住"
CLICK = PREFIX + "按住alt后点击进入-点击"
RELEASE = PREFIX + "重置鼠标状态"
ENTERED = PREFIX + "已进入领奖入口"
CLAIMED = PREFIX + "没有可领取奖励"


def screen_with(*icons):
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    for icon, x, y in icons:
        with Image.open(ROOT / "base/image/周常/往世乐土/领奖" / (icon + ".png")) as image:
            frame[y:y+image.height, x:x+image.width] = np.asarray(image.convert("RGB"))[:, :, ::-1]
    return frame


class RewardScreen(CustomController):
    def connect(self):
        return True

    def request_uuid(self):
        return "elysian-rewards-replay"

    def get_features(self):
        return 0

    def screencap(self):
        if self.remaining == 0:
            return self.rewards
        if self.remaining > 0:
            self.remaining -= 1
        return self.lobby

    def click(self, x, y):
        self.events.append("click")
        self.remaining = self.stale_frames
        return self.click_ok

    def key_down(self, keycode):
        self.events.append(("down", keycode))
        return True

    def key_up(self, keycode):
        self.events.append(("up", keycode))
        return True


class WeeklyRewardTests(unittest.TestCase):
    def test_keyboard_returns_via_arrow_instead_of_escape(self):
        resource = Resource()
        for name in ("base", "resource_win32", "resource_win32_jp"):
            self.assertTrue(resource.post_bundle(ROOT / name).wait().succeeded)
        back = resource.get_node_data(PREFIX + "领完奖点返回")
        self.assertEqual(back["recognition"]["type"], "TemplateMatch")
        self.assertEqual(back["action"]["type"], "Click")
        self.assertEqual(back["action"]["param"]["target"], [33, 20, 12, 18])

    def replay(self, keyboard, stale_frames=0, click_ok=True):
        resource = Resource()
        packs = ["base", "resource_win32"]
        if keyboard:
            packs.append("resource_win32_jp")
        for name in packs:
            self.assertTrue(resource.post_bundle(ROOT / name).wait().succeeded)
        screen = RewardScreen()
        screen.lobby = screen_with(("周常领奖入口", 1187, 41))
        screen.rewards = screen_with(("已进入界面", 504, 80), ("已领取奖励", 997, 670))
        screen.events = []
        screen.remaining = -1
        screen.stale_frames = stale_frames
        screen.click_ok = click_ok
        self.assertTrue(screen.post_connection().wait().succeeded)
        tasker = Tasker()
        self.assertTrue(tasker.bind(resource, screen))
        # 只缩短等待、关闭无关的上限弹窗 OCR，并在识别已领完后结束回放。
        patch = {name: {"pre_delay": 0, "post_delay": 0, "timeout": 500, "rate_limit": 10}
                 for name in (LOBBY, HOLD, CLICK, RELEASE, ENTERED, CLAIMED)}
        patch[PREFIX + "乐土币刷满了"] = {"enabled": False}
        patch[CLAIMED].update(action="DoNothing", next=[])
        job = tasker.post_task(LOBBY, patch).wait()
        self.assertTrue(job.succeeded)
        self.assertEqual(job.get().nodes[-1].name, CLAIMED)
        return screen.events

    def test_keyboard_never_sends_alt(self):
        for stale in (0, 1):
            with self.subTest(stale=stale):
                self.assertEqual(self.replay(True, stale), ["click"])

    def test_mouse_releases_alt_even_if_lobby_disappears_after_press(self):
        down, up = ("down", 164), ("up", 164)
        self.assertEqual(self.replay(False), [down, "click", up])
        # 01:21:13 的实录中已点击入口，下一帧仍是大厅，再下一帧已进入领奖页。
        self.assertEqual(self.replay(False, 1), [down, "click", up, down, up])

    def test_mouse_releases_alt_after_failed_click(self):
        self.assertEqual(self.replay(False, click_ok=False), [("down", 164), "click", ("up", 164)])
