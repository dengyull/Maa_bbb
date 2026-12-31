"""回放关内身份核验、低分结算和重试后的来源核对。所有输入均为模拟。"""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from agent.custom.action.ElysianRun import (
    ElysianPause, ElysianRun, RunHalt, normalize_stage_text, pending_settlement,
)
from agent.custom.utils.ElysianContinuity import hud_identity, resume_origin
from agent.custom.utils.ElysianDifficulty import DIFFICULTIES
from agent.custom.utils.ElysianPolicy import RunState


def row(text, x, y):
    return {"text": text, "box": [x, y, 90, 20]}


def hud(floor, score, coins=573):
    total = 18 if floor == 18 else 17
    return [row(f"抵达层数-{floor}/{total}", 95, 17), row(f"得分{score}", 50, 95),
            row(str(coins), 1210, 20)]


def result(score, difficulty="终尽", reduced=True):
    return [row("挑战结束（减负战斗）" if reduced else "挑战成功", 595, 130),
            row("到达层数", 398, 193), row("18", 410, 228), row("挑战积分", 1058, 193),
            row(str(score), 1058, 227), row(difficulty, 632, 225), row("点击空白处关闭界面", 540, 614)]


PAUSE = [row("战况报告", 40, 210), row("状态列表", 40, 645), row("往世乐土", 40, 131),
         row("放弃并结算", 390, 645), row("继续战斗", 920, 645)]
CONFIRM = [row("是否放弃并结算本次挑战", 390, 350), row("放弃", 420, 460)]
LOBBY = [row("命定的歧路", 1080, 180), row("深层序列", 1020, 100)]


