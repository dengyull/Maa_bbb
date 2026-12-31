"""用真实 Maa 任务上下文串接领奖、补刷、重启后的进度与结束状态。"""
import json
from datetime import datetime
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import jsonc
import numpy as np
from maa.controller import CustomController
from maa.custom_action import CustomAction
from maa.custom_recognition import CustomRecognition
from maa.resource import Resource
from maa.tasker import Tasker

from agent.custom.action import ElysianMission as mission
from agent.custom.action import ElysianPreparation as preparation
from agent.custom.action.ElysianFallback import DISMISS
from agent.custom.action.ElysianIntegration import (
    ElysianConfigure, REWARD_ENDS, COIN_NEXT, action_parameters, DEEP_NODE, TEAM_NODE, DEPLOY_NODE,
)
from agent.custom.action.ElysianMission import CLAIM, COINS, ENTRY, HOME, LOBBY, PENDING, REWARD_PANEL, STAGE


ASSETS = Path(__file__).resolve().parents[1] / "assets"
START = "往世乐土-开始任务层"
DONE = "乐土目标-已完成"
FULL = "乐土币-已满"
BUTTON = "往世乐土-点击减负战斗"
CONFIRM = "往世乐土-确认减负战斗说明"


class Screen(CustomController):
    def connect(self):
        return True

    def request_uuid(self):
        return "mission-test"

    def screencap(self):
        return np.zeros((720, 1280, 3), np.uint8)

    def click(self, x, y):
        return True

    def touch_down(self, *args):
        return True

    def touch_up(self, *args):
        return True


class Sequence(CustomRecognition):
    def analyze(self, context, argv):
        if self.pages and argv.node_name == self.pages[0]:
            self.pages.pop(0)
            return [1, 1, 2, 2]
        return None


class CompletedRoom(CustomAction):
    def run(self, context, argv):
        params = action_parameters(argv)
        self.difficulties.append(params.get("verified_difficulty"))
        runner = SimpleNamespace(final_clear=True, settlement_result_seen=True, clear_score=self.score)
        mission.bind_stage(runner, params)
        if not self.interrupt:
            runner.on_settled()
        return not self.interrupt


class MissionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        root = patch.object(mission, 'ROOT', self.directory)
        root.start()
        self.addCleanup(root.stop)

    def read(self):
        path, = self.directory.glob("elysian-goal-*.json")
        return json.loads(path.read_text(encoding="utf8"))

    def simulate(self, pages, drops=(), *, goal='通关后刷满乐土币', interrupt=False,
                 expected=True, score=22000, schedule=None, skipped=False, role=None):
        resource = Resource()
        for name in ('base', 'resource_win32', 'resource_win32_jp'):
            self.assertTrue(resource.post_bundle(ASSETS/'resource'/name).wait().succeeded)
        gui = jsonc.loads((ASSETS/'tasks/周常/往世乐土.json').read_text(encoding='utf8'))
        values = [('关内角色', role or ('时序之律者' if schedule else '愈生佑翎')), ('运行目标', goal),
                  ('挑战难度', '2.75'), ('减负战斗', '优先减负')]
        if schedule:
            # 模拟 GUI 在一次 post_task 中传入父选项和子选项的合并结果。
            weekly = {}
            for key, selected in [('运行频率', '每周一次'), ('周常日期', schedule)]:
                cases = gui['option']['往世乐土-' + key]['cases']
                weekly.update(next(c for c in cases if c['name'] == selected)['pipeline_override'])
        for opt, value in values:
            options = gui['option']['往世乐土-'+opt]['cases']
            case = next(c for c in options if c['name'] == value)
            self.assertTrue(resource.override_pipeline(case['pipeline_override']))
        screen = Screen()
        self.assertTrue(screen.post_connection().wait().succeeded)
        stage = CompletedRoom()
        stage.score, stage.interrupt, stage.difficulties = score, interrupt, []
        feed = Sequence()
        feed.pages = list(pages)
        self.assertTrue(resource.register_custom_recognition("Page", feed))
        for n, callback in [('ElysianStage', stage), ('ElysianConfigure', ElysianConfigure()),
                            ('ElysianPreparation', preparation.ElysianPreparation())]:
            self.assertTrue(resource.register_custom_action(n, callback))
        task = Tasker()
        self.assertTrue(task.bind(resource, screen))
        # 用可控的页面命中替代图像识别，保留正式入口、失败处理、任务动态改写与计数。
        names = [STAGE, CLAIM, REWARD_PANEL, *REWARD_ENDS, COINS, mission.LIMIT_CHECK, DEEP_NODE, HOME, LOBBY,
                 PENDING, BUTTON, CONFIRM, TEAM_NODE, DEPLOY_NODE, "往世乐土-总任务层",
                 "往世乐土-已进入往世乐土", "乐土币-保留旧局", "乐土刷级-通用-关卡效果变化",
                 "乐土战前-同步增益", "往世乐土-点击减负战斗-文字", "乐土入口-网络重试",
                 "舰桥-跨日签到页", "乐土币-跨日签到返回", "往世乐土-打完领奖-乐土币刷满了",
                 "往世乐土-未选择任何增益"]
        overrides = {n: {"recognition": {"type": "Custom", "param": {"custom_recognition": "Page"}},
                         "pre_delay": 0, "post_delay": 0, "timeout": 220, "rate_limit": 0} for n in names}
        if schedule:
            overrides.update(weekly)
        for name in (START, ENTRY, COIN_NEXT, FULL, "乐土关内-失败停止"):
            overrides[name] = {"pre_delay": 0, "post_delay": 0, "timeout": 220}
        for n in (*REWARD_ENDS, HOME, BUTTON):
            overrides[n]["action"] = "DoNothing"
        # 按需保留唯一可命中的入口。配置动作从原资源复用主菜单和深层页识别。
        with (patch.object(preparation, 'Logger'), patch.object(preparation, 'read_weekly_drops',
              side_effect=[(v, 1000) for v in drops]), patch.object(preparation, 'choose_armor'),
              patch.object(preparation, 'select_difficulty', side_effect=lambda ui, d: d or '2.75') as difficulty):
            job = task.post_task(START, overrides).wait()
            path = [n.name for n in job.get().nodes]
            self.assertEqual(job.succeeded, expected, (path, feed.pages))
            self.assertFalse(feed.pages, path)
            self.assertEqual(DONE in path, expected and not skipped, path)
            if skipped:
                self.assertEqual(path, [START, ENTRY])
            self.difficulties = [c.args[1] for c in difficulty.call_args_list]
            self.in_stage = stage.difficulties
            return path

    def test_weekly_tuesday_skips_outside_game_day_before_focus_or_resume(self):
        with (patch.object(mission, 'time') as clock,
              patch('agent.custom.action.ElysianIntegration.guard_preparation') as guard):
            for stamp in ('2026-12-22T03:59:59+08:00', '2026-12-23T04:00:00+08:00'):
                clock.time.return_value = datetime.fromisoformat(stamp).timestamp()
                self.simulate([], schedule='周二', skipped=True)
            guard.assert_not_called()
            self.assertEqual(list(self.directory.iterdir()), [])

    def test_weekly_complete_only_after_full_goal_and_bridge_then_skip_even_on_restart(self):
        pages = [STAGE, CLAIM, REWARD_PANEL, REWARD_ENDS[2], LOBBY, COINS, '乐土目标-' + HOME]
        with patch.object(mission, 'time') as clock:
            clock.time.return_value = datetime.fromisoformat('2026-12-22T04:00:00+08:00').timestamp()
            self.simulate([STAGE], interrupt=True, expected=False, schedule='周二')
            self.assertFalse((self.directory / 'elysian-weekly.json').exists())
            self.simulate(pages, [1000], schedule='周二')
            with patch.object(Screen, 'request_uuid', return_value='new-window'):
                clock.time.return_value += 86000
                self.simulate([], schedule='周二', skipped=True)
            self.simulate(pages, [1000])  # 手动任务仍按原目标执行
            clock.time.return_value += 7 * 86400
            self.simulate(pages, [1000], schedule='周二')

    def test_weekly_failed_then_interrupted_then_recovered_on_later_daily_runs(self):
        pages = [STAGE, CLAIM, REWARD_PANEL, REWARD_ENDS[2], LOBBY, COINS, '乐土目标-' + HOME]
        pending = self.directory / mission.WEEKLY_PENDING
        with patch.object(mission, 'time') as clock:
            clock.time.return_value = datetime.fromisoformat('2026-12-29T04:00:00+08:00').timestamp()
            with patch('agent.custom.action.ElysianIntegration.guard_preparation', side_effect=RuntimeError):
                self.simulate([], expected=False, schedule='周二')
            first = json.loads(pending.read_text(encoding='utf8'))
            self.assertEqual(first, {'week': [2026, 53], 'weekday': 2, 'profile': {
                'role': '时序之律者', 'variant': 'elysian_bianli', 'goal': 'both',
                'difficulty': '2.75', 'reduced': True}})
            clock.time.return_value += 86400
            self.simulate([STAGE], expected=False, interrupt=True, schedule='周二')
            self.assertEqual(json.loads(pending.read_text(encoding='utf8')), first)
            with patch.object(Screen, 'request_uuid', return_value='new-window'):
                clock.time.return_value += 86400
                self.simulate(pages, [1000], schedule='周二')
                self.assertFalse(pending.exists())
                self.assertEqual(self.read()['phase'], 'complete')
                self.assertEqual(self.read()['scheduled_week'], [2026, 53])
                # 即使清理待办文件时遇到占用，成功标记也必须阻止重复匹配。
                pending.write_text(json.dumps(first), encoding='utf8')
                self.simulate([], schedule='周二', skipped=True)
                clock.time.return_value += 86400
                self.simulate([], schedule='周二', skipped=True)

    def test_weekly_relaunch_checks_score_before_farming_without_another_clear(self):
        def stop_after_read(*args, **kwargs):
            mission.capture_drops(*args, **kwargs)
            raise RuntimeError("已保存补刷基线，中断任务")

        launch = [STAGE, CLAIM, REWARD_PANEL, REWARD_ENDS[2], LOBBY, COINS]
        finish = [COINS, DEEP_NODE, BUTTON, CONFIRM, TEAM_NODE, DEPLOY_NODE, STAGE, LOBBY,
                  COINS, '乐土目标-' + HOME]
        with (patch.object(mission, 'time') as clock, patch.object(mission, 'win32_hwnd', return_value=1),
              patch('agent.custom.action.ElysianIntegration.return_to_bridge'),
              patch.object(preparation, 'verify_weekly_score') as verify):
            clock.time.return_value = datetime.fromisoformat('2026-12-29T10:00:00+08:00').timestamp()
            with patch.object(preparation, 'capture_drops', side_effect=stop_after_read):
                self.simulate(launch, [305], expected=False, schedule='周二')
            self.assertEqual(self.read()['phase'], 'armed')
            clock.time.return_value += 86400
            with patch.object(Screen, 'request_uuid', return_value='new-window'):
                verify.side_effect = RuntimeError('本周最高分不匹配')
                self.simulate([COINS], [305], expected=False, schedule='周二')
                self.assertFalse((self.directory / 'elysian-weekly.json').exists())
                self.assertEqual(self.read()['phase'], 'armed')
                self.assertFalse(self.difficulties)
                verify.side_effect = None
                path = self.simulate(finish, [305, 1000], score=15400, schedule='周二')
                self.assertNotIn(CLAIM, path)
                self.assertEqual(self.in_stage, ["1.75"])
                self.assertEqual(verify.call_count, 2)
                self.assertEqual(verify.call_args.args[1], 22000)
                self.assertEqual(self.read()['score'], 22000)
                self.assertEqual(self.read()['phase'], 'complete')
                self.simulate([], schedule='周二', skipped=True)

    def test_relaunch_before_claim_cannot_start_another_high_stage(self):
        with (patch.object(mission, 'time') as clock, patch.object(mission, 'win32_hwnd', return_value=1),
              patch.object(preparation, 'verify_weekly_score') as verify):
            clock.time.return_value = datetime.fromisoformat('2026-12-29T10:00:00+08:00').timestamp()
            self.seed_desktop_weekly('rewards')
            clock.time.return_value += 86400
            path = self.simulate([REWARD_PANEL, REWARD_ENDS[2], LOBBY, COINS, '乐土目标-' + HOME],
                                 [1000], schedule='周二')
            self.assertNotIn(STAGE, path)
            verify.assert_called_once()
            self.assertNotIn('verify_score', self.read())

    def test_second_interruption_during_farm_cannot_drop_pending_score_check(self):
        with (patch.object(mission, 'time') as clock, patch.object(mission, 'win32_hwnd', return_value=1),
              patch('agent.custom.action.ElysianIntegration.return_to_bridge'),
              patch.object(preparation, 'verify_weekly_score') as verify):
            clock.time.return_value = datetime.fromisoformat('2026-12-29T10:00:00+08:00').timestamp()
            self.seed_desktop_weekly('farm', claimed=True, original='2.75', drops=[305, 1000])
            clock.time.return_value += 86400
            self.simulate([STAGE], expected=False, interrupt=True, schedule='周二')
            self.assertEqual(self.read()['verify_score'], 22000)
            self.simulate([STAGE, LOBBY, COINS, '乐土目标-' + HOME], [1000], score=15400, schedule='周二')
            verify.assert_called_once()
            self.assertEqual(self.read()['score'], 22000)
            self.assertNotIn('verify_score', self.read())

    def seed_desktop_weekly(self, phase, **data):
        profile = dict(role='时序之律者', variant='elysian_bianli', goal='both', difficulty='2.75', reduced=True)
        week, _ = mission.weekly_plan(2, profile)
        binding = mission._binding(None, profile, 'both', '2.75', True, device='weekly:win32')
        binding.update(session='old-window', scheduled_week=week)
        mission._save(binding, {}, phase, score=22000, **data)

    def test_short_manual_finish_also_marks_matching_weekly_done(self):
        with (patch.object(mission, 'time') as clock, patch.object(mission, 'win32_hwnd', return_value=1)):
            clock.time.return_value = datetime.fromisoformat('2026-12-29T10:00:00+08:00').timestamp()
            with (patch('agent.custom.action.ElysianIntegration.return_to_bridge'),
                  patch.object(preparation, 'capture_drops', side_effect=RuntimeError('尚未保存补刷基线'))):
                self.simulate([STAGE, CLAIM, REWARD_PANEL, REWARD_ENDS[2], LOBBY, COINS],
                              [305], expected=False, schedule='周二')
            self.simulate([COINS, '乐土目标-' + HOME], [1000], role='时序之律者')
            self.assertFalse((self.directory / mission.WEEKLY_PENDING).exists())
            clock.time.return_value += 86400
            self.simulate([], schedule='周二', skipped=True)

    def test_weekly_retry_requires_same_settings_attempt_and_server_week(self):
        profile = dict(role='时序之律者', variant='elysian_bianli', goal='both',
                       difficulty='2.75', reduced=True)
        with patch.object(mission, 'time') as clock:
            clock.time.return_value = datetime.fromisoformat('2026-12-29T04:00:00+08:00').timestamp()
            self.assertEqual(mission.weekly_plan(2, profile)[0], [2026, 53])
            clock.time.return_value = datetime.fromisoformat('2027-01-04T03:59:59+08:00').timestamp()
            self.assertEqual(mission.weekly_plan(2, profile)[0], [2026, 53])
            self.assertIsNone(mission.weekly_plan(3, profile)[0])
            for changed in (dict(goal='clear'), dict(difficulty='1.75'), dict(reduced=False),
                            dict(role='愈生佑翎'), dict(variant='other')):
                self.assertIsNone(mission.weekly_plan(2, dict(profile, **changed))[0])
            clock.time.return_value += 1
            self.assertIsNone(mission.weekly_plan(2, profile)[0])
            clock.time.return_value += 2 * 86400
            self.assertIsNone(mission.weekly_plan(2, profile)[0])

    def test_weekly_day_choice_and_reset_boundary(self):
        gui = jsonc.loads((ASSETS/'tasks/周常/往世乐土.json').read_text(encoding='utf8'))
        self.assertIn('往世乐土-运行频率', gui['task'][0]['option'])
        schedule = gui['option']['往世乐土-运行频率']
        weekly = next(case for case in schedule['cases'] if case['name'] == '每周一次')
        self.assertEqual(weekly['option'], ['往世乐土-周常日期'])
        day = gui['option']['往世乐土-周常日期']
        self.assertEqual(day['default_case'], '周二')
        with patch.object(mission, 'time') as clock:
            clock.time.return_value = datetime.fromisoformat('2026-12-21T04:00:00+08:00').timestamp()
            self.simulate([COINS, '乐土目标-' + HOME], [1000], goal='仅刷满乐土币', schedule='周一')
            for bad in (True, 0, 8, None, '2'):
                with self.assertRaises(ValueError):
                    mission.weekly_plan(bad)

    def test_weekly_write_failure_keeps_completed_combat_and_cannot_mark_next_week(self):
        tuesday = datetime.fromisoformat('2026-12-22T10:00:00+08:00').timestamp()
        binding = dict(self.seed(), scheduled_week=list(mission._week(tuesday)))
        params = {"mission": binding, "mark": "complete"}
        with patch.object(mission, 'time') as clock:
            clock.time.return_value = tuesday
            mission._save(binding, {}, 'full', score=22000, claimed=True, drops=[1000, 1000])
            with patch.object(mission, '_write_snapshot', side_effect=OSError("不可写")):
                with self.assertRaises(OSError):
                    mission.milestone(params)
            self.assertEqual(mission._read(binding, resume=True)["phase"], "full")
            clock.time.return_value += 7 * 86400
            self.assertTrue(mission.milestone(params))
            self.assertFalse((self.directory / "elysian-weekly.json").exists())

    def test_both_rewards_then_check_even_if_full(self):
        for end in REWARD_ENDS:
            with self.subTest(end=end):
                path = self.simulate([STAGE, CLAIM, REWARD_PANEL, end, LOBBY, COINS, '乐土目标-'+HOME], [1000])
                self.assertLess(path.index(end), path.index(COINS))
                self.assertEqual(path.count(STAGE), 1)
                self.assertEqual(self.read()['phase'], 'complete')

    def test_clear_without_coin_check(self):
        path = self.simulate([STAGE, CLAIM, REWARD_PANEL, REWARD_ENDS[2], '乐土目标-'+HOME], goal='通关一次')
        self.assertNotIn(COINS, path)

    def test_coins_full_no_stage(self):
        path = self.simulate([COINS,'乐土目标-'+HOME], [1000], goal='仅刷满乐土币')
        self.assertNotIn(STAGE, path)

    def test_signin_is_closed_before_real_bridge_for_every_goal(self):
        rewards = [STAGE, CLAIM, REWARD_PANEL, REWARD_ENDS[2]]
        bridge = '乐土目标-' + HOME
        for goal, start, drops in (
            ('通关一次', rewards, []),
            ('通关后刷满乐土币', [*rewards, DISMISS, LOBBY, COINS], [1000]),
            ('仅刷满乐土币', [COINS], [1000]),
        ):
            with self.subTest(goal=goal):
                path = self.simulate([*start, DISMISS, bridge], drops, goal=goal)
                self.assertEqual(path[-3:], [DISMISS, bridge, DONE])
                self.assertEqual(path.count(DISMISS), start.count(DISMISS) + 1)
                self.assertNotIn('乐土目标-' + mission.SIGNIN, path)

    def test_interrupted_after_settlement_starts_at_rewards(self):
        binding = self.seed()
        mission._save(binding, {}, 'rewards', score=22000)
        path = self.simulate([REWARD_PANEL, REWARD_ENDS[2], LOBBY, COINS, '乐土目标-'+HOME], [1000])
        self.assertNotIn(STAGE, path)

    def test_interrupted_farming_resumes_without_repeating_weekly(self):
        binding = self.seed()
        mission._save(binding, {}, 'farm', score=22000, claimed=True, drops=[520,1000], original="2.75")
        path = self.simulate([STAGE, LOBBY, COINS, '乐土目标-'+HOME], [1000], score=14000)
        self.assertNotIn(CLAIM, path)
        self.assertEqual(self.difficulties, ['2.75'])
        self.assertEqual(self.read()['rounds'], 1)

    def test_resume_from_open_limit_only_runs_low_difficulty_then_restores_original(self):
        mission._save(self.seed(), {}, 'armed', score=22000, claimed=True, drops=[305,1000], original="2.75")
        path = self.simulate([mission.LIMIT_CHECK, DEEP_NODE, BUTTON, CONFIRM, TEAM_NODE, DEPLOY_NODE,
                              STAGE, LOBBY, COINS, '乐土目标-'+HOME], [305, 1000], score=14000)
        self.assertNotIn(CLAIM, path)
        self.assertEqual(self.in_stage, ["1.75"])
        self.assertEqual(self.difficulties, ['1.75', '2.75'])
        self.assertEqual(self.read()['score'], 22000)

    def test_farm_failure_then_same_task_restarted(self):
        first = self.simulate([COINS, DEEP_NODE, BUTTON, CONFIRM, TEAM_NODE, DEPLOY_NODE, STAGE],
                              [750], goal='仅刷满乐土币', interrupt=True, expected=False)
        self.assertNotIn(DONE, first)
        self.assertEqual(self.in_stage, ["1.75"])
        self.assertEqual(self.read()['phase'], 'farm')
        second = self.simulate([STAGE, LOBBY, COINS, '乐土目标-'+HOME], [1000], goal='仅刷满乐土币', score=14000)
        self.assertNotIn(DEPLOY_NODE, second)
        self.assertEqual(self.difficulties, ['2.75'])
        self.assertEqual(self.read()['phase'], 'complete')

    def seed(self):
        controller = SimpleNamespace(uuid="mission-test")
        return mission._binding(SimpleNamespace(tasker=SimpleNamespace(controller=controller)),
                                {"role":"愈生佑翎","variant":"elysian_cheyuan"}, "both","2.75",True)

    def test_incomplete_records_cannot_complete_or_duplicate_rounds(self):
        binding = self.seed()
        with self.assertRaises(ValueError):
            mission.capture_drops(binding, (1000,1000), None)
        mission._save(binding, {}, 'recheck', score=22000, claimed=True, drops=[520,1000], original="2.75")
        for pair in [(520,1000), (450,1000), (1000,2000)]:
            with self.assertRaises(ValueError):
                mission.capture_drops(binding, pair, "2.75")
        with self.assertRaises(ValueError):
            mission.milestone({'mission':binding, 'mark':'complete'})
        with patch.object(mission.time, 'time', return_value=mission.time.time()+1801):
            self.assertFalse(mission._read(binding, resume=True))
        self.assertNotEqual(mission._week(1740340799),mission._week(1740340800))
