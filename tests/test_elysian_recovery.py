"""关内启动、进程中断和未完成结算的安全边界。"""
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from agent.custom.action.ElysianIntegration import ElysianInStage
from agent.custom.action.ElysianRun import ElysianRun, RunHalt, _write_snapshot, pending_settlement
from agent.custom.utils.ElysianPolicy import RunState


def row(text, x, y):
    return {"text": text, "box": [x, y, 100, 20]}


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        r = self.stage = ElysianRun(threading.Event(), Mock(), Mock(), self.root)
        r.output = self.root
        r.state = RunState(role="逆命魔龙·降临！", variant="elysian_coraliedragon")
        r.read = Mock()
        r.stop_event.wait = Mock()
        r.click = Mock(return_value=True)
        r.hit = Mock(return_value=None)
        r.arena = Mock(return_value=False)
        r.context = SimpleNamespace(tasker=SimpleNamespace(stopping=False, controller=Mock()))
        r.checkpoint = self.root / "settle.json"
        r.final_clear = r.final_exit = r.settlement_requested = r.settlement_result_seen = False
        r.fresh_run = False
        r.progress_at = r.floor_since = time.monotonic()
        r.detail_attempts = r.settlement_animation_waits = 0
        r.enter_pending = r.pending_signet = None
        r.gate_recovery_phase = None
        self.result = [row("挑战结束（减负战斗）", 597, 131), row("到达层数", 398, 193),
                       row("18", 410, 228), row("挑战积分", 1081, 193),
                       row("14000", 1058, 227), row("点击空白处关闭界面", 540, 614)]
        self.lobby = [row("命定的歧路", 1080, 180), row("深层序列", 1020, 100)]
        self.config = dict(role=r.state.role, variant=r.state.variant, trial=False)

    def show(self, rows):
        self.stage.items = rows
        self.stage.text = "".join(i["text"] for i in rows)

    def record(self, seen=False):
        return dict(state=dict(self.stage.state.to_dict(), floor=18, total=18),
                    score=14000, result_seen=seen, requested_at=time.time())

    def analyze(self, rows, record, **changes):
        context = Mock()
        context.get_node_data.return_value = {"custom_action_param": dict(self.config, **changes)}
        context.run_recognition.return_value = SimpleNamespace(
            hit=True, all_results=[SimpleNamespace(**item) for item in rows])
        self.stage.checkpoint.write_text(json.dumps(record), encoding="utf-8")

        def load(path, role, variant):
            self.assertEqual(path.name, "pending-settlement-assistant.json")
            return pending_settlement(self.stage.checkpoint, role, variant)

        with patch("agent.custom.action.ElysianIntegration.pending_settlement", side_effect=load):
            return ElysianInStage().analyze(context, SimpleNamespace(image=object()))

    def test_save_keeps_frame_and_process_and_survives_interrupted_write(self):
        r = self.stage
        self.show([row("抵达层数-10/17", 58, 13)])
        r.frame = np.zeros((12, 16, 3), dtype=np.uint8)
        r.save(True)
        f = self.root / "state.json"
        first = json.loads(f.read_text(encoding="utf8"))
        self.assertEqual(first["pid"], os.getpid())
        self.assertFalse(first["settlement_requested"])
        self.assertEqual(json.loads((self.root / first["last_frame"]).read_text(encoding="utf8")), r.items)
        r.settlement_requested = True
        with patch.object(Path, "replace", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                r.save()
        self.assertEqual(first, json.loads(f.read_text(encoding="utf8")))
        r.save()
        last = json.loads(f.read_text(encoding="utf8"))
        self.assertTrue(last["settlement_requested"])
        self.assertEqual(last["last_frame"], first["last_frame"])

    def test_snapshot_retries_temporary_lock_without_removing_last_state(self):
        path = self.root / "state.json"
        _write_snapshot(path, {"floor": 10})
        replace = Path.replace

        def locked(tmp, target):
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"floor": 10})
            if attempt.call_count <= 2:
                raise PermissionError("sharing violation")
            return replace(tmp, target)

        with patch.object(Path, "replace", autospec=True, side_effect=locked) as attempt, patch("time.sleep") as wait:
            _write_snapshot(path, {"floor": 11})
        self.assertEqual(wait.call_count, 2)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"floor": 11})
        self.assertFalse(path.with_suffix(".tmp").exists())

    def test_snapshot_persistent_lock_raises_after_bounded_retries(self):
        path = self.root / "state.json"
        _write_snapshot(path, {"floor": 10})
        with patch.object(Path, "replace", side_effect=PermissionError("locked")) as attempt, patch("time.sleep") as wait:
            with self.assertRaisesRegex(PermissionError, "locked"):
                _write_snapshot(path, {"floor": 11})
        self.assertEqual(attempt.call_count, 4)
        self.assertEqual(wait.call_count, 3)
        self.assertLess(sum(c.args[0] for c in wait.call_args_list), .5)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"floor": 10})

    def test_restart_at_verified_result_then_restart_at_lobby(self):
        r = self.stage
        record = self.record()
        self.assertEqual(self.analyze(self.result, record).detail["scene"], "settlement")
        self.assertIsNone(self.analyze(self.lobby, record))
        r.pending_settlement = record
        self.show(self.result)
        r.step()
        r.click.assert_called_once_with(640, 650, .8)
        self.assertTrue(r.settlement_result_seen)
        self.assertFalse(r.final_exit)
        saved = pending_settlement(r.checkpoint, r.state.role, r.state.variant)
        self.assertEqual(saved["state"]["floor"], 18)
        self.assertEqual(self.analyze(self.lobby, saved).detail["scene"], "settlement")
        r.state = RunState(role=r.state.role, variant=r.state.variant)
        r.settlement_result_seen = r.settlement_requested = r.final_clear = False
        r.pending_settlement = saved
        self.show(self.lobby)
        with self.assertRaisesRegex(RunHalt, "已完成"):
            r.step()
        self.assertEqual(r.state.result, "通关")
        self.assertFalse(r.checkpoint.exists())
        self.assertEqual(r.click.call_count, 1)

    def test_checkpoint_cannot_close_foreign_result_or_start_a_trial(self):
        matched = self.record(True)
        for record in [dict(matched, score=15400), dict(matched, requested_at=time.time()-601),
                       dict(matched, requested_at=time.time()+60), {}, None, dict(matched, state=[])]:
            self.assertIsNone(self.analyze(self.result + self.lobby, record))
        for changes in [dict(role="其他角色"), dict(variant="其他流派"), dict(trial=True)]:
            self.assertIsNone(self.analyze(self.result, matched, **changes))
        for title in ("是否放弃并结算", "当前挑战进度", "直接结算"):
            self.assertIsNone(self.analyze(self.lobby + [row(title, 500, 400)], matched))
        self.stage.checkpoint.write_text("{", encoding="utf-8")
        self.assertIsNone(pending_settlement(self.stage.checkpoint, self.config["role"], self.config["variant"]))
        self.show(self.result)
        with self.assertRaisesRegex(RunHalt, "保留成绩页"):
            self.stage.step()
        self.stage.click.assert_not_called()

    def test_reduced_label_after_mid_card_restart(self):
        r = self.stage
        r.state.floor = 7
        r.state.role_verified = r.state.build_verified = True
        r.navigate_after_battle = Mock()
        self.show([row("抵达层数-减负层", 96, 13)])
        r.step()
        self.assertTrue(r.reduced_run)
        r.navigate_after_battle.assert_called_once()
        r.reduced_run = False
        r.state.floor = 11
        r.step()
        self.assertFalse(r.reduced_run)

    def test_no_evidence_in_extra_room_never_starts_another_battle(self):
        r = self.stage
        r.state.floor = r.state.total = 18
        r.state.role_verified = r.state.build_verified = True
        r.combat.run = Mock()
        r.arena.return_value = True
        self.show([row("抵达层数-18/18", 96, 13), row("得分14000", 55, 101)])
        with self.assertRaisesRegex(RunHalt, "未确认第 17 层"):
            r.step()
        r.combat.run.assert_not_called()
        r.click.assert_not_called()