class StageGuardTests(unittest.TestCase):
    def test_stop_releases_input_without_clicking_another_app(self):
        for desktop, focused, click in ((True, False, False), (True, True, True), (False, False, True)):
            with self.subTest(desktop=desktop, focused=focused), \
                    patch("agent.custom.action.ElysianRun.DesktopInput.available", return_value=desktop), \
                    patch("agent.custom.action.DesktopExit.game_window", return_value=100), \
                    patch("agent.custom.action.DesktopExit.focused", return_value=focused):
                ctx = Mock()
                controller = ctx.tasker.controller
                controller.post_click.return_value.wait.return_value.succeeded = True
                ctx.run_recognition.return_value.hit = True
                self.assertEqual(ElysianPause().run(ctx, None), click)
                controller.post_touch_up.assert_called_once_with()
                if click:
                    controller.post_click.assert_called_once_with(43, 36)
                else:
                    controller.post_click.assert_not_called()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.clock = time.monotonic()
        clock = patch("agent.custom.action.ElysianRun.time.monotonic", side_effect=lambda: self.clock)
        clock.start()
        self.addCleanup(clock.stop)

    def runner(self):
        r = ElysianRun(threading.Event(), Mock(), Mock(), self.root)
        r.state = RunState(role="逆命魔龙·降临！", variant="elysian_coraliedragon")
        r.context = SimpleNamespace(tasker=SimpleNamespace(stopping=False, controller=Mock()))
        r.output = self.root / "20261216-164411"
        r.output.mkdir(exist_ok=True)
        r.read = r.hit = Mock(return_value=None)
        r.click = Mock(return_value=True)
        r.swipe = r.navigate = r.stop_event.wait = Mock()
        r.arena = Mock(return_value=False)
        r.detail_attempts = r.settlement_animation_waits = r.build_scrolls = r.wait_stuck = 0
        r.build_signature = ""
        r.fresh_run = r.reduced_hud = False
        r.progress_at = r.floor_since = self.clock
        r.enter_pending = r.pending_signet = r.gate_recovery_phase = None
        r.checkpoint = self.root / "pending.json"
        return r

    def frame(self, r, items):
        self.clock += 3
        r.items = items
        r.text = normalize_stage_text("".join(i["text"] for i in items))

    def step(self, r, items):
        self.frame(r, items)
        r.step()

    def extra(self, r):
        for _ in range(2):
            self.step(r, hud(18, 22000))
        self.assertEqual(r.state.floor, 18)
        self.assertFalse(r.final_exit or r.final_clear)
        self.step(r, PAUSE)
        self.assertFalse(r.state.role_verified)
        self.assertEqual(r.click.call_args.args[:2], (85, 655))

    def test_other_armor_at_high_score_never_confirms(self):
        r = self.runner()
        self.extra(r)
        with self.assertRaisesRegex(RunHalt, "状态列表中的角色"):
            self.step(r, PAUSE + [row("状态列表", 340, 35), row("时序之律者", 260, 112)])
        with self.assertRaisesRegex(RunHalt, "放弃确认框"):
            self.step(r, CONFIRM)
        self.assertFalse(r.settlement_requested or r.checkpoint.exists())
        self.assertEqual(r.click.call_count, 2)

    def test_resume_requires_matching_armor_signet_and_rechecked_score(self):
        r = self.runner()
        self.extra(r)
        self.step(r, PAUSE + [row("状态列表", 340, 35), row(r.state.role, 260, 112)])
        self.assertTrue(r.state.role_verified)
        self.assertFalse(r.final_exit or r.state.build_verified)
        self.step(r, PAUSE + [row("增益列表", 260, 21), row("「狩焰」的祝福+", 330, 502)])
        self.assertTrue(r.state.build_verified)
        self.assertFalse(r.final_exit)
        self.step(r, hud(18, 22000))
        self.assertTrue(r.final_exit)
        self.step(r, PAUSE)
        self.assertEqual(r.click.call_args.args[:2], (435, 655))
        with self.assertRaisesRegex(RunHalt, "积分不符"):
            self.step(r, CONFIRM + hud(18, 19800))
        self.assertFalse(r.settlement_requested or r.checkpoint.exists())
        self.step(r, CONFIRM + hud(18, 22000))
        self.assertTrue(r.settlement_requested and r.checkpoint.exists())

    def test_high_score_never_uses_unverified_build_or_changed_score(self):
        r = self.runner()
        self.extra(r)
        self.step(r, PAUSE + [row("状态列表", 340, 35), row(r.state.role, 260, 112)])
        self.step(r, PAUSE + [row("增益列表", 260, 21), row("「遍历」的祝福+", 330, 502)])
        with self.assertRaisesRegex(RunHalt, "未在已获刻印"):
            self.step(r, PAUSE + [row("增益列表", 260, 21), row("「遍历」的祝福+", 330, 502)])
        self.assertFalse(r.final_exit)
        with self.assertRaisesRegex(RunHalt, "积分不一致"):
            self.step(r, hud(18, 19800))

    def test_low_score_requires_verified_multiplier_and_boss_increase(self):
        for difficulty, before, after in (("", 10850, 14000), ("1", 10850, 14000),
                                          ("1.75", 14000, 14000), ("1.75", 10850, 14001),
                                          ("2.75", 10850, 14000), ("1.75", 15200, 14000)):
            with self.subTest(difficulty=difficulty, before=before, after=after):
                r = self.runner()
                r.state.floor = 17
                r.state.role_verified = r.state.build_verified = True
                r.verified_difficulty = difficulty
                self.frame(r, hud(17, before))
                r.update_floor()
                self.frame(r, hud(17, after))
                r.navigate_after_battle()
                self.assertFalse(r.final_clear or r.final_exit)
                r.click.assert_not_called()

    def test_ordinary_and_reduced_low_scores_need_same_score_through_room_and_result(self):
        for difficulty in ("1", "1.5", "1.75", "2"):
            for reduced in (False, True):
                with self.subTest(difficulty=difficulty, reduced=reduced):
                    r = self.runner()
                    r.verified_difficulty = difficulty
                    r.state.floor = 17
                    r.state.role_verified = r.state.build_verified = True
                    r.reduced_run = reduced
                    score = int(float(difficulty) * (8000 if reduced else 8800))
                    self.frame(r, hud(17, int(float(difficulty) * 6200)))
                    r.update_floor()
                    self.frame(r, hud(17, score))
                    r.navigate_after_battle()
                    self.assertTrue(r.final_clear)
                    r.final_gate_clicked = True
                    for _ in range(2):
                        self.step(r, hud(18, score + 1))
                    self.assertFalse(r.final_exit)
                    self.step(r, hud(18, score))
                    self.assertTrue(r.final_exit)
                    self.step(r, CONFIRM)
                    record = pending_settlement(r.checkpoint, r.state.role, r.state.variant)
                    self.assertEqual(record["verified_difficulty"], difficulty)
                    self.step(r, result(score, "终尽", reduced))
                    self.assertFalse(r.settlement_result_seen)
                    self.step(r, result(score + 1, DIFFICULTIES[difficulty], reduced))
                    self.assertFalse(r.settlement_result_seen)
                    self.step(r, result(score, DIFFICULTIES[difficulty], reduced))
                    self.assertTrue(r.settlement_result_seen)
                    with self.assertRaisesRegex(RunHalt, "已完成"):
                        self.step(r, LOBBY)
                    self.assertEqual(r.state.result, "通关")

    def test_unseen_result_survives_blank_and_lobby_before_score(self):
        r = self.runner()
        r.state.floor = r.state.total = 18
        r.state.role_verified = r.state.build_verified = True
        r.clear_score = 12000
        r.verified_difficulty = "1.5"
        r.save_settlement()
        r = self.runner()
        r.pending_settlement = pending_settlement(r.checkpoint, r.state.role, r.state.variant)
        for rows in ([], LOBBY, [row("挑战积分", 1058, 193)]):
            self.step(r, rows)
            self.assertTrue(r.pending_settlement)
            self.assertFalse(r.settlement_result_seen)
            r.click.assert_not_called()
        self.step(r, result(12000, "死荫", False))
        self.assertTrue(r.settlement_result_seen)
        self.assertEqual(r.verified_difficulty, "1.5")
        self.assertTrue(pending_settlement(r.checkpoint, r.state.role, r.state.variant)["result_seen"])
        r.on_settled = Mock(side_effect=lambda: self.assertTrue(r.checkpoint.exists()))
        r.click.reset_mock()
        self.step(r, LOBBY + [row("锈蚀之徽掉落已达上限", 440, 320), row("确认", 590, 465)])
        self.assertEqual(r.click.call_args.args[:2], (635, 475))
        r.on_settled.assert_not_called()
        with self.assertRaisesRegex(RunHalt, "已完成"):
            self.step(r, LOBBY)
        r.on_settled.assert_called_once()
        self.assertFalse(r.checkpoint.exists())

    def test_malformed_low_score_checkpoint_cannot_authorize_recovery(self):
        r = self.runner()
        for saved in (None, [], {}, {"role_verified": True, "build_verified": False}):
            record = dict(score=12000, verified_difficulty="1.5", state=saved,
                          requested_at=time.time(), result_seen=True)
            r.checkpoint.write_text(json.dumps(record), encoding="utf8")
            self.assertIsNone(pending_settlement(r.checkpoint, r.state.role, r.state.variant))

    def test_failed_mission_write_preserves_checkpoint(self):
        r = self.runner()
        r.state.floor = r.state.total = 18
        r.final_clear = r.settlement_requested = r.settlement_result_seen = True
        r.clear_score = 22000
        r.save_settlement()
        r.on_settled = Mock(side_effect=OSError("write failed"))
        with self.assertRaisesRegex(OSError, "write failed"):
            self.step(r, LOBBY)
        self.assertTrue(r.checkpoint.exists())
        self.assertNotEqual(r.state.result, "通关")

    def test_retry_page_resume_requires_corresponding_hud_record(self):
        r = self.runner()
        r.state.floor = 10
        r.state.role_verified = r.state.build_verified = True
        r.state.acquired = ["狩焰", "命路·命舛·命刻", "乐园的宣叙"]
        old = self.root / "20261216-164100"
        old.mkdir()
        saved = dict(r.state.to_dict(), updated_at="2026-12-16 16:43:10", result="需要处理",
                     phase="本层战斗失败", floor_defeats=3, last_frame="3-floor10.json",
                     settlement_requested=False, reason="同层连续战败 3 次，已保留本局进度，未计作通关",
                     start_difficulty="1.75")
        defeat = [row("战斗失败", 327, 166), row("装甲强化", 402, 413), row("英桀的刻印", 215, 452)]
        retry = [row("挑战得分", 802, 380), row("重新挑战本层", 790, 646), row("直接结算", 1053, 646)]
        def write(path, data):
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")

        write(old / "state.json", saved)
        write(old / "1-floor1.json", [row("抵达层数-减负层", 97, 14)])
        write(old / "2-floor10.json", hud(10, 5250))
        write(old / "3-floor10.json", defeat)
        write(r.output / "1-floor0.json", defeat)
        write(r.output / "2-floor0.json", retry)
        write(r.output / "3-floor10.json", hud(10, 5250))

        def resume():
            return resume_origin(r.output, r.state, hud_identity(hud(10, 5250)), "狩焰")

        self.assertEqual(resume()[:3], (old.name, True, "1.75"))
        write(old / "3-floor10.json", retry)
        self.assertEqual(resume()[0], old.name)
        write(old / "2-floor10.json", hud(10, 5250, 572))
        self.assertIsNone(resume())
        write(old / "2-floor10.json", hud(10, 5250))
        write(old / "3-floor10.json", retry + CONFIRM)
        self.assertIsNone(resume())
        write(old / "3-floor10.json", defeat)
        for changed in (dict(floor_defeats=1), dict(settlement_requested=True), dict(phase="未知")):
            with self.subTest(changed=changed):
                write(old / "state.json", dict(saved, **changed))
                self.assertIsNone(resume())
