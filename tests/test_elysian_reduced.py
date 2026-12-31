"""回放往世乐土的新局模式、接管入口和减负层 HUD，不连接游戏。"""
import json
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import jsonc
from maa.resource import Resource
from PIL import Image

from agent.custom.action.ElysianIntegration import ElysianConfigure, ElysianInStage, has_resource_node
from agent.custom.action.ElysianRun import ElysianRun, RunHalt
from agent.custom.utils.ElysianContinuity import resume_origin


ASSETS = Path(__file__).resolve().parents[1] / "assets"
OPTION = "往世乐土-减负战斗"
CONFIG = "乐土战前-减负配置"
ENTRY = "往世乐土-入口分流"
DEEP = "往世乐土-已进入深层序列"
EFFECTS = "乐土刷级-通用-关卡效果变化"
REDUCED = "往世乐土-点击减负战斗"
NORMAL = "往世乐土-点击普通战斗"
STAGE = "乐土关内-接管"
PENDING = "往世乐土-有未完成的进度-直接结算"
RESUME = "往世乐土-继续未完成的挑战"


class TimeoutContinuityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        previous = Path(tmp.name) / "20261230-194555"
        previous.mkdir()
        self.output = previous.parent / "20261230-195400"
        self.state = SimpleNamespace(role="时序之律者", variant="elysian_bianli", floor=8, total=17,
                                     trial=False, role_verified=True, build_verified=True,
                                     acquired=["「遍历」的祝福+", "溪流的宣叙", "行路漫漫"])
        timestamp = int(datetime(2026, 12, 30, 19, 51, 12).timestamp()) * 10**9
        self.last = previous / f"{timestamp}-floor8.json"
        self.raw = [{"text": "得分7700", "box": [56, 96, 112, 33]},
                    {"text": "1460", "box": [1214, 18, 42, 20]}]
        self.floor = {"text": "8/17", "box": [97, 13, 140, 20]}
        self.saved = dict(vars(self.state), updated_at="2026-12-30 19:51:12", last_frame=self.last.name,
                          result="需要处理", phase="等待画面", settlement_requested=False, pid=12132,
                          reason="当前画面连续 35 秒未能识别，已停止并保存截图", start_difficulty="2.75")
        intro = [{"text": "抵达层数-减负层", "box": [97, 13, 140, 20]}]
        (previous / "1-floor0.json").write_text(json.dumps(intro), encoding="utf8")
        self.last.write_text(json.dumps(self.raw), encoding="utf8")
        Image.new("RGB", (1280, 720)).save(self.last.with_suffix(".png"))
        self.check = Mock(return_value=[self.floor, *self.raw])
        self.exited = self.enterContext(patch("agent.custom.utils.ElysianContinuity._process_exited",
                                              return_value=True))

    def resume(self, **changes):
        data = self.saved | changes
        (self.last.parent / "state.json").write_text(json.dumps(data), encoding="utf8")
        return resume_origin(self.output, self.state, ((self.state.floor, 17), 7700, 1460),
                             "遍历", recheck_hud=self.check)

    def test_timeout_rechecks_only_original_image_and_keeps_raw_ocr(self):
        self.assertEqual(self.resume(), ("20261230-194555", True, "2.75", None))
        self.check.assert_called_once_with(self.last.with_suffix(".png"), self.raw)
        self.assertEqual(json.loads(self.last.read_text("utf8")), self.raw)
        for wrong in ([], [dict(self.floor, text="9/17"), *self.raw],
                      [self.floor, self.raw[0], dict(self.raw[1], text="1459")]):
            self.check.return_value = wrong
            self.assertIsNone(self.resume())
        self.check = None
        self.assertIsNone(self.resume())

    def test_timeout_rejects_other_stops_unconfirmed_run_and_conflicting_original_hud(self):
        self.exited.return_value = False
        self.assertIsNone(self.resume())
        self.exited.return_value = True
        for change in (dict(last_frame="1-floor0.json"), dict(settlement_requested=True),
                       dict(reason="未知错误"), dict(phase="战斗"), dict(result="已停止"),
                       dict(updated_at="2026-12-30 19:53:00"), dict(role_verified=False),
                       dict(build_verified=False), dict(role="其他角色"), dict(acquired=["「遍历」的祝福+"])):
            self.assertIsNone(self.resume(**change), change)
        self.state.floor = 17
        self.assertIsNone(self.resume(floor=17))
        self.state.floor = 8
        for items in ([self.raw[0]], [dict(self.raw[0], text="得分7699"), self.raw[1]],
                      [self.raw[0], dict(self.raw[1], text="1461")], [*self.raw, self.floor],
                      [*self.raw, dict(self.floor, text="直接结算")]):
            self.last.write_text(json.dumps(items), encoding="utf8")
            self.assertIsNone(self.resume())
        self.last.write_text(json.dumps(self.raw), encoding="utf8")
        self.last.with_suffix(".png").unlink()
        self.assertIsNone(self.resume())
        self.check.assert_not_called()


class ReducedEntryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.task = jsonc.loads((ASSETS / "tasks/周常/往世乐土.json").read_text(encoding="utf-8"))

    def load(self, controller="桌面端"):
        self.resource = Resource()
        self.assertTrue(self.resource.post_bundle(ASSETS / "resource/base").wait().status.succeeded)
        if controller == "桌面端":
            self.assertTrue(self.resource.post_bundle(ASSETS / "resource/resource_win32").wait().status.succeeded)

    def select(self, option, value):
        case = next(c for c in self.task["option"][option]["cases"] if c["name"] == value)
        self.assertTrue(self.resource.override_pipeline(case["pipeline_override"]))

    def routes(self, name):
        return [item["name"] for item in self.resource.get_node_data(name)["next"]]

    def params(self, name):
        return self.resource.get_node_data(name)["action"]["param"]["custom_action_param"]

    def test_new_run_switches_back_to_normal_on_both_controllers(self):
        self.assertIn(OPTION, self.task["task"][0]["option"])
        field = self.task["option"][OPTION]
        self.assertEqual(field["default_case"], "普通战斗")
        for controller in ("桌面端", "安卓端"):
            self.assertIn(controller, field["controller"])
            self.load(controller)
            self.assertIs(self.params(CONFIG)["prefer_reduced"], False)
            self.assertFalse(self.resource.get_node_data("乐土关内-角色配置")["enabled"])
            self.assertTrue(ElysianConfigure().run(self.resource, None))
            self.assertEqual(self.routes(DEEP)[3:], [NORMAL])
            self.select(OPTION, "优先减负")
            self.assertFalse(ElysianConfigure().run(self.resource, None))
            self.assertEqual(self.routes(DEEP)[3:], [NORMAL])
            self.select("往世乐土-关内角色", "窈窕谍影")
            self.select("往世乐土-战前增益选择", "仅最后两条")
            for mode in ("优先减负", "普通战斗"):
                with self.subTest(controller=controller, mode=mode):
                    self.select(OPTION, mode)
                    reduced = mode == "优先减负"
                    self.assertIs(self.params(CONFIG)["prefer_reduced"], reduced)
                    self.assertTrue(ElysianConfigure().run(self.resource, None))
                    sync = "乐土战前-同步增益"
                    buttons = [REDUCED, REDUCED + "-文字", NORMAL] if reduced else [NORMAL]
                    self.assertEqual(self.routes(DEEP), [EFFECTS, sync, "往世乐土-已进入三位导航界面", *buttons])
                    jumps = [item["jump_back"] for item in self.resource.get_node_data(DEEP)["next"]]
                    self.assertEqual(jumps, [True, False, False] + ([False, False] if reduced else []) + [True])
                    self.assertIn(DEEP, self.routes(ENTRY))
                    self.assertEqual(self.routes(ENTRY)[:3], [STAGE, PENDING, EFFECTS])
                    self.assertEqual(self.routes(PENDING), [RESUME])
                    self.assertEqual(self.routes(RESUME), [STAGE])
                    self.assertEqual(self.routes(sync), [DEEP])

    def test_optional_progress_node_uses_bound_resource_without_probing_missing_data(self):
        self.load()
        tw = "往世乐土-未完成进度检测"
        context = SimpleNamespace(tasker=SimpleNamespace(resource=self.resource), get_node_data=Mock())
        self.assertFalse(has_resource_node(context, tw))
        self.assertTrue(self.resource.post_bundle(ASSETS / "resource/resource_tw").wait().status.succeeded)
        self.assertTrue(has_resource_node(context, tw))
        context.get_node_data.assert_not_called()
        legacy = SimpleNamespace(get_node_data=Mock(return_value={"action": "DoNothing"}))
        self.assertTrue(has_resource_node(legacy, tw))
        legacy.get_node_data.assert_called_once_with(tw)

    def test_traditional_progress_is_preserved_with_or_without_a_role(self):
        self.load()
        self.assertTrue(self.resource.post_bundle(ASSETS / "resource/resource_tw").wait().status.succeeded)
        tw = "往世乐土-未完成进度检测"
        self.assertTrue(ElysianConfigure().run(self.resource, None))
        for node in (PENDING, tw):
            self.assertEqual(self.resource.get_node_data(node)["action"]["type"], "DoNothing")
            self.assertEqual(self.routes(node), ["乐土关内-失败停止"])
        self.select("往世乐土-关内角色", "窈窕谍影")
        self.select(OPTION, "优先减负")
        self.assertTrue(ElysianConfigure().run(self.resource, None))
        self.assertEqual(self.resource.get_node_data(tw)["action"]["type"], "DoNothing")
        self.assertEqual(self.routes(tw), [RESUME])
        self.assertIn("^繼續挑戰$", self.resource.get_node_data(RESUME)["recognition"]["param"]["expected"])
        self.assertEqual(self.routes(RESUME), [STAGE])

    def test_returning_from_trial_restores_rewards_and_stage_messages(self):
        self.load()
        original = self.resource.get_node_data(STAGE)
        self.select("往世乐土-关内角色", "窈窕谍影")
        self.select(OPTION, "优先减负")
        self.select("往世乐土-试跑范围", "前三层后首店即停")
        self.assertTrue(ElysianConfigure().run(self.resource, None))
        self.assertEqual(self.routes(STAGE), [])
        self.select("往世乐土-试跑范围", "完整流程")
        self.assertTrue(ElysianConfigure().run(self.resource, None))
        restored = self.resource.get_node_data(STAGE)
        self.assertEqual(restored["next"], original["next"])
        self.assertEqual(restored["focus"], original["focus"])
        self.assertIn(DEEP, self.routes(ENTRY))
        self.assertEqual(self.routes(DEEP)[3:], [REDUCED, REDUCED + "-文字", NORMAL])

    def test_reduced_entry_retries_and_verifies_without_normal_fallback(self):
        self.load()
        for name, kind in ((REDUCED, "TemplateMatch"), (REDUCED + "-文字", "OCR")):
            node = self.resource.get_node_data(name)
            self.assertEqual(node["recognition"]["type"], kind)
            self.assertEqual(node["action"]["type"], "LongPress")
            self.assertEqual(node["action"]["param"]["duration"], 190)
            self.assertEqual(node["max_hit"], 2)
            verify = "往世乐土-确认减负战斗说明"
            self.assertEqual(self.routes(name), [verify, REDUCED, REDUCED + "-文字"])
            self.assertEqual([item["name"] for item in node["on_error"]], ["往世乐土-未确认减负战斗"])
        failed = self.resource.get_node_data("往世乐土-未确认减负战斗")
        self.assertEqual(failed["action"]["type"], "Custom")
        self.assertTrue(failed["action"]["param"]["custom_action_param"]["failure"])
        self.assertEqual(self.routes(verify), ["往世乐土-已进入三位导航界面"])
        self.assertIn("减负战斗说明", self.resource.get_node_data(verify)["recognition"]["param"]["expected"])
        ocr = self.resource.get_node_data(REDUCED + "-文字")["recognition"]["param"]
        self.assertCountEqual(ocr["expected"], ["^减负战斗$", "^減負戰鬥$"])

    def test_only_and_trial_cannot_start_a_new_run(self):
        for option, value, trial in (("往世乐土-接管方式", "仅接管当前局", False),
                                     ("往世乐土-试跑范围", "前三层后首店即停", True)):
            with self.subTest(mode=value):
                self.load()
                self.select(OPTION, "优先减负")
                self.select(option, value)
                self.assertFalse(ElysianConfigure().run(self.resource, None))
                self.select("往世乐土-关内角色", "窈窕谍影")
                self.assertTrue(ElysianConfigure().run(self.resource, None))
                self.assertEqual(self.routes(ENTRY), [STAGE] if trial else [STAGE, PENDING])
                self.assertIs(self.params(STAGE)["trial"], trial)
                self.assertEqual(self.routes(DEEP)[3:], [NORMAL])
                if trial:
                    self.assertEqual(self.routes(STAGE), [])
                else:
                    self.assertEqual(self.routes(PENDING), [RESUME])
                    self.assertEqual(self.routes(RESUME), [STAGE])


