"""通过 Maa 内存控制器验证外层恢复、前景优先级与最终失败状态。"""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import unittest

import jsonc
import numpy as np
from maa.controller import CustomController
from maa.custom_recognition import CustomRecognition
from maa.resource import Resource
from maa.tasker import Tasker

from agent.custom.action.ElysianFallback import (
    AD_BLOCK, AD_CLOSE, AD_WAIT, ENTRY, CAP, DISMISS, NETWORK, SIGN_IN, SIGN_BLOCK, SIGN_WAIT,
)
from agent.custom.action.ElysianIntegration import (
    COIN_CHECK, COIN_HOME, COIN_LOBBY, DEPLOY_NODE, ElysianConfigure, REWARD_ENDS,
)

ASSETS = Path(__file__).resolve().parents[1] / "assets"
STAGE = "乐土关内-接管"
WAIT = "乐土入口-等待转场"
PANEL = "往世乐土-打完领奖-已进入领奖入口"
CLAIM = "往世乐土-打完领奖-点击尝试领取奖励"
FAILED = "往世乐土-领奖未完成"
RECHECK = "乐土入口-复核舰桥"
DEPART = "点击主菜单处的出击"


class Frames(CustomController):
    def connect(self):
        return True

    def request_uuid(self):
        return "offline-recovery"

    def get_features(self):
        return 0

    def screencap(self):
        self.number += 1
        f = np.zeros((720, 1280, 3), np.uint8)
        f[0, 0, 0] = min(255, self.number)
        return f

    def click(self, x, y):
        self.clicks.append((x, y))
        return True


class Visible(CustomRecognition):
    def analyze(self, context, argv):
        index = min(int(argv.image[0, 0, 0]) - 1, len(self.pages) - 1)
        if argv.node_name in self.pages[index]:
            return [630, 450, 10, 10]
        return None


