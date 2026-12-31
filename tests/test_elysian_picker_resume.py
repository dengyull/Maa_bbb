"""战前中断时核对原主战位，退回深层页后才允许重新走出击流程。"""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
from maa.resource import Resource

from agent.custom.action import ElysianMission as mission
from agent.custom.action import ElysianPreparation as preparation
from agent.custom.action.ElysianIntegration import (
    DEEP_NODE, PICKER_RETURN, PREPARE_FAILED, REDUCED_INFO, TEAM_NODE, TEAM_RETURN,
    picker_checkpoint, restore_preparation,
)
from agent.custom.utils import ElysianRoster as roster


ROLE = "窈窕谍影"


def row(name, x, y):
    return {"text": name, "box": [x, y, 86, 24]}


PICKER = [row(ROLE, 850, 585), row("角色详情", 880, 650), row("确定队伍", 1110, 650)]
TEAM = [row("返回", 25, 14), row("开始战斗", 1030, 651)]
REDUCED = TEAM + [row("1至7层为减负层", 650, 144), row("进入第8层开始战斗", 650, 165)]


class ResumeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.object(mission, "ROOT", Path(tmp.name)))
        self.ctx = SimpleNamespace(tasker=SimpleNamespace(controller=SimpleNamespace(uuid="same")))
        self.options = {"role": ROLE, "variant": "elysian_huashang"}
        self.binding = self.bind()

    def bind(self, difficulty="2.75", goal="both", reduced=True):
        return mission._binding(self.ctx, self.options, goal, difficulty, reduced)

    def test_only_recent_same_setup_allows_reopening_picker(self):
        with patch("time.time", return_value=1_800_000_000):
            picker_checkpoint(self.binding, "save")
            self.assertTrue(picker_checkpoint(self.bind(), "check"))
            for b in (self.bind("1.75"), self.bind(goal="clear"), self.bind(reduced=False)):
                self.assertFalse(picker_checkpoint(b, "check"))
            self.ctx.tasker.controller.uuid = "other"
            self.assertFalse(picker_checkpoint(self.bind(), "check"))
            self.ctx.tasker.controller.uuid = "same"
            self.options["role"] = "时序之律者"
            self.assertFalse(picker_checkpoint(self.bind(), "check"))
        with patch("time.time", return_value=1_800_001_800):
            self.assertFalse(picker_checkpoint(self.binding, "check"))

    def test_recovery_returns_to_difficulty_without_exposing_deploy(self):
        resource = Resource()
        self.assertTrue(resource.post_bundle(Path(__file__).resolve().parents[1]/"assets/resource/base").wait().succeeded)
        for saved in (False, True):
            if saved:
                picker_checkpoint(self.binding, "save")
            nodes = {mission.ENTRY: {"next": [mission.PENDING, TEAM_NODE, DEEP_NODE]}}
            restore_preparation(nodes, self.binding)
            self.assertTrue(resource.override_pipeline(nodes))
            names = [r["name"] for r in resource.get_node_data(mission.ENTRY)["next"]]
            self.assertEqual(PICKER_RETURN in names, saved)
            self.assertLess(names.index(TEAM_RETURN), names.index(TEAM_NODE))
            for name in (TEAM_RETURN, PICKER_RETURN) if saved else (TEAM_RETURN,):
                n = resource.get_node_data(name)
                self.assertEqual([r["name"] for r in n["next"]], [DEEP_NODE])
                self.assertEqual([r["name"] for r in n["on_error"]], [PREPARE_FAILED])
                self.assertEqual(n["max_hit"], 1)
        for original in ([mission.STAGE], [mission.OLD, mission.CLAIM],
                         [mission.STAGE, mission.PENDING, mission.COINS], [mission.COINS]):
            nodes = {mission.ENTRY: {"next": list(original)}}
            restore_preparation(nodes, self.binding)
            self.assertEqual(nodes, {mission.ENTRY: {"next": original}})

    def ui(self, rows, title=False):
        ui = Mock()
        ui.frame = np.zeros((720, 1280, 3), np.uint8)
        ui.frame[194:217, 409:503] = 255
        ui.frame[85:106, 490:514] = 255
        ui.capture.return_value = ui.frame
        ui.read.return_value = rows
        def recognize(n, f):
            return SimpleNamespace(hit=n in (TEAM_NODE, "点击左上角返回") or (n == REDUCED_INFO and title),
                                   box=[18, 17, 84, 34])
        ui.context.run_recognition.side_effect = recognize
        return ui

    def test_no_input_on_different_armor_or_stale_selection(self):
        for second in (TEAM, PICKER[:2], [row("时序之律者", 848, 588)] + PICKER[1:]):
            ui = self.ui(PICKER)
            ui.read.side_effect = [PICKER, second]
            with patch.object(roster, "portrait_name", return_value=ROLE), self.assertRaises(RuntimeError):
                roster.return_to_deep(ui, ROLE, True)
            ui.tap.assert_not_called()
        ui = self.ui(PICKER)
        with patch.object(roster, "portrait_name", return_value="时序之律者"), self.assertRaises(RuntimeError):
            roster.return_to_deep(ui, ROLE, True)
        ui.tap.assert_not_called()

    def test_only_reduced_team_is_allowed_to_go_back(self):
        for rows in (TEAM, REDUCED[1:], REDUCED[:-1]):
            ui = self.ui(rows)
            with self.assertRaises(RuntimeError):
                roster.return_to_deep(ui, ROLE, False)
            ui.tap.assert_not_called()
        for rows, title in ((TEAM, True), (REDUCED, False)):
            ui = self.ui(rows, title)
            roster.return_to_deep(ui, ROLE, False)
            ui.tap.assert_called_once_with(60, 34, 1.4)

    def test_verified_picker_confirms_once_and_returns_without_clicking_start(self):
        ui = self.ui(PICKER)
        ui.read.side_effect = [PICKER] * 3 + [REDUCED] * 2
        with patch.object(roster, "portrait_name", return_value=ROLE):
            roster.return_to_deep(ui, ROLE, True)
        self.assertEqual([args.args[:2] for args in ui.tap.call_args_list], [(1164, 667), (60, 34)])

    def test_interrupted_picker_retains_record_until_successful_resume(self):
        context = Mock()
        context.tasker.stopping = False
        context.get_hit_count.return_value = 1
        stage = dict(self.options, mission=self.binding)
        action = preparation.ElysianPreparation()
        team = SimpleNamespace(custom_action_param=dict(step="team", verified=True, role=ROLE))
        resume = SimpleNamespace(custom_action_param=dict(step="return_picker"))
        with (patch.object(preparation, "Logger"), patch.object(preparation, "setting", return_value=stage),
              patch.object(preparation, "choose_armor", side_effect=RuntimeError("停止")),
              patch.object(preparation, "return_to_deep") as back):
            self.assertFalse(action.run(context, resume))
            back.assert_not_called()
            self.assertFalse(action.run(context, team))
            self.assertTrue(picker_checkpoint(self.binding, "check"))
            self.assertTrue(action.run(context, resume))
            back.assert_called_once()
            self.assertFalse(picker_checkpoint(self.binding, "check"))
