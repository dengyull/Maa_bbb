"""回放万象虚境的减负流程。画面、点击均在内存中，不连接游戏。"""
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
U = "万象虚境-"
TICKET = U + "是否消耗时序通行证"
SWITCH = TICKET + "-状态切换点击"
ZERO = U + "检查虚境挑战书是否为0"
POSITIVE = U + "有可用挑战书"
SELECT = U + "选择挑战次数"
READY = U + "减负流程-可减负"
GRAY = U + "减负流程-不可减负"
SUBMIT = U + "点击减负"
EXIT = U + "减负次数不足退出"
REWARD = U + "确认虚空秘藏奖励"
ADJUST = "挑战次数＞剩余挑战机会时逐渐减1直到够减负"


class MirageScreen(CustomController):
    def connect(self):
        return True

    def request_uuid(self):
        return "universal-mirage-replay"

    def get_features(self):
        return 0

    def screencap(self):
        return self.frame

    def click(self, x, y):
        self.clicks.append((x, y))
        if self.frames:
            self.frame = self.frames.pop(0)
        return True


class UniversalMirageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with (ASSETS / "tasks/周常/万象虚境.json").open(encoding="utf-8") as stream:
            cls.options = jsonc.load(stream)["option"]
        cls.resource = Resource()
        for pack in ("base", "resource_win32"):
            if not cls.resource.post_bundle(ASSETS / "resource" / pack).wait().succeeded:
                raise RuntimeError(f"无法加载 {pack}")
        cls.screen = MirageScreen()
        cls.screen.frame = np.zeros((720, 1280, 3), np.uint8)
        if not cls.screen.post_connection().wait().succeeded:
            raise RuntimeError("无法初始化万象虚境回放")
        cls.tasker = Tasker()
        if not cls.tasker.bind(cls.resource, cls.screen):
            raise RuntimeError("无法绑定内存控制器")

    def setUp(self):
        self.screen.clicks = []
        self.screen.frames = []

    def case(self, key, index):
        return self.options[key]["cases"][index]["pipeline_override"]

    def draw(self, color, checked=False):
        frame = np.zeros_like(self.screen.frame)
        frame[637:700, 902:1073] = color
        # 用白色方块代替文字，以便验证复核各项后只点击文字区域。
        frame[648:674, 953:1005] = 255
        if checked is not None:
            name = ("消耗" if checked else "不消耗") + "时序通行证.png"
            with Image.open(ASSETS / "resource/base/image/周常/万象虚境" / name) as image:
                w, h = image.size
                frame[635:635+h, 670:670+w] = np.asarray(image.convert("RGB"))[:, :, ::-1]
        return frame

    def probe(self, *targets, overrides=None):
        end = {"next": [], "action": "DoNothing", "pre_delay": 0, "post_delay": 0}
        patch = dict(overrides or {})
        for name in (*targets, "未命中"):
            patch[name] = {**patch.get(name, {}), **end}
        patch["回放"] = {**end, "next": [*targets, "未命中"]}
        job = self.tasker.post_task("回放", patch).wait()
        self.assertTrue(job.succeeded)
        return job.get().nodes[-1].name

    @staticmethod
    def mock_text():
        return {"recognition": "ColorMatch", "roi": [953, 648, 52, 26], "count": 1000,
                "lower": [255, 255, 255], "upper": [255, 255, 255]}

    def test_color_tolerance_and_rejection_of_single_gray_pixel(self):
        for color, hit in (([255, 195, 0], READY), ([249, 188, 8], READY),
                           (156, GRAY), (160, GRAY), ([0, 195, 255], "未命中"), (0, "未命中")):
            self.screen.frame = self.draw(color)
            self.screen.frame[637, 903] = 156
            self.assertEqual(self.probe(READY, GRAY), hit)

    def test_ticket_is_positively_verified_again_when_submitting(self):
        for use in (False, True):
            patch = {**self.case("是否消耗时序通行证", int(use)), U + "减负按钮文字": self.mock_text()}
            for checked in (False, True, None):
                with self.subTest(use=use, checked=checked):
                    self.screen.frame = self.draw([255, 195, 0], checked)
                    hit = "未命中" if checked is None else TICKET if use == checked else SWITCH
                    self.assertEqual(self.probe(TICKET, SWITCH, overrides=patch), hit)
                    self.assertEqual(self.probe(SUBMIT, overrides=patch),
                                     SUBMIT if checked == use else "未命中")
        self.assertEqual(self.screen.clicks, [])

    def test_decrement_rechecks_button_without_restoring_requested_count(self):
        for adjust, remaining in ((True, 1), (True, 4), (True, 10), (False, 4)):
            with self.subTest(adjust=adjust, remaining=remaining):
                self.screen.clicks = []
                self.screen.frames = [self.draw(157)] * (10 - remaining) + [self.draw([252, 191, 3])]
                self.screen.frame = self.screen.frames.pop(0)
                patch = self.case(ADJUST, int(adjust))
                fast = {"pre_delay": 0, "post_delay": 0, "timeout": 500, "rate_limit": 1}
                job = self.tasker.post_task(SELECT, {
                    SELECT: {**fast, "recognition": "DirectHit", "max_hit": 1},
                    ZERO: {"enabled": False},
                    GRAY: {**fast, **patch[GRAY]},
                    READY: fast,
                    U + "减负按钮文字": self.mock_text(),
                    SUBMIT: {**fast, "next": []},
                    EXIT: {**fast, "next": []},
                }).wait()
                self.assertTrue(job.succeeded)
                path = [node.name for node in job.get().nodes]
                self.assertEqual(path[-1], SUBMIT if adjust else EXIT)
                self.assertEqual(len(self.screen.clicks), 11 - remaining if adjust else 0)
                if adjust:
                    for x, y in self.screen.clicks[:-1]:
                        self.assertTrue(972 <= x <= 1011 and 577 <= y <= 612)
                    x, y = self.screen.clicks[-1]
                    self.assertTrue(953 <= x <= 1005 and 648 <= y <= 674)

    def test_counter_and_selected_quantity_are_exact(self):
        for name, allowed in ((ZERO, {"0/10", "0 / 10"}), (POSITIVE, {"1/10", "7/10", "10/10"})):
            data = self.resource.get_node_data(name)["recognition"]["param"]
            for value in ("0/10", "0 / 10", "1/10", "7/10", "10/10", "20/10", "0/100", "0", "10"):
                self.assertEqual(bool(re.search(data["expected"][0], value)), value in allowed)
            x, y, w, h = data["roi"]
            self.assertTrue(x <= 1129 and y <= 26 and x+w >= 1182 and y+h >= 53)
        for target in range(1, 11):
            pattern = self.case(U + "挑战次数选择", target)[SELECT]["expected"][0]
            for current in range(1, 11):
                self.assertEqual(bool(re.search(pattern, str(current))), current == target)

    def test_zero_is_rechecked_before_exiting(self):
        confirm = U + "确认没有挑战书"
        choose = U + "已进入层数挑选界面"
        for still_empty in (True, False):
            end = {"next": [], "recognition": "DirectHit", "pre_delay": 0, "post_delay": 0}
            job = self.tasker.post_task(ZERO, {
                ZERO: {"recognition": "DirectHit", "pre_delay": 0, "post_delay": 0},
                confirm: {**end, "enabled": still_empty},
                choose: end,
            }).wait()
            self.assertTrue(job.succeeded)
            self.assertEqual(job.get().nodes[-1].name, confirm if still_empty else choose)
        self.assertEqual(self.screen.clicks, [])

    def test_fallback_from_insufficient_passes_requires_unchecked_box(self):
        submit = U + "切换后点击减负"
        patch = {**self.case("是否消耗时序通行证", 1), U + "减负按钮文字": self.mock_text()}
        for checked in (True, None, False):
            self.screen.frame = self.draw([255, 195, 0], checked)
            self.assertEqual(self.probe(submit, overrides=patch), submit if checked is False else "未命中")
        next_steps = self.resource.get_node_data(submit)["next"]
        self.assertIn(U + "切换后确认通关奖励", [step["name"] for step in next_steps])

    def test_sweep_returns_home_without_reentering_or_resubmitting(self):
        mode = self.case(U + "挑战模式选择", 1)
        self.assertNotIn(U + "任务开始层", mode[REWARD]["next"])
        self.assertIn("[JumpBack]点击返回主菜单", mode[REWARD]["next"])
        for name in (SUBMIT, U + "使用吼吼休假卷"):
            steps = self.resource.get_node_data(name)["next"]
            self.assertFalse(any(n["jump_back"] or n["name"] == SUBMIT for n in steps))

    def test_confirmation_mentioning_passes_is_not_accepted_in_free_mode(self):
        guard = U + "减负确认框含时序通行证"
        accept = U + "使用吼吼休假卷"
        self.assertTrue(self.resource.get_node_data(guard)["enabled"])
        self.assertFalse(self.case("是否消耗时序通行证", 1)[guard]["enabled"])
        fast = {"pre_delay": 0, "post_delay": 0, "recognition": "DirectHit"}
        job = self.tasker.post_task(SUBMIT, {
            SUBMIT: {**fast, "action": "DoNothing"},
            REWARD: {"enabled": False},
            U + "时序通行证不足": {"enabled": False},
            U + "虚境挑战书不足": {"enabled": False},
            guard: {**fast, "next": []},
            accept: {**fast, "next": []},
        }).wait()
        self.assertTrue(job.succeeded)
        self.assertEqual(job.get().nodes[-1].name, guard)
        self.assertEqual(self.screen.clicks, [])

    def test_floor_choice_does_not_override_explicit_battle_or_force_sweep_into_combat(self):
        combat = U + "一到五层战斗流程"
        self.assertFalse(self.case(U + "挑战模式选择", 1)[combat]["enabled"])
        self.assertIn(combat, self.case(U + "挑战模式选择", 2)[TICKET]["next"])
        for floor in range(1, 8):
            patch = self.case(U + "层数选择", floor - 1)
            self.assertNotIn(TICKET, patch)
            route = patch[U + "按层数选择流程"]["next"]
            self.assertEqual(combat in route, floor <= 5)
            self.assertEqual(POSITIVE in route, floor >= 6)
            if floor <= 5:
                self.assertIn(U + "当前层不支持减负", route)


if __name__ == "__main__":
    unittest.main()
