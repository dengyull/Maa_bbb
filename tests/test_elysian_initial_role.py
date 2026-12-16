"""只回放首层候选卡，不连接实际控制器。"""
import threading
import unittest
from unittest.mock import Mock

from agent.custom.action.ElysianRun import ElysianRun, RunHalt, initial_exclusive_role, matches_armor


class InitialRoleTests(unittest.TestCase):
    def runner(self, *titles):
        runner = ElysianRun(threading.Event(), Mock(), Mock(), ".")
        runner.phase = Mock()
        runner.click = Mock(return_value=True)
        runner.state.floor = 1
        runner.choice_signature = ""
        runner.exclusive_refresh = 0
        runner.items = [
            {"text": "「真我」的刻印", "box": [521, 97, 240, 38]},
            {"text": "重置刻印", "box": [842, 656, 100, 28]},
        ] + [{"text": f"「{title}」的祝福+", "box": [646, y, 208, 32]}
             for title, y in zip(titles, (195, 349, 501))]
        runner.text = "".join(row["text"] for row in runner.items)
        return runner

    def test_wrong_armor_stops_before_first_reset(self):
        runner = self.runner("本末", "应时", "遍历")
        with self.assertRaisesRegex(RunHalt, "时序之律者.*窈窕谍影.*出战角色"):
            runner.select_signet()
        runner.click.assert_not_called()
        self.assertEqual(runner.exclusive_refresh, 0)

    def test_expected_armor_and_uncertain_rows_still_allow_refresh(self):
        for titles in [("风致", "尽善", "粉黛"), ("本末", "谛观"), ("应时", "应时"),
                       ("应时", "遍历", "尽善"), ("本末", "风致")]:
            with self.subTest(titles=titles):
                runner = self.runner(*titles)
                runner.select_signet()
                runner.click.assert_called_once_with(892, 670, .8)
                self.assertEqual(runner.exclusive_refresh, 1)

    def test_detail_and_non_exclusive_cards_are_not_role_evidence(self):
        rows = [{"text": "「应时」的祝福+", "detail": "「遍历」的祝福+"}, {"text": "谛观+2"}]
        self.assertIsNone(initial_exclusive_role(rows))

    def test_rita_ocr_alias(self):
        self.assertTrue(matches_armor("Lv.80 窈窕课影", "窈窕谍影"))
        self.assertFalse(matches_armor("窈窕课影", "时序之律者"))