class ReducedHudTests(unittest.TestCase):
    def setUp(self):
        r = self.runner = ElysianRun(threading.Event(), Mock(), Mock(), ".")
        r.context = SimpleNamespace(tasker=SimpleNamespace(stopping=False, controller=Mock()))
        r.capture = Mock()
        r.frame = object()
        r.context.run_recognition = Mock()
        r.phase = Mock()
        r.hit = Mock(return_value=None)
        r.click = Mock()
        r.navigate_after_battle = Mock()
        r.combat.run = Mock()
        r.enter_pending = r.pending_signet = r.gate_recovery_phase = None
        r.settlement_requested = r.final_clear = r.final_exit = r.fresh_run = False
        r.state.role_verified = r.state.build_verified = True

    def step(self, label):
        row = SimpleNamespace(text=label, box=[97, 13, 140, 20])
        self.runner.context.run_recognition.return_value = SimpleNamespace(hit=True, all_results=[row])
        self.runner.step()

    def test_reduced_stage_recognition_needs_health_or_score(self):
        r = self.runner
        for label in ("抵达层数-减负层", "抵達層數—減負層"):
            with self.subTest(label=label):
                stage = SimpleNamespace(text=label, box=[97, 13, 140, 20])
                health = SimpleNamespace(text="4144/5848", box=[361, 637, 105, 20])
                r.context.run_recognition.side_effect = [
                    SimpleNamespace(hit=True, all_results=[stage]), SimpleNamespace(hit=False),
                    SimpleNamespace(hit=True, all_results=[stage, health]),
                ]
                argv = SimpleNamespace(image=r.frame)
                self.assertIsNone(ElysianInStage().analyze(r.context, argv))
                self.assertIsNotNone(ElysianInStage().analyze(r.context, argv))

    def test_reduced_intro_is_not_a_card_screen(self):
        r = self.runner
        r.floor_since = time.monotonic()
        r.select_signet = Mock()
        self.step("抵达层数-减负层减负战斗1至7层为减负层，减负层可跳过战斗，直接选择刻印")
        r.phase.assert_called_once_with("等待初始刻印", "等待减负战斗说明消失")
        r.select_signet.assert_not_called()
        r.click.assert_not_called()
        r.navigate_after_battle.assert_not_called()

    def test_shop_entry_does_not_start_an_opening_combo(self):
        r = self.runner
        r.state.floor = r.enter_pending = 8
        r.state.target = "商店"
        r.items = [{"text": "抵达层数-9/17", "box": [97, 13, 140, 20]}]
        r.update_floor()
        r.update_floor()
        self.assertTrue(r.battle_finished)
        self.assertEqual(r.state.floor, 9)
        r.arena = Mock(return_value=True)
        self.step("抵达层数-9/17")
        r.combat.run.assert_not_called()

    def test_stall_approach_cannot_restart_combat_after_three_live_hud_frames(self):
        r = self.runner
        r.items = [{"text": "抵达层数-16/17", "box": [97, 13, 140, 20]}]
        r.update_floor()
        r.update_floor()
        r.combat_args = SimpleNamespace(custom_action_param={})
        r.merchant_steps = 1
        r.battle_finished = True
        r.arena = Mock(return_value=True)
        for _ in range(5):
            self.step("抵达层数-16/17")
        r.combat.run.assert_not_called()
        r.merchant_lost = 4
        for _ in range(3):
            self.step("抵达层数-16/17")
        r.combat.run.assert_called_once()

    def test_reduced_spawn_waits_for_first_signet_before_opening_pause(self):
        r = self.runner
        r.state.role_verified = r.state.build_verified = False
        r.floor_since = time.monotonic()
        self.step("抵达层数-减负层")
        r.phase.assert_called_once_with("等待初始刻印", "等待出生动画和初始专属选择")
        r.click.assert_not_called()
        r.combat.run.assert_not_called()
        r.navigate_after_battle.assert_not_called()

    def test_slow_intro_gives_the_first_choice_time_to_appear(self):
        r = self.runner
        r.state.role_verified = r.state.build_verified = False
        r.floor_since = time.monotonic() - 10
        self.step("抵达层数-减负层减负战斗直接选择刻印")
        self.step("抵达层数-减负层")
        r.phase.assert_called_with("等待初始刻印", "等待出生动画和初始专属选择")
        r.click.assert_not_called()
        r.reduced_intro_at -= 9
        self.step("抵达层数-减负层")
        r.click.assert_called_once_with(43, 36)

    def test_empty_reduced_buff_list_returns_to_wait_for_initial_choice(self):
        r = self.runner
        r.state.build_verified = False
        r.reduced_hud = True
        r.floor_since = time.monotonic() - 12
        r.items = [{"box": [250, 12, 140, 43], "text": "增益列表"},
                   {"box": [330, 150, 166, 37], "text": "善恶明证"}]
        r.text = "增益列表追忆之证善恶明证"
        r.click_text = Mock()
        r.sync_pause()
        r.click_text.assert_called_once_with("返回$", [0, 0, 210, 90], .6)
        self.assertFalse(r.state.build_verified)
        r.floor_since -= 50
        with self.assertRaisesRegex(RunHalt, "45 秒"):
            r.sync_pause()

    def test_reduced_transition_does_not_turn_before_panel_but_floor_seven_can_move(self):
        r = self.runner
        r.state.floor = 2
        self.step("抵达层数-减负层")
        r.navigate_after_battle.assert_not_called()
        r.combat.run.assert_not_called()
        r.state.floor = 7
        self.step("抵达层数-减负层")
        r.navigate_after_battle.assert_called_once()

    def test_reduced_choice_waits_for_confirmed_floor(self):
        r = self.runner
        r.state.floor = 2
        r.reduced_run = True
        r.signet_page = Mock(return_value=True)
        r.select_signet = Mock()
        self.step("第3层")
        r.select_signet.assert_not_called()
        self.step("第3层")
        self.assertEqual(r.state.floor, 3)
        r.select_signet.assert_called_once()

    def signet_frame(self, floor, core, *extra):
        r = self.runner
        r.state.floor = floor
        r.reduced_run = r.battle_finished = True
        title = "「浮生」的刻印" if floor == 6 else "黄金」的刻印"
        prompt = "已获得该英桀的三个刻印，解锁核心刻印" if core else "请选择英桀的刻印"
        rows = [(f"第{floor}层", 174, 42), (title, 518, 93), (prompt, 506, 140),
                ("LShift + 2", 541, 333), ("简略", 1146, 125), *extra]
        r.context.run_recognition.return_value = SimpleNamespace(hit=True, all_results=[
            SimpleNamespace(text=t, box=[x, y, len(t) * 16, 20]) for t, x, y in rows])
        r.step()

    def test_signet_intro_neither_turns_nor_confirms_previous_reward(self):
        r = self.runner
        r.select_signet = Mock()
        r.stop_event.wait = Mock()
        r.pending_signet = pending = ("上一次奖励", "黄金", "上一次奖励")
        # 时序 6 层核心、7 层普通和 7 层核心。最后一帧已出现两张卡的标题。
        cards = (("黄金的咏叹", 637, 197), ("核心", 1186, 198),
                 ("黄金的余音", 637, 349), ("核心", 1186, 352))
        for floor, core, rows in ((6, True, ()), (7, False, ()), (7, True, cards)):
            with self.subTest(floor=floor, core=core):
                self.signet_frame(floor, core, *rows)
                self.assertEqual(r.phase.call_args.args[0], "等待刻印候选")
                self.assertEqual(r.pending_signet, pending)
                r.navigate_after_battle.assert_not_called()
                r.select_signet.assert_not_called()
                r.click.assert_not_called()
        r.pending_signet = None
        self.signet_frame(7, True, *cards, ("选择刻印", 1097, 656))
        r.select_signet.assert_called_once()

    def test_stable_choices_work_even_if_button_ocr_is_missing(self):
        r = self.runner
        r.stop_event.wait = Mock()
        for core, tag in ((True, "核心"), (False, "普通")):
            with self.subTest(core=core):
                r.select_signet = Mock()
                cards = (("黄金的咏叹", 637, 197), (tag, 1186, 198))
                self.signet_frame(7, core, *cards)
                cards += (("黄金的余音", 637, 349), (tag, 1186, 352))
                self.signet_frame(7, core, *cards)
                r.select_signet.assert_not_called()
                self.signet_frame(7, core, *cards)
                r.select_signet.assert_called_once()

    def test_signet_intro_timeout_and_foreground_priority(self):
        r = self.runner
        r.stop_event.wait = Mock()
        r.gate_panel = Mock()
        r.sync_pause = Mock()
        r.select_signet = Mock()
        r.frontend = Mock(return_value=False)
        r.shop = Mock()
        self.signet_frame(7, True, ("请选择下一层", 525, 82), ("传送锚点", 510, 125))
        r.gate_panel.assert_called_once()
        self.signet_frame(7, True, ("往世乐土", 55, 110), ("战况报告", 55, 220), ("状态列表", 55, 330))
        r.sync_pause.assert_called_once()
        self.signet_frame(7, True, ("历史", 55, 30), ("跳过", 1154, 22))
        r.frontend.assert_called_once()
        self.signet_frame(7, True, ("购买刻印", 60, 112), ("升级刻印", 60, 190))
        r.shop.assert_called_once()
        for _ in range(3):
            self.signet_frame(7, False)
        with self.assertRaisesRegex(RunHalt, "刻印候选未稳定"):
            self.signet_frame(7, False)
        r.select_signet.assert_not_called()
        r.navigate_after_battle.assert_not_called()
        r.click.assert_not_called()

    def test_card_animation_never_spends_a_reset(self):
        r = self.runner
        r.items = [{"text": "重置刻印", "box": [850, 648, 123, 38]}]
        r.choice_empty = 0
        r.stop_event.wait = Mock()
        for _ in range(3):
            r.select_signet()
        with self.assertRaisesRegex(RunHalt, "识别不到任何卡片"):
            r.select_signet()
        r.click.assert_not_called()

    def test_reduced_hud_waits_for_two_consistent_seventh_floor_frames(self):
        r = self.runner
        self.step("抵达层数-减负层")
        self.assertTrue(r.reduced_hud)
        self.assertEqual(r.state.floor, 0)
        r.combat.run.assert_not_called()
        self.step("抵达层数-第7层")
        self.assertEqual(r.state.floor, 0)
        self.step("抵达层数-第7层")
        self.assertEqual((r.state.floor, r.state.total), (7, 17))
        self.assertFalse(r.reduced_hud)

    def test_trial_rejects_reduced_hud_before_any_input(self):
        r = self.runner
        r.state.trial = True
        for label in ("抵达层数-减负层", "抵達層數—減負層"):
            with self.subTest(label=label), self.assertRaisesRegex(RunHalt, "普通战斗"):
                self.step(label)
        r.click.assert_not_called()
        r.navigate_after_battle.assert_not_called()
        r.combat.run.assert_not_called()
        self.assertFalse(r.context.tasker.controller.mock_calls)
