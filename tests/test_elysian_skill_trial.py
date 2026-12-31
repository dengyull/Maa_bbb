"""仅测试工具使用的减负两战出口。"""
from unittest import TestCase
from unittest.mock import Mock, patch

from agent.custom.action.ElysianIntegration import ElysianStage
from agent.custom.action.ElysianRun import RunHalt
from tools.elysian_skill_trial import (
    DEPLOY_NODE, DONE, PENDING, REDUCED_INFO, SkillStage, confirmed_exit,
)


def row(text, x=0, y=0):
    return {"text": text, "box": [x, y, 70, 30]}


class SkillTrialTests(TestCase):
    def test_new_reduced_deployment_required(self):
        ctx = Mock()
        for old, deploy, reduced, routes in ((1, 1, 1, []), (0, 0, 1, []), (0, 2, 1, []),
                                             (0, 1, 0, []), (0, 1, 1, ["领奖"])):
            ctx.get_hit_count.side_effect = {DEPLOY_NODE: deploy, REDUCED_INFO: reduced, PENDING: old}.get
            ctx.get_node_data.return_value = {"next": routes}
            with patch.object(ElysianStage, "run") as inner:
                self.assertFalse(SkillStage().run(ctx, None))
                inner.assert_not_called()
        self.assertNotIn(DONE, ElysianStage.trial_results)

    def test_only_two_distinct_fought_and_rewarded_floors_count(self):
        stage = SkillStage()
        stage.state.role_verified = stage.state.build_verified = True
        with patch.object(ElysianStage, "phase"), patch.object(stage, "finish_skill") as finish:
            for floor, events in ((7, ["已获得刻印"]), (8, ["战斗", "战斗", "已获得刻印", "已获得刻印"]),
                                  (9, ["商店补强", "已获得刻印"]), (10, ["战斗"])):
                stage.state.floor = floor
                for event in events:
                    stage.phase(event)
            stage.navigate_after_battle()
            finish.assert_not_called()
            self.assertEqual(stage.cleared, [8])
            stage.phase("已获得刻印")
            stage.navigate_after_battle()
            finish.assert_called_once_with()
            self.assertEqual(stage.cleared, [8, 10])
            with self.assertRaises(RunHalt):
                stage.navigate_after_battle()
            with self.assertRaises(RunHalt):
                stage.gate_panel()
            stage.state.floor = 11
            with self.assertRaises(RunHalt):
                stage.phase("战斗")

    def test_incomplete_or_unrelated_confirmation_is_not_accepted(self):
        rows = [row("是否放弃并结算本次挑战并返回主界面？"), row("结算后将清空本轮挑战进度"),
                row("抵达层数-9/17", 104, 12), row("放弃", 430, 490), row("再想想", 760, 490)]
        self.assertTrue(confirmed_exit(rows, 9))
        self.assertFalse(confirmed_exit(rows, 10))
        for i in range(len(rows)):
            self.assertFalse(confirmed_exit(rows[:i] + rows[i+1:], 9))
        self.assertFalse(confirmed_exit(rows + [row("需至少通关一层非减负层")], 9))
        self.assertFalse(confirmed_exit(rows + [row("当前挑战进度")], 9))
