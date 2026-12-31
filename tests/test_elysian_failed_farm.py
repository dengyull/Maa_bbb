"""补刷战败已结算后的下一次任务。只使用临时进度文件，不连接游戏。"""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent.custom.action import ElysianMission as mission


class FailedFarmTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(mission, 'ROOT', Path(directory)))
        device = SimpleNamespace(uuid='test-failed-farm')
        self.context = SimpleNamespace(tasker=SimpleNamespace(controller=device))
        self.config = {'role': '时序之律者', 'variant': 'elysian_bianli'}

    def start(self, goal):
        graph = {mission.ENTRY: {'next': [mission.STAGE]},
                 mission.COINS: {'action': {'param': {}}}}
        binding = mission.prepare_resume(self.context, graph, dict(self.config), goal, '2.75', True, ())
        return binding, graph

    def farm(self, goal):
        binding, _ = self.start(goal)
        if goal == 'both':
            mission._save(binding, {}, 'claimed', score=22000, claimed=True, rounds=2, last_score=14000)
        mission.capture_drops(binding, (720, 1000), '2.75')
        runner = SimpleNamespace(final_clear=True, settlement_result_seen=True, clear_score=15400)
        mission.bind_stage(runner, {'mission': binding})
        self.assertTrue(mission.record_failed_farm(binding))
        return binding, runner

    def test_returning_from_failed_farm_requires_another_launch_and_new_balance(self):
        first, runner = self.farm('both')
        for stale in (
            lambda: mission.capture_drops(first, (1000, 1000), '2.75'),
            lambda: mission.bind_stage(SimpleNamespace(), {'mission': first}),
            lambda: mission.milestone({'mission': first, 'mark': 'complete'}),
            runner.on_settled,
        ):
            with self.assertRaises(ValueError):
                stale()
        retry, graph = self.start('both')
        self.assertNotEqual(retry['id'], first['id'])
        self.assertEqual(mission._read(retry)['phase'], 'farm_failed')
        self.assertEqual(graph[mission.COINS]['action']['param']['custom_action_param'],
                         {'step': 'coins', 'original_difficulty': '2.75'})
        targets = graph[mission.ENTRY]['next']
        self.assertIn(mission.COINS, targets)
        for name in (mission.STAGE, mission.CLAIM, mission.PENDING, mission.RESUME):
            self.assertNotIn(name, targets)
        with self.assertRaises(ValueError):
            mission.bind_stage(SimpleNamespace(), {'mission': retry})
        with self.assertRaises(ValueError):
            mission.milestone({'mission': retry, 'mark': 'complete'})
        mission.capture_drops(retry, (720, 1000), '2.75')
        saved = mission._read(retry)
        self.assertEqual(saved['phase'], 'armed')
        self.assertEqual((saved['score'], saved['claimed'], saved['rounds'], saved['last_score'], saved['original']),
                         (22000, True, 2, 14000, '2.75'))
        mission.bind_stage(runner, {'mission': retry})
        runner.on_settled()
        self.assertEqual(mission._read(retry)['rounds'], 3)
        with self.assertRaises(ValueError):
            mission.capture_drops(retry, (720, 1000), '2.75')  # 正常通关后仍须新增掉落

    def test_full_balance_only_completes_after_recheck(self):
        for goal in ('both', 'coins'):
            with self.subTest(goal=goal):
                self.farm(goal)
                binding, _ = self.start(goal)
                mission.capture_drops(binding, (1000, 1000), '2.75')
                self.assertTrue(mission.milestone({'mission': binding, 'mark': 'complete'}))
                state = mission._read(binding)
                self.assertEqual(state['phase'], 'complete')
                self.assertEqual(state.get('rounds', 0), 2 if goal == 'both' else 0)
                self.assertEqual(state.get('score'), 22000 if goal == 'both' else None)

    def test_recheck_rejects_changed_cap_reversal_and_wrong_difficulty(self):
        self.farm('coins')
        binding, _ = self.start('coins')
        for drops, original in (((820, 2000), '2.75'), ((719, 1000), '2.75'), ((820, 1000), '1.75')):
            with self.assertRaises(ValueError):
                mission.capture_drops(binding, drops, original)
        self.assertEqual(mission._read(binding)['phase'], 'farm_failed')
        mission.capture_drops(binding, (820, 1000), '2.75')
        self.assertEqual(mission._read(binding)['drops'], [820, 1000])

    def test_regular_failure_and_unconfirmed_farm_cannot_replace_first_clear(self):
        self.assertFalse(mission.record_failed_farm(None))
        binding, _ = self.start('both')
        self.assertFalse(mission.record_failed_farm(binding))
        self.assertFalse(mission._file(binding).exists())
        mission._save(binding, {}, 'armed', drops=[720, 1000], original='2.75')
        self.assertFalse(mission.record_failed_farm(binding))
        mission._save(binding, {}, 'farm', score=22000, claimed=False, drops=[720, 1000], original='2.75')
        with self.assertRaises(ValueError):
            mission.record_failed_farm(binding)
        self.assertEqual(mission._read(binding)['phase'], 'farm')

    def test_expired_record_cannot_skip_first_clear(self):
        self.farm('both')
        with patch.object(mission.time, 'time', return_value=mission.time.time() + 1801):
            binding, graph = self.start('both')
        self.assertFalse(mission._file(binding).exists())
        self.assertEqual(graph[mission.ENTRY]['next'], [mission.STAGE])
