"""减负战斗的跨任务接管证据。"""
import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from agent.custom.action.ElysianRun import ElysianRun
from agent.custom.utils.ElysianContinuity import _process_exited, hud_identity, reduced_origin
from agent.custom.utils.ElysianPolicy import RunState, visit_stall


def hud(score, coins):
    return [{"text": "抵达层数-10/17", "box": [97, 13, 140, 20]},
            {"text": f"得分{score}", "box": [43, 97, 115, 24]},
            {"text": str(coins), "box": [1220, 17, 37, 21]}]


def row(text, x, y):
    return {"text": text, "box": [x, y, 80, 22]}


def shop(coins, title="利齿的「V」", price="229"):
    return [row("购买刻印", 57, 86), row("升级刻印", 58, 152), row("购买刻印", 1098, 656),
            row(str(coins), 1170, 21), row(title, 370, 329), row("普通", 1190, 335),
            row(price, 1153, 397)]


def choice(title="行路漫漫"):
    return [row("请选择英桀的刻印", 506, 140), row("选择刻印", 1097, 656),
            row(title, 636, 197), row("普通", 1189, 198),
            row("玄衣不再", 638, 349), row("普通", 1189, 350)]


class ContinuityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.first = root / "20261215-222954"
        self.second = root / "20261215-223945"
        self.output = root / "20261215-224519"
        self.state = SimpleNamespace(role="逆命魔龙·降临！", variant="elysian_coraliedragon",
                                     floor=10, total=17, trial=False, role_verified=True,
                                     build_verified=True, acquired=["「狩焰」的祝福+", "命路·命舛·命刻", "乐园的宣叙"])
        intro = [{"text": "抵达层数-减负层", "box": [97, 14, 127, 19]}]
        for directory, at, begin, end in (
                (self.first, "22:39:32", intro, hud(5250, 326)),
                (self.second, "22:41:29", hud(5250, 326), hud(5600, 423))):
            directory.mkdir()
            saved = dict(vars(self.state), result="已停止", updated_at=f"2026-12-15 {at}")
            self.write(directory / "state.json", saved)
            self.write(directory / "1-floor0.json", begin)
            self.write(directory / "2-floor10.json", end)

    @staticmethod
    def write(path, data):
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")

    def resume(self, items=None):
        identity = hud_identity(items if items is not None else hud(5600, 423))
        return reduced_origin(self.output, self.state, identity, "狩焰")

    def change_state(self, **fields):
        path = self.second / "state.json"
        self.write(path, dict(json.loads(path.read_text("utf8")), **fields))

    def resume_pause(self, items):
        run = ElysianRun(None, Mock(), Mock(), self.output.parent)
        run.state = RunState(**vars(self.state), shop_after=[7, 15])
        run.output = self.output
        run.resume_identity = hud_identity(items)
        run.final_exit = False
        run.items = [row("增益列表", 260, 15)]
        run.text = "增益列表"
        run.phase = Mock()
        run.click_text = Mock(return_value=True)
        run.sync_pause()
        return run

    def test_interrupted_cutscene_needs_two_identical_combat_frames_and_no_menu(self):
        self.write(self.second / "3-floor10.json", hud(5600, 423))
        self.write(self.second / "4-floor10.json", [row("X", 490, 250)])
        end = self.second / "5-floor10.json"
        self.write(end, [row("K", 390, 350), row("VAD", 400, 30)])
        self.change_state(last_frame=end.name, settlement_requested=False,
                          result="异常停止", phase="等待画面")
        self.assertIsNone(self.resume())
        (self.second / "events.log").write_text(
            "22:41:23 第 10 / 17 层 · 战斗 · 出招\n22:41:26 第 10 / 17 层 · 等待画面 · 切换\n", encoding="utf8")
        self.assertEqual(self.resume(), self.first.name)
        self.assertIsNone(self.resume(hud(5600, 424)))
        self.write(self.second / "3-floor10.json", hud(5600, 424))
        self.assertIsNone(self.resume())
        self.write(self.second / "3-floor10.json", hud(5600, 423))
        self.write(end, [row("是否放弃并结算", 380, 275)])
        self.assertIsNone(self.resume())
        end.unlink()
        end = self.second / "9999999999-floor10.json"
        self.write(end, [])
        self.change_state(last_frame=end.name)
        self.assertIsNone(self.resume())

    def test_resume_after_leaving_ninth_floor_shop_skips_completed_stall(self):
        # 购物后回到战况报告，同层、同分、同余额续接。未离店时不以银币数推断已完成。
        self.state.floor = 9
        items = hud(4900, 773)
        items[0]["text"] = "抵达层数-9/17"
        prior = self.output.parent / "20261215-224300"
        prior.mkdir()
        self.write(prior / "1-floor0.json", [row("抵达层数-减负层", 97, 14)])
        self.write(prior / "2-floor9.json", items)
        self.output.mkdir()
        self.write(self.output / "1-floor0.json", [row(s, 45, 150) for s in ("往世乐土", "战况报告", "状态列表")])
        self.write(self.output / "2-floor9.json", items)
        for visits, done in (([9], True), ([], False), (["9", True, 9.0, 16], False), (None, False)):
            with self.subTest(visits=visits):
                self.write(prior / "state.json", dict(vars(self.state), result="已停止",
                           updated_at="2026-12-15 22:44:00", shop_visits=visits))
                run = self.resume_pause(items)
                self.assertTrue(run.reduced_run)
                self.assertEqual(run.state.shop_visits, [9] if done else [])
                self.assertEqual(run.shop_done, done)
                self.assertEqual(visit_stall(run.state), not done)

    def test_shop_history_merged_only_after_verifying_entire_chain(self):
        saved = self.first / "state.json"
        self.write(saved, dict(json.loads(saved.read_text("utf8")), shop_visits=[9, 9]))
        self.change_state(shop_visits=[])
        run = self.resume_pause(hud(5600, 423))
        self.assertTrue(run.reduced_run)
        self.assertEqual(run.state.shop_visits, [9])
        self.assertFalse(run.shop_done)
        self.change_state(shop_visits=[10])
        self.write(self.second / "1-floor0.json", hud(5250, 325))
        run = self.resume_pause(hud(5600, 423))
        self.assertFalse(run.reduced_run)
        self.assertEqual(run.state.shop_visits, [])
        self.assertFalse(run.shop_done)

    def test_pause_and_abnormal_stop_need_intact_latest_frame_and_no_settlement(self):
        pause = [row(name, 40, 150) for name in ("战况报告", "往世乐土", "状态列表")]
        last = self.second / "3-floor10.json"
        self.write(last, pause)
        interrupted = dict(result="异常停止", last_frame=last.name, settlement_requested=False)
        self.change_state(**interrupted)
        self.assertEqual(self.resume(), self.first.name)
        for fields in ({"settlement_requested": True}, {"last_frame": "2-floor10.json"},
                       {"result": "需要处理"}, {"result": "通关"}, {"result": "未知"}):
            with self.subTest(fields=fields):
                self.change_state(**(interrupted | fields))
                self.assertIsNone(self.resume())
        self.change_state(result="已停止")
        for items in (pause[:-1], [], [row("刻印列表", 500, 15)],
                      hud(5600, 423) + [row("是否放弃并结算本次挑战", 368, 295)]):
            self.write(last, items)
            self.assertIsNone(self.resume())

    def test_running_snapshot_requires_dead_process_and_recent_frame(self):
        self.assertFalse(_process_exited(os.getpid()))
        stamp = int(datetime(2026, 12, 15, 22, 41, 28).timestamp()) * 10**9
        last = self.second / f"{stamp}-floor10.json"
        (self.second / "2-floor10.json").rename(last)
        self.change_state(result="运行中", pid=1234, last_frame=last.name, settlement_requested=False)
        with patch("agent.custom.utils.ElysianContinuity._process_exited", return_value=False) as exited:
            self.assertIsNone(self.resume())
            exited.assert_called_once_with(1234)
            exited.return_value = True
            self.assertEqual(self.resume(), self.first.name)
            self.change_state(updated_at="2026-12-15 22:42:29")
            self.assertIsNone(self.resume())

    def test_shop_must_match_inventory_coins_and_price_history_on_both_sides(self):
        self.write(self.second / "2-floor10.json", hud(5600, 652))
        self.write(self.second / "3-floor10.json", shop(652, "缭乱百花「梅」"))
        self.write(self.second / "4-floor10.json", shop(423))
        self.output.mkdir()
        first = self.output / "1-floor0.json"
        self.write(first, shop(423))
        self.write(self.output / "2-floor0.json", hud(5600, 423))
        self.assertEqual(self.resume(), self.first.name)
        for items in (shop(423, "另一件"), shop(424), shop(423, price="306"), hud(5600, 423)):
            self.write(first, items)
            self.assertIsNone(self.resume())
        self.write(first, shop(423))
        self.write(self.second / "3-floor10.json", shop(652, price="306"))
        self.assertIsNone(self.resume())

    def test_choice_titles_and_hud_must_match_across_restart_and_later_restarts(self):
        self.write(self.second / "3-floor10.json", choice())
        self.output.mkdir()
        first = self.output / "1-floor0.json"
        self.write(first, choice())
        self.write(self.output / "2-floor0.json", hud(5600, 423))
        self.assertEqual(self.resume(), self.first.name)
        self.write(self.output / "state.json", dict(vars(self.state), result="已停止",
                                                    updated_at="2026-12-15 22:46:30"))
        self.output = self.output.with_name("20261215-224800")
        self.assertEqual(self.resume(), self.first.name)
        self.write(first, choice("不同的选项"))
        self.assertIsNone(self.resume())
        self.write(first, choice())
        self.write(self.second / "2-floor10.json", hud(5600, 326))
        self.assertIsNone(self.resume())

    def test_two_restarts_match_reduced_origin_only_when_all_hud_values_match(self):
        self.assertEqual(self.resume(), self.first.name)
        for rows in (hud(5600, 422), hud(5250, 423), hud(5600, 423)[:-1],
                     hud(5600, 423) + hud(5600, 423)[-1:]):
            with self.subTest(rows=rows):
                self.assertIsNone(self.resume(rows))

    def test_no_fallback_to_older_matching_run_after_gap_or_missing_data(self):
        self.write(self.second / "1-floor0.json", hud(5250, 320))
        self.assertIsNone(self.resume())
        self.write(self.second / "1-floor0.json", hud(5250, 326))
        self.write(self.first / "1-floor0.json", hud(5250, 326))
        self.assertIsNone(self.resume())
        (self.second / "state.json").write_text("{", encoding="utf8")
        self.assertIsNone(self.resume())

    def test_extra_room_recovery_needs_full_transition_and_matching_last_hud(self):
        # 进门后第一帧已切换楼层，但任务在下一次层数复核前停止。
        at_gate = hud(14000, 573)
        at_gate[0]["text"] = "抵达层数-17/17"
        at_gate += [{"text": "下一层将与科斯魔作战", "box": [42, 314, 183, 20]},
                    {"text": "前往", "box": [720, 291, 49, 18]}]
        before = hud(10850, 312)
        before[0]["text"] = "抵达层数-17/17"
        extra = hud(14000, 683)
        extra[0]["text"] = "抵达层数-18/18"
        self.output.mkdir()
        saved = dict(vars(self.state), floor=17, result="已停止", updated_at="2026-12-15 23:06:38")
        self.write(self.output / "state.json", saved)
        pause = [{"text": title, "box": [30, 170, 110, 24]}
                 for title in ("战况报告", "往世乐土", "状态列表")]
        for number, items in enumerate([pause, hud(5600, 423), before, at_gate, extra]):
            self.write(self.output / f"{number}-floor17.json", items)
        previous = self.output
        self.output = self.output.with_name("20261215-231000")
        self.state.floor = self.state.total = 18
        self.assertEqual(self.resume(extra), self.first.name)
        for number, changed in ((0, []), (2, at_gate), (3, at_gate[:-1]),
                                (3, [at_gate[0], *hud(13999, 573)[1:], *at_gate[3:]]),
                                (4, [extra[0], *hud(14000, 684)[1:]])):
            with self.subTest(number=number):
                path = previous / f"{number}-floor17.json"
                original = path.read_bytes()
                self.write(path, changed)
                self.assertIsNone(self.resume(extra))
                path.write_bytes(original)

        # 再次从同一额外房间接管，仍须找回最初一次真实的 17→18 过门证据。
        self.output.mkdir()
        self.write(self.output / "state.json", dict(vars(self.state), result="已停止",
                                                    updated_at="2026-12-15 23:11:00"))
        for index, items in enumerate([pause, extra, pause]):
            self.write(self.output / f"{index}-floor18.json", items)
        self.output = self.output.with_name("20261215-231200")
        self.assertEqual(self.resume(extra), self.first.name)
        self.write(previous / "3-floor17.json", at_gate[:-1])
        self.assertIsNone(self.resume(extra))

    def test_past_checkpoint_cannot_match_by_role_or_exclusive_alone(self):
        self.state.acquired = ["狩焰", "黄金的咏叹"]
        self.assertIsNone(self.resume())
        self.state.acquired = ["狩焰", "命路·命舛·命刻", "乐园的宣叙"]
        self.state.trial = True
        self.assertIsNone(self.resume())
        self.state.trial = False
        self.output = self.output.with_name("20261215-232500")
        self.assertIsNone(self.resume())
