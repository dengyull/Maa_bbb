"""用 GUI 选项和 Maa 内存控制器回放战前分流，不连接游戏。"""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import jsonc
from maa.controller import CustomController
from maa.resource import Resource
from maa.tasker import Tasker
import numpy as np
from PIL import Image

from agent.custom.action import ElysianPreparation as preparation
from agent.custom.action.ElysianFallback import SIGN_IN, SIGN_ROUTES
from agent.custom.action.ElysianIntegration import (
    DEEP_NODE, DEPLOY_NODE, EFFECTS_NODE, PREPARE_FAILED, TEAM_NODE, ElysianConfigure,
    COIN_CHECK, COIN_LOBBY, COIN_NEXT, COIN_STOP, REWARD_ENDS,
    mark_difficulty_verified, plan_coin_round, setting,
)
from agent.custom.utils.ElysianDifficulty import DIFFICULTIES
from agent.custom.utils.CharacterProfiles import CHARACTER_PROFILES


ASSETS = Path(__file__).resolve().parents[1] / "assets"
ROLE = "往世乐土-关内角色"
GOAL = "往世乐土-运行目标"
DIFFICULTY = "往世乐土-挑战难度"
STAGE = "乐土关内-接管"
ENTRY = "往世乐土-开始任务层"


class BlankScreen(CustomController):
    def connect(self):
        return True

    def request_uuid(self):
        return "elysian-preparation-replay"

    def screencap(self):
        return np.zeros((720, 1280, 3), dtype=np.uint8)


class DelayedTeamScreen(BlankScreen):
    """点出击后多留一帧队伍画面，再切到模拟关内画面。"""
    def connect(self):
        self.clicks = []
        self.stale_frames = 0
        self.team = super().screencap()
        with Image.open(ASSETS / "resource/base/image/周常/往世乐土/导航/已进入三位选择界面.png") as icon:
            self.team[75:75+icon.height, 5:5+icon.width] = np.asarray(icon.convert("RGB"))[:, :, ::-1]
        return True

    def get_features(self):
        return 0

    def click(self, x, y):
        self.clicks.append((x, y))
        return True

    def screencap(self):
        if not self.clicks:
            return self.team
        if not self.stale_frames:
            self.stale_frames += 1
            return self.team
        return super().screencap()


class EffectsScreen(BlankScreen):
    """依次显示倒计时、无标题的确认按钮、完整弹窗，点击后再残留一帧。"""
    def connect(self):
        self.index = 0
        self.clicks = []
        return True

    def get_features(self):
        return 0

    def click(self, x, y):
        self.clicks.append((self.index, x, y))
        return True

    def screencap(self):
        self.index += 1
        frame = super().screencap()
        if self.index in (1, 2, 4, 5):
            frame[75:100, 545:735] = 255
        if 3 <= self.index <= 5:
            frame[640:670, 608:672] = 255
        return frame


class PreparationRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gui = jsonc.loads((ASSETS / "tasks/周常/往世乐土.json").read_text(encoding="utf-8"))

    def load(self, *overlays):
        self.resource = Resource()
        for pack in ("base", *overlays):
            self.assertTrue(self.resource.post_bundle(ASSETS / "resource" / pack).wait().succeeded)

    def select(self, option, value):
        case = next(c for c in self.gui["option"][option]["cases"] if c["name"] == value)
        self.assertTrue(self.resource.override_pipeline(case["pipeline_override"]))

    def configure(self):
        with redirect_stdout(StringIO()):
            self.assertTrue(ElysianConfigure().run(self.resource, None))

    def routes(self, name):
        return [item["name"] for item in self.resource.get_node_data(name)["next"]]

    def test_goal_default_and_switching_tasks_on_one_resource(self):
        self.assertIn(GOAL, self.gui["task"][0]["option"])
        self.assertEqual(self.gui["option"][GOAL]["default_case"], "通关一次")
        for packs in ((), ("resource_win32",), ("resource_win32", "resource_win32_jp"), ("resource_tw",)):
            with self.subTest(packs=packs):
                self.load(*packs)
                self.select(ROLE, "一客逍游")
                self.select(DIFFICULTY, "2.75")
                self.configure()
                original = {n: self.resource.get_node_data(n)["next"] for n in REWARD_ENDS}
                for n in REWARD_ENDS:
                    self.assertNotIn(SIGN_IN, self.routes(n))
                    for item in SIGN_ROUTES:
                        self.assertEqual(self.routes(n).count(item.removeprefix("[JumpBack]")), 1)
                self.assertEqual(self.routes(STAGE), ["往世乐土-打完领奖-按住alt"])
                self.assertNotIn(COIN_CHECK, self.routes("往世乐土-入口分流"))
                self.select(GOAL, "通关后刷满乐土币")
                for _ in range(2):
                    self.configure()
                    for n in REWARD_ENDS:
                        self.assertEqual(self.routes(n).count(COIN_LOBBY), 1)
                        self.assertLess(self.routes(n).index(COIN_LOBBY), self.routes(n).index("乐土币-从舰桥返回"))
                        self.assertLess(self.routes(n).index("往世乐土-打完领奖-乐土币刷满了"), self.routes(n).index(COIN_LOBBY))
                    self.assertEqual(setting(self.resource, DEEP_NODE)["difficulty"], "2.75")
                    self.assertEqual(self.routes(STAGE), ["往世乐土-打完领奖-按住alt"])
                self.assertTrue(mark_difficulty_verified(self.resource, "2.75"))
                self.assertTrue(self.resource.override_pipeline(plan_coin_round(self.resource, (100, 1000))))
                self.assertEqual(setting(self.resource, TEAM_NODE),
                                 dict(step="team", role="一客逍游", difficulty="1.75", verified=False))
                self.assertEqual(setting(self.resource, STAGE)["role"], "一客逍游")
                self.assertEqual(self.routes(STAGE), [COIN_LOBBY])
                self.assertEqual(self.routes(COIN_NEXT), [DEEP_NODE])
                self.assertIn("往世乐土-点击减负战斗", self.routes(DEEP_NODE))
                self.assertNotIn("往世乐土-点击普通战斗", self.routes(DEEP_NODE))
                self.assertNotIn(TEAM_NODE, self.routes(DEEP_NODE))
                self.assertTrue(mark_difficulty_verified(self.resource, "1.75"))
                self.select(GOAL, "仅刷满乐土币")
                self.configure()
                entry = self.routes("往世乐土-入口分流")
                self.assertIn(COIN_CHECK, entry)
                self.assertNotIn(TEAM_NODE, entry)
                self.assertNotIn(STAGE, entry)
                self.assertFalse(self.resource.get_node_data(DEPLOY_NODE)["enabled"])
                self.assertNotIn("previous", setting(self.resource, COIN_CHECK))
                self.select(GOAL, "通关一次")
                self.configure()
                self.assertNotIn(COIN_CHECK, self.routes("往世乐土-已进入往世乐土"))
                self.assertEqual(self.routes(STAGE), ["往世乐土-打完领奖-按住alt"])
                for n in REWARD_ENDS:
                    self.assertEqual(self.resource.get_node_data(n)["next"], original[n])
                self.assertEqual(setting(self.resource, DEEP_NODE)["difficulty"], "2.75")

    def test_coins_full_stale_and_unsafe_data_never_arm_launch(self):
        self.load("resource_win32", "resource_win32_jp")
        self.select(ROLE, "一客逍游")
        self.select(GOAL, "仅刷满乐土币")
        self.configure()
        for drops, previous in ((None, None), ((150, 1000), [150, 1000]),
                                ((20, 1000), [360, 1000]), ((1000, 2000), [850, 1000]),
                                ((2000, 2000), [850, 1000])):
            with self.subTest(drops=drops), self.assertRaises(ValueError):
                plan_coin_round(self.resource, drops, previous)
        self.assertEqual(plan_coin_round(self.resource, (1000, 1000)),
                         {COIN_NEXT: {"next": ["乐土币-已满"]}})
        self.assertFalse(self.resource.get_node_data(TEAM_NODE)["enabled"])
        self.assertEqual(self.routes(COIN_NEXT), [COIN_STOP])
        for reward in REWARD_ENDS:
            self.assertNotIn(COIN_LOBBY, self.routes(reward))
        self.select(GOAL, "通关后刷满乐土币")
        self.select("往世乐土-接管方式", "仅接管当前局")
        self.configure()
        self.assertNotIn(COIN_LOBBY, self.routes(REWARD_ENDS[0]))
        with self.assertRaises(ValueError):
            plan_coin_round(self.resource, (0, 1000))
        self.select("往世乐土-接管方式", "自动识别")
        self.select("往世乐土-试跑范围", "前三层后首店即停")
        self.configure()
        self.assertFalse(self.routes(STAGE))
        with self.assertRaises(ValueError):
            plan_coin_round(self.resource, (0, 1000))

    def test_coin_routes_use_native_context_while_screens_stay_guarded(self):
        ctx = Mock()
        ctx.tasker.stopping = False
        ctx.get_node_data.return_value = {}
        guarded = Mock()
        guarded.tasker.stopping = False
        argv = SimpleNamespace(custom_action_param={"step": "coins"})
        with (patch.object(preparation, "Logger"),
              patch("agent.custom.utils.ElysianFocus.guard_preparation", return_value=guarded),
              patch.object(preparation, "read_weekly_drops", return_value=(1000, 1000)) as read,
              patch.object(preparation, "plan_coin_round", return_value={}) as plan):
            self.assertTrue(preparation.ElysianPreparation().run(ctx, argv))
        self.assertIs(read.call_args.args[0].context, guarded)
        plan.assert_called_once_with(ctx, (1000, 1000), None)
        ctx.override_pipeline.assert_called_once_with({})

    def test_coin_task_rechecks_drops_and_difficulty_each_round_in_maa(self):
        self.load("resource_win32", "resource_win32_jp")
        self.select(ROLE, "一客逍游")
        self.select(GOAL, "仅刷满乐土币")
        self.configure()
        self.assertTrue(self.resource.register_custom_action("ElysianPreparation", preparation.ElysianPreparation()))
        self.assertTrue(self.resource.register_custom_action("ElysianConfigure", ElysianConfigure()))
        screen = BlankScreen()
        self.assertTrue(screen.post_connection().wait().succeeded)
        tasker = Tasker()
        self.assertTrue(tasker.bind(self.resource, screen))
        # 真实任务上下文中循环。仅替代外部画面、输入和一局的战斗耗时。
        reduced = "往世乐土-点击减负战斗"
        confirm = "往世乐土-确认减负战斗说明"
        done = "乐土币-已满"
        overrides = {name: {"pre_delay": 0, "post_delay": 0, "timeout": 200,
                            "recognition": "DirectHit", "rate_limit": 0}
                     for name in (COIN_CHECK, COIN_NEXT, COIN_STOP, DEEP_NODE, TEAM_NODE,
                                  DEPLOY_NODE, reduced, confirm, STAGE, COIN_LOBBY, done)}
        for name in (EFFECTS_NODE, "乐土战前-同步增益", "往世乐土-点击减负战斗-文字"):
            overrides[name] = {"recognition": "DirectHit", "inverse": True}
        for name in (reduced, STAGE, DEPLOY_NODE):
            overrides[name]["action"] = "DoNothing"
        overrides[DEPLOY_NODE]["next"] = [STAGE]
        overrides[COIN_LOBBY]["next"] = [COIN_CHECK]
        overrides[done]["next"] = []
        overrides[COIN_CHECK]["max_hit"] = 6
        for sequence, rounds, end in (([1000], 0, done), ([0, 280, 560, 840, 1000], 4, done),
                                      ([120, 120], 1, COIN_STOP), ([None], 0, COIN_STOP)):
            with (self.subTest(sequence=sequence), patch.object(preparation, "Logger"),
                  patch.object(preparation, "read_weekly_drops",
                               side_effect=[(v, 1000) if v is not None else None for v in sequence]),
                  patch.object(preparation, "select_difficulty", side_effect=lambda ui, v: v or "2.75") as difficulty,
                  patch.object(preparation, "choose_armor") as armor):
                job = tasker.post_task(COIN_CHECK, overrides).wait()
                names = [n.name for n in job.get().nodes]
                self.assertEqual(job.succeeded, end == done)
                self.assertEqual(names[-1], end, names)
                self.assertEqual(names.count(STAGE), rounds)
                self.assertEqual(names.count(reduced), rounds)
                choices = [""] + ["1.75"] * rounds if rounds else []
                if rounds and end == done:
                    choices.append("2.75")
                self.assertEqual([c.args[1] for c in difficulty.call_args_list], choices)
                self.assertEqual([c.args[1] for c in armor.call_args_list], ["一客逍游"] * rounds)

    def test_effects_overlay_precedes_background_with_and_without_role(self):
        for overlays in ((), ("resource_win32", "resource_tw")):
            self.load(*overlays)
            for role in (None, "时序之律者"):
                if role:
                    self.select(ROLE, role)
                self.configure()
                for name in ("往世乐土-入口分流", "往世乐土-已进入往世乐土", DEEP_NODE):
                    with self.subTest(overlays=overlays, role=role, node=name):
                        routes = self.routes(name)
                        self.assertEqual(routes.count(EFFECTS_NODE), 1)
                        pos = routes.index(EFFECTS_NODE)
                        self.assertTrue(self.resource.get_node_data(name)["next"][pos]["jump_back"])
                        self.assertLess(pos, routes.index(DEEP_NODE) if name != DEEP_NODE else 1)
            for mode in ("首层复刷", "减负模式"):
                for page in ("开始任务层", "已进入往世乐土箱庭", "已进入深层序列选buff准备出击界面"):
                    routes = self.routes(f"乐土刷级-{mode}-{page}")
                    self.assertEqual(routes.index(EFFECTS_NODE), int(page == "已进入往世乐土箱庭"))

    def test_effects_countdown_requires_title_and_confirm_together_then_waits_for_close(self):
        self.load()
        screen = EffectsScreen()
        self.assertTrue(screen.post_connection().wait().succeeded)
        tasker = Tasker()
        self.assertTrue(tasker.bind(self.resource, screen))
        confirm = "乐土战前-确认关卡效果变化"
        closed = "乐土战前-关卡效果变化已关闭"
        label = "乐土战前-关卡效果确认文字"
        # 只替换两处 OCR 为同区域的白色色块检测，不依赖外置模型或用户截图。
        overrides = {name: {"timeout": 1000, "pre_delay": 0, "post_delay": 0, "rate_limit": 10}
                     for name in (EFFECTS_NODE, confirm, closed)}
        for name in (EFFECTS_NODE, label):
            roi = self.resource.get_node_data(name)["recognition"]["param"]["roi"]
            overrides.setdefault(name, {})["recognition"] = {"type": "ColorMatch", "param": {
                "roi": roi, "lower": [245, 245, 245], "upper": [255, 255, 255], "count": 300}}
        job = tasker.post_task(EFFECTS_NODE, overrides).wait()
        self.assertTrue(job.succeeded)
        self.assertEqual([n.name for n in job.get().nodes], [EFFECTS_NODE, confirm, closed])
        self.assertEqual(len(screen.clicks), 1)
        i, x, y = screen.clicks[0]
        self.assertEqual(i, 4)
        self.assertTrue(515 <= x < 765 and 620 <= y < 690)
        self.assertGreaterEqual(screen.index, 6)

    def test_overlay_appearing_after_deep_match_never_reads_obscured_footer(self):
        context = Mock()
        context.tasker.stopping = False
        ui = preparation.PreparationUI(context, Mock())
        covered, clear = object(), object()
        ui.capture = Mock(side_effect=[covered, clear, covered])
        context.run_recognition.side_effect = [SimpleNamespace(hit=True), SimpleNamespace(hit=False),
                                               SimpleNamespace(hit=True)]
        context.run_task.side_effect = [SimpleNamespace(nodes=[SimpleNamespace(name="乐土战前-关卡效果变化已关闭")]),
                                        SimpleNamespace(nodes=[SimpleNamespace(name="乐土战前-关卡效果变化未关闭")])]
        ui.read(check_effects=True)
        context.run_recognition.assert_called_with("乐土自动-OCR", clear, {})
        with self.assertRaisesRegex(RuntimeError, "未能关闭"):
            ui.read(check_effects=True)
        self.assertEqual(context.run_recognition.call_count, 3)

    def test_every_gui_character_sets_both_party_and_combat_profile(self):
        self.load("resource_win32", "resource_win32_jp")
        roles = [case["name"] for case in self.gui["option"][ROLE]["cases"]]
        self.assertCountEqual(roles, CHARACTER_PROFILES.keys())
        for role in roles:
            with self.subTest(role=role):
                self.select(ROLE, role)
                self.configure()
                combat = setting(self.resource, STAGE)
                self.assertEqual(setting(self.resource, TEAM_NODE)["role"], role)
                self.assertEqual(combat["role"], role)
                self.assertEqual(list(CHARACTER_PROFILES[role]["variants"]), [combat["variant"]])

    def test_role_wins_over_stale_build_and_difficulty_resets_each_run(self):
        self.load("resource_win32", "resource_win32_jp")
        visible = self.gui["task"][0]["option"]
        self.assertIn(ROLE, visible)
        self.assertNotIn("往世乐土-关内流派", visible)
        self.assertIn(DIFFICULTY, visible)
        field = self.gui["option"][DIFFICULTY]
        self.assertEqual(field["default_case"], "沿用游戏设置")
        self.assertEqual([c["name"] for c in field["cases"]],
                         ["沿用游戏设置", "1", "1.5", "1.75", "2", "2.25", "2.5", "2.75"])
        for case in field["cases"][1:]:
            self.assertIn(DIFFICULTIES[case["name"]], case["label"])
        self.select(ROLE, "时序之律者")
        self.select("往世乐土-关内流派", "往世乐土-深层序列-窈窕谍影-华裳")
        original = self.resource.get_node_data(TEAM_NODE)
        for case in field["cases"]:
            with self.subTest(case=case["name"]):
                self.select(DIFFICULTY, case["name"])
                difficulty = "" if case["name"] == field["default_case"] else case["name"]
                self.configure()
                stage = setting(self.resource, STAGE)
                self.assertEqual((stage["role"], stage["variant"]), ("时序之律者", "elysian_bianli"))
                self.assertEqual(setting(self.resource, DEEP_NODE), {"step": "difficulty", "difficulty": difficulty})
                team = {"step": "team", "role": stage["role"], "difficulty": difficulty, "verified": False}
                self.assertEqual(setting(self.resource, TEAM_NODE), team)
                self.assertFalse(mark_difficulty_verified(self.resource, "错配"))
                self.assertTrue(mark_difficulty_verified(self.resource, difficulty))
                self.assertEqual(setting(self.resource, TEAM_NODE), dict(team, verified=True))
                self.assertEqual(self.resource.get_node_data(DEEP_NODE)["action"]["type"], "DoNothing")
                self.assertEqual(self.routes(TEAM_NODE), [DEPLOY_NODE])
                deploy = self.resource.get_node_data(DEPLOY_NODE)
                for key in ("action", "recognition"):
                    self.assertEqual(deploy[key], original[key])
                self.assertEqual(deploy["next"], [n for n in original["next"] if n["name"] != TEAM_NODE])

    def test_resume_and_trial_never_start_a_new_team(self):
        self.load("resource_win32", "resource_tw")
        original = self.resource.get_node_data(TEAM_NODE)["next"]
        self.select(ROLE, "时序之律者")
        self.select(DIFFICULTY, "1.75")
        self.select("往世乐土-减负战斗", "优先减负")
        self.configure()
        self.assertTrue(mark_difficulty_verified(self.resource, "1.75"))
        self.assertEqual(self.routes("往世乐土-继续未完成的挑战"), [STAGE])
        self.assertEqual(self.routes("往世乐土-确认减负战斗说明"), [TEAM_NODE])
        self.assertEqual(self.routes(DEEP_NODE)[:3], [EFFECTS_NODE, "乐土战前-同步增益", TEAM_NODE])
        self.select("往世乐土-接管方式", "仅接管当前局")
        self.configure()
        self.assertEqual(self.routes("往世乐土-入口分流"), [STAGE, "往世乐土-有未完成的进度-直接结算"])
        self.assertFalse(self.resource.get_node_data(DEPLOY_NODE)["enabled"])
        self.select("往世乐土-接管方式", "自动识别")
        self.select("往世乐土-试跑范围", "前三层后首店即停")
        self.configure()
        self.assertEqual(self.routes("往世乐土-入口分流"), [STAGE])
        self.assertFalse(self.resource.get_node_data(TEAM_NODE)["enabled"])
        self.select("往世乐土-试跑范围", "完整流程")
        self.select(ROLE, "窈窕谍影")
        self.configure()
        self.assertEqual(setting(self.resource, TEAM_NODE),
                         {"step": "team", "role": "窈窕谍影", "difficulty": "1.75", "verified": False})
        deploy = self.resource.get_node_data(DEPLOY_NODE)
        self.assertTrue(deploy["enabled"])
        self.assertEqual(deploy["next"], [n for n in original if n["name"] != TEAM_NODE])

    def test_stale_team_frame_after_launch_never_reselects_or_redeploys(self):
        self.load("resource_win32", "resource_win32_jp")
        self.select(ROLE, "窈窕谍影")
        original = self.resource.get_node_data(TEAM_NODE)
        # 复用资源时即使原后继已含确认出击，也要排除掉，其他节点和 JumpBack 保持原顺序。
        routes = [*original["next"], "[JumpBack]" + DEPLOY_NODE]
        self.assertTrue(self.resource.override_pipeline({TEAM_NODE: {"next": routes}}))
        self.configure()
        self.assertEqual(self.resource.get_node_data(DEPLOY_NODE)["next"],
                         [n for n in original["next"] if n["name"] != TEAM_NODE])
        self.assertTrue(self.resource.register_custom_action("ElysianPreparation", preparation.ElysianPreparation()))
        screen = DelayedTeamScreen()
        self.assertTrue(screen.post_connection().wait().succeeded)
        tasker = Tasker()
        self.assertTrue(tasker.bind(self.resource, screen))
        # 保留实际队伍模板、选人动作及出击点击。用队伍模板消失模拟加载完成。
        overrides = {n["name"]: {"enabled": False} for n in original["next"]
                     if n["name"] not in (TEAM_NODE, STAGE)}
        for name in (TEAM_NODE, DEPLOY_NODE, STAGE):
            overrides[name] = {"pre_delay": 0, "post_delay": 0, "timeout": 500, "rate_limit": 10}
        overrides[STAGE].update(recognition=original["recognition"], inverse=True, action="StopTask", next=[])
        with patch.object(preparation, "Logger"), patch.object(preparation, "choose_armor") as armor:
            job = tasker.post_task(TEAM_NODE, overrides).wait()
            self.assertTrue(job.succeeded)
            self.assertEqual([n.name for n in job.get().nodes], [TEAM_NODE, DEPLOY_NODE, STAGE])
            armor.assert_called_once()
        self.assertEqual(screen.stale_frames, 1)
        self.assertEqual(len(screen.clicks), 1)

    def test_failed_preparation_cannot_reach_launch(self):
        self.load()
        self.select(ROLE, "窈窕谍影")
        self.select(DIFFICULTY, "1.75")
        self.assertTrue(self.resource.register_custom_action("ElysianPreparation", preparation.ElysianPreparation()))
        self.assertTrue(self.resource.register_custom_action("ElysianConfigure", ElysianConfigure()))
        screen = BlankScreen()
        self.assertTrue(screen.post_connection().wait().succeeded)
        tasker = Tasker()
        self.assertTrue(tasker.bind(self.resource, screen))
        # 跳过画面识别与增益执行，保留正式配置、失败分支和难度标记传递，确认出击处拦截。
        overrides = {name: {"pre_delay": 0, "post_delay": 0, "timeout": 500, "recognition": "DirectHit"}
                     for name in (ENTRY, DEEP_NODE, TEAM_NODE, DEPLOY_NODE, PREPARE_FAILED)}
        overrides["乐土战前-同步增益"] = {"recognition": "DirectHit", "inverse": True}
        overrides[DEPLOY_NODE].update(action="StopTask", next=[])
        for failure, start, expected in (("difficulty", DEEP_NODE, PREPARE_FAILED),
                                         ("team", DEEP_NODE, PREPARE_FAILED),
                                         ("", TEAM_NODE, PREPARE_FAILED),
                                         ("", DEEP_NODE, DEPLOY_NODE)):
            with (self.subTest(failure=failure, start=start), redirect_stdout(StringIO()),
                  patch.object(preparation, "Logger"),
                  patch.object(preparation, "select_difficulty") as difficulty,
                  patch.object(preparation, "choose_armor") as armor):
                if failure:
                    action = difficulty if failure == "difficulty" else armor
                    action.side_effect = RuntimeError("无法确认")
                overrides[ENTRY]["next"] = [start]
                job = tasker.post_task(ENTRY, overrides).wait()
                self.assertEqual(job.succeeded, expected == DEPLOY_NODE)
                names = [n.name for n in job.get().nodes]
                self.assertEqual(names[-1], expected)
                self.assertNotIn(DEPLOY_NODE, names[:-1])
                if start == TEAM_NODE or failure == "difficulty":
                    armor.assert_not_called()
                else:
                    armor.assert_called_once()
                    self.assertEqual(armor.call_args.args[1], "窈窕谍影")