class FallbackTests(unittest.TestCase):
    def load(self, tw=False, adb=False, goal="通关后刷满乐土币"):
        self.resource = Resource()
        packs = ["base"]
        if not adb:
            packs.extend(["resource_win32", "resource_win32_jp"])
        if tw:
            packs.append("resource_tw")
        for pack in packs:
            self.assertTrue(self.resource.post_bundle(ASSETS/"resource"/pack).wait().succeeded)
        original = self.resource.get_node_data("启动并进入游戏")
        options = jsonc.loads((ASSETS/"tasks/周常/往世乐土.json").read_text(encoding="utf8"))["option"]
        for key, choice in (("关内角色", "一客逍游"), ("运行目标", goal)):
            case = next(c for c in options["往世乐土-" + key]["cases"] if c["name"] == choice)
            self.assertTrue(self.resource.override_pipeline(case["pipeline_override"]))
        with redirect_stdout(StringIO()):
            self.assertTrue(ElysianConfigure().run(self.resource, None))
        self.assertEqual(self.resource.get_node_data("启动并进入游戏"), original)
        self.assertTrue(self.resource.register_custom_action("ElysianConfigure", ElysianConfigure()))
        self.visible = Visible()
        self.assertTrue(self.resource.register_custom_recognition("Visible", self.visible))
        self.screen = Frames()
        self.screen.clicks = []
        self.screen.number = 0
        self.assertTrue(self.screen.post_connection().wait().succeeded)
        self.task = Tasker()
        self.assertTrue(self.task.bind(self.resource, self.screen))

    def routes(self, name):
        return [n["name"] for n in self.resource.get_node_data(name)["next"]]

    def simulate(self, start, pages, end, expect=True):
        # 仅替换识别与最终业务动作，保留正式 next、JumpBack、max_hit 与 on_error。
        self.visible.pages = pages
        self.screen.number = 0
        fast = dict(pre_delay=0, post_delay=0, timeout=180, rate_limit=5)
        changes = {start: dict(fast, recognition="DirectHit", action="DoNothing")}
        routes = self.routes(start)
        if RECHECK in routes:
            routes.extend(self.routes(RECHECK))
        for n in routes:
            if n == WAIT:
                changes[n] = dict(fast)
                continue
            changes[n] = dict(fast, recognition={"type": "Custom", "param": {
                "custom_recognition": "Visible"}}, inverse=False)
            if n == end and expect:
                changes[n].update(action="DoNothing", next=[])
        if not expect and end not in changes:
            changes[end] = dict(fast)
        job = self.task.post_task(start, changes).wait()
        nodes = [n.name for n in job.get().nodes]
        self.assertEqual(job.succeeded, expect, nodes)
        self.assertEqual(nodes[-1], end, nodes)
        return nodes

    def test_black_frames_and_login_return_to_stage(self):
        self.load()
        login = "乐土入口-点击任意位置进入游戏"
        self.assertNotIn("启动并进入游戏", self.routes(ENTRY))
        self.assertNotIn("乐土入口-模拟器包名游戏启动", self.routes(ENTRY))
        self.assertEqual(self.simulate(ENTRY, [set(), set(), {STAGE}], STAGE),
                         [ENTRY, WAIT, WAIT, STAGE])
        self.assertFalse(self.screen.clicks)
        # 模拟 3 帧后出现登录页。登录节点保留原来的点击，这里用已验证的点击替代长按。
        self.assertTrue(self.resource.override_pipeline({login: {"action": "Click"}}))
        self.assertEqual(self.simulate(ENTRY, [set()] * 3 + [{login}, {STAGE}], STAGE),
                         [ENTRY, WAIT, WAIT, WAIT, login, STAGE])
        self.assertEqual(len(self.screen.clicks), 1)

    def test_unknown_page_is_bounded_and_fails(self):
        self.load()
        nodes = self.simulate(ENTRY, [set()], "乐土关内-失败停止", False)
        self.assertEqual(nodes.count(WAIT), 3)
        self.assertFalse(self.screen.clicks)

    def test_bridge_promotion_before_departure_and_on_coin_return(self):
        home = "往世乐土-总任务层"
        for start, end in ((ENTRY, home), (home, "往世乐土-已进入往世乐土"), (COIN_HOME, COIN_LOBBY)):
            with self.subTest(start=start):
                self.load()
                if start == ENTRY:
                    nodes = self.simulate(start, [{AD_BLOCK, AD_CLOSE, end}, {end}], end)
                    self.assertEqual(nodes, [start, AD_CLOSE, end])
                else:
                    nodes = self.simulate(start, [{AD_BLOCK, AD_CLOSE, RECHECK}, {RECHECK}, {DEPART}, {end}], end)
                    self.assertEqual(nodes, [start, AD_CLOSE, RECHECK, DEPART, end])
                self.assertEqual(len(self.screen.clicks), 1 if start == ENTRY else 2)

    def test_late_promotion_interrupts_departure_and_forces_fresh_check(self):
        for start, end in (("往世乐土-总任务层", "往世乐土-已进入往世乐土"), (COIN_HOME, COIN_LOBBY)):
            with self.subTest(start=start):
                self.load()
                frames = [{RECHECK}, {AD_CLOSE, AD_BLOCK, DEPART}, {RECHECK}, {DEPART}, {end}]
                self.assertEqual(self.simulate(start, frames, end),
                                 [start, RECHECK, AD_CLOSE, RECHECK, DEPART, end])
                self.assertEqual(len(self.screen.clicks), 2)

    def test_bridge_promotion_without_close_or_stuck_never_enters_activity(self):
        for visible, attempts in (({AD_BLOCK}, 0), ({AD_CLOSE, AD_BLOCK}, 3)):
            with self.subTest(attempts=attempts):
                self.load()
                nodes = self.simulate("往世乐土-总任务层", [visible | {AD_WAIT, RECHECK, DEPART}], AD_BLOCK, False)
                self.assertEqual(nodes.count(AD_CLOSE), attempts)
                self.assertEqual(nodes.count(AD_WAIT), 3)
                self.assertEqual(len(self.screen.clicks), attempts)
                self.assertNotIn(RECHECK, nodes)
                self.assertNotIn(DEPART, nodes)

    def test_poster_appears_before_close_button(self):
        home = "往世乐土-总任务层"
        for start, end in ((ENTRY, home), (COIN_HOME, COIN_LOBBY), *[(n, COIN_HOME) for n in REWARD_ENDS]):
            with self.subTest(start=start):
                self.load()
                frames = [{AD_WAIT, AD_BLOCK, end}, {AD_CLOSE, AD_WAIT, AD_BLOCK, end}, {end}]
                self.assertEqual(self.simulate(start, frames, end), [start, AD_WAIT, AD_CLOSE, end])
                self.assertEqual(len(self.screen.clicks), 1)

    def test_signin_masks_bridge_until_it_is_closed(self):
        home = "成功进入游戏主菜单"
        blocked = {SIGN_WAIT, SIGN_BLOCK, home}
        for start in (*REWARD_ENDS, "乐土币-已满"):
            with self.subTest(start=start):
                self.load(goal="通关一次")
                path = self.simulate(start, [blocked, blocked | {DISMISS}, {home}], home)
                self.assertEqual(path, [start, SIGN_WAIT, DISMISS, home])
                self.assertEqual(len(self.screen.clicks), 1)
        self.load(goal="仅刷满乐土币")
        path = self.simulate("乐土币-已满", [blocked], SIGN_BLOCK, False)
        self.assertEqual(path.count(SIGN_WAIT), 3)
        self.assertNotIn(home, path)
        self.assertFalse(self.screen.clicks)

    def test_traditional_lobby_must_not_return_success_from_legacy_card_selection(self):
        self.load(tw=True)
        lobby = "往世乐土-已进入往世乐土"
        self.assertIn(STAGE, self.routes(lobby))
        self.assertIn("往世乐土-未完成进度检测", self.routes(lobby))
        self.assertNotIn("繁中-刻印选择-界面-模板", self.routes(lobby))
        stages = [{"繁中-刻印选择-界面-模板"}, {"繁中-刻印选择-点选择刻印"}, {STAGE}]
        self.assertEqual(self.simulate(lobby, stages, STAGE), [lobby, STAGE])
        self.assertFalse(self.screen.clicks)

    def test_frozen_challenge_tab_ends_with_failure(self):
        self.load(tw=True)
        challenge = "往世乐土-点击出击的挑战"
        nodes = self.simulate("往世乐土-总任务层", [{challenge}], "乐土关内-失败停止", False)
        self.assertEqual(nodes.count(challenge), 5)
        self.assertEqual(len(self.screen.clicks), 5)

    def test_adb_launch_is_single_and_returns_to_original_goal(self):
        self.load(adb=True, goal="仅刷满乐土币")
        launch = "乐土入口-模拟器包名游戏启动"
        self.assertNotIn(STAGE, self.routes(ENTRY))
        self.assertIn(launch, self.routes(ENTRY))
        node = self.resource.get_node_data(launch)
        self.assertEqual(node["max_hit"], 1)
        self.assertEqual(node["action"], self.resource.get_node_data("模拟器包名游戏启动")["action"])
        self.assertFalse(node["next"])

    def test_claim_screen_retries_only_visible_claim_and_fails_when_stuck(self):
        self.load()
        self.assertNotIn("空任务", self.routes(PANEL))
        nodes = self.simulate(PANEL, [{CLAIM}], FAILED, False)
        self.assertEqual(nodes.count(CLAIM), 5)
        self.assertEqual(len(self.screen.clicks), 5)
        self.simulate(PANEL, [set()], FAILED, False)
        self.assertEqual(len(self.screen.clicks), 5)

    def test_foreground_precedes_lobby_and_coin_check(self):
        self.load()
        for reward in REWARD_ENDS:
            self.assertNotIn(SIGN_IN, self.routes(reward))
            for prompt in (NETWORK, CAP, DISMISS):
                with self.subTest(reward=reward, prompt=prompt):
                    nodes = self.simulate(reward, [{prompt, COIN_LOBBY}, {COIN_LOBBY}], COIN_LOBBY)
                    self.assertEqual(nodes, [reward, prompt, COIN_LOBBY])
        nodes = self.simulate(COIN_LOBBY, [{CAP, COIN_CHECK}, {COIN_CHECK}], COIN_CHECK)
        self.assertEqual(nodes, [COIN_LOBBY, CAP, COIN_CHECK])
        home = self.resource.get_node_data(COIN_HOME)["recognition"]
        self.assertIn("成功进入游戏主菜单", home["param"]["any_of"])

    def test_traditional_dialogue_returns_to_handover(self):
        self.load(tw=True)
        skip = "繁中-乐土出击跳过剧情"
        confirm = "繁中-乐土出击确认剧情"
        self.assertEqual(self.routes(DEPLOY_NODE)[0], STAGE)
        self.assertTrue(self.resource.override_pipeline({n: {"action": "Click"} for n in (skip, confirm)}))
        nodes = self.simulate(DEPLOY_NODE, [{skip}, {confirm}, {STAGE, skip}], STAGE)
        self.assertEqual(nodes, [DEPLOY_NODE, skip, confirm, STAGE])
        self.assertEqual(len(self.screen.clicks), 2)
