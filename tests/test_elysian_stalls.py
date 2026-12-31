"""关内卡屏、重连与原进度续跑。只喂入 OCR 和模拟时钟，不连接游戏。"""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from agent.custom.action.ElysianIntegration import ElysianStage
from agent.custom.action.ElysianRun import RunHalt, normalize_stage_text


def row(text, x, y):
    return {"text": text, "box": [x, y, 100, 20]}


HUD = [row("抵达层数-12/17", 65, 18), row("得分6300", 60, 90), row("7654/8010", 325, 636)]
SAVED = HUD + [row("当前层数已保存", 515, 170)]
PAUSE = [row("战况报告", 33, 212), row("状态列表", 33, 635), row("往世乐土", 33, 119),
         row("放弃并结算", 375, 651), row("继续战斗", 880, 625)]
SHOP = [row("返回", 40, 22), row("购买刻印", 45, 108), row("升级刻印", 45, 200)]
PROGRESS = [row("当前挑战进度", 705, 163), row("直接结算", 283, 521), row("继续挑战", 795, 521)]
LOBBY = [row("命定的歧路", 1160, 244), row("深层序列", 1160, 66)]
NET = [row("网络连接失败", 510, 182), row("重新连接", 710, 475)]
CONFIRM = [row("是否放弃并结算", 391, 350), row("放弃", 420, 460)]
EXTRA = [row("抵达层数-18/18", 65, 18), row("得分22000", 60, 90)]
SCORE = [row("点击空白处关闭界面", 560, 640), row("挑战成功", 980, 130), row("22000", 1080, 230)]


class Stalls(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.clock = self.enterContext(patch("time.monotonic", return_value=1000))

    def runner(self, extra=False):
        r = ElysianStage()
        r.output = self.root
        r.context = SimpleNamespace(tasker=SimpleNamespace(stopping=False, controller=Mock()),
                                    get_node_data=lambda _: None)
        r.report = r.save = r.save_settlement = r.stop_event.wait = Mock()
        r.read = Mock()
        r.click = Mock(return_value=True)
        r.hit = Mock(return_value=False)
        r.keyboard_layout = Mock(return_value=False)
        r.combat.run = Mock(return_value=True)
        r.combat_args = SimpleNamespace(custom_action_param={})
        r.state.floor = 18 if extra else 12
        r.state.total = 18 if extra else 17
        r.state.shop_enabled = False
        r.state.role_verified = r.state.build_verified = True
        r.state.record(r.required_signet())
        r.final_clear = r.final_gate_clicked = r.final_exit = extra
        r.clear_score = 22000 if extra else None
        r.reduced_hud = r.settlement_requested = r.settlement_result_seen = r.fresh_run = False
        r.detail_attempts = r.active_hud_frames = r.wait_stuck = r.peace_since = 0
        r.enter_pending = r.pending_signet = r.gate_recovery_phase = r.floor_candidate = None
        r.progress_at = r.floor_since = 1000
        r.battle_finished = False
        r.checkpoint = self.root / "settle.json"
        return r

    def step(self, r, rows, seconds):
        self.clock.return_value = 1000 + seconds
        r.items = rows
        r.text = normalize_stage_text("".join(item["text"] for item in rows))
        r.step()

    def test_stale_controls_are_bounded_even_with_flickering_timer(self):
        for rows, extra in [(SHOP, False), (PAUSE, False), (PROGRESS, False),
                            ([row("跳过剧情", 410, 313), row("确认", 748, 465)], False),
                            (EXTRA, True), (PAUSE, True), (CONFIRM, True), (SCORE, True)]:
            with self.subTest(rows=rows[0]["text"], extra=extra):
                r = self.runner(extra)
                r.settlement_requested = rows is SCORE
                with self.assertRaises(RunHalt):
                    for tick in range(45):
                        self.step(r, rows + [row(f"00:{tick}", 904, 354)], tick)
                self.assertLessEqual(r.click.call_count, 5)
                self.assertGreater(r.click.call_count, 0)
                self.assertNotEqual(r.state.result, "通关")
                r.combat.run.assert_not_called()

    def test_return_from_shop_retries_with_longer_press_and_resumes(self):
        r = self.runner()
        self.step(r, SHOP, 0)
        self.step(r, SHOP, 1)
        self.assertEqual(r.click.call_count, 1)
        self.step(r, SHOP, 2)
        self.assertEqual(r.click.call_args.kwargs.get("hold"), .22)
        self.step(r, PAUSE, 3)
        self.assertEqual(r.click.call_args.args[:2], (930, 635))
        self.assertFalse(r.settlement_requested)

    def test_saved_toast_refreshes_once_then_waits_for_verified_combat(self):
        r = self.runner()
        for tick in range(16):
            self.step(r, SAVED, tick)
        r.click.assert_called_once_with(43, 36, .5)
        self.step(r, PAUSE, 16)
        self.assertEqual(r.click.call_args.args[:2], (930, 635))
        self.step(r, HUD, 17)
        r.combat.run.assert_not_called()
        self.step(r, HUD, 25)
        r.combat.run.assert_called_once()

    def test_frozen_saved_toast_does_not_loop_or_attack(self):
        r = self.runner()
        with self.assertRaises(RunHalt):
            for tick in range(45):
                self.step(r, SAVED, tick)
        self.assertEqual(r.click.call_count, 1)
        r.combat.run.assert_not_called()

    def test_network_overlay_stops_combat_then_recovers_without_spending_floor_budget(self):
        r = self.runner()
        r.combat.release = Mock(return_value=True)
        self.step(r, NET + HUD, 0)
        r.combat.release.assert_called()
        r.click.assert_not_called()
        self.step(r, NET + HUD, 1)
        r.click.assert_called_once_with(760, 485, .8, hold=.15)
        self.step(r, [], 30)
        self.step(r, HUD, 31)
        self.step(r, NET[:1] + HUD, 32)
        self.step(r, HUD, 33)
        r.combat.run.assert_not_called()
        self.step(r, HUD, 34)
        self.assertEqual(r.floor_since, 1034)
        r.combat.run.assert_called_once()
        r.context.tasker.controller.post_click_key.assert_not_called()

    def test_unverified_network_buttons_never_trigger_input(self):
        for rows in [NET[:1], NET[:1] + [row("确定", 712, 478)], NET + [row("重试", 393, 481)],
                     NET + CONFIRM, NET + PROGRESS, NET[:1] + [row("重试", 393, 601)]]:
            with self.subTest(rows=rows):
                r = self.runner()
                for tick in range(4):
                    self.step(r, rows + HUD, tick)
                with self.assertRaisesRegex(RunHalt, "网络恢复超时"):
                    self.step(r, rows + HUD, 76)
                r.click.assert_not_called()
                r.combat.run.assert_not_called()
                r.context.tasker.controller.post_click_key.assert_not_called()

    def test_retry_is_bounded_and_wrong_floor_does_not_resume(self):
        r = self.runner()
        for tick in range(22):
            self.step(r, NET, tick)
        self.assertEqual(r.click.call_count, 3)
        for tick in range(23, 27):
            self.step(r, EXTRA, tick)
        self.assertEqual(r.state.floor, 12)
        self.assertEqual(r.click.call_count, 3)
        self.assertFalse(r.final_clear)
        r.combat.run.assert_not_called()

    def test_reconnection_can_continue_old_challenge_but_cannot_launch_a_new_team(self):
        r = self.runner()
        for tick, frame in enumerate([NET, NET, LOBBY, LOBBY, PROGRESS[:2], PROGRESS[:2], PROGRESS, PROGRESS]):
            self.step(r, frame, tick)
        self.assertEqual([c.args[:2] for c in r.click.call_args_list], [(760, 485), (1210, 76), (845, 531)])
        self.step(r, HUD, 8)
        self.assertEqual(r.click.call_count, 3)
        self.step(r, HUD, 9)
        self.assertFalse(r.state.role_verified or r.state.build_verified)
        self.assertFalse(r.state.has(r.required_signet()))
        r.click.assert_called_with(43, 36)
        r.combat.run.assert_not_called()
        r = self.runner()
        team = [row("出战位", 60, 100), row("开始战斗", 1065, 623)]
        for tick, frame in enumerate([NET, NET, LOBBY, LOBBY, team, team, team]):
            self.step(r, frame, tick)
        self.assertEqual(r.click.call_count, 2)

    def test_reconnection_from_home_waits_for_progress_over_lobby(self):
        r = self.runner()
        home = [row("女武神", 30, 260), row("补给", 1062, 432), row("出击", 1100, 360)]
        challenge = [row("出击", 92, 55), row("挑战", 637, 70)]
        realm = [row("往世乐土", 345, 140), row("记忆战场", 201, 275)]
        matches = {"点击主菜单处的出击": home[-1], "乐土入口-出击页": challenge[-1],
                   "往世乐土-点击进入往世乐土": realm[0]}
        r.hit.side_effect = lambda name: SimpleNamespace(**matches[name]) if matches.get(name) in r.items else None
        for i, page in enumerate((NET, home, challenge, realm, LOBBY, LOBBY + PROGRESS, HUD)):
            self.step(r, page, i*2)
            self.step(r, page, i*2+1)
        self.assertEqual([c.args[:2] for c in r.click.call_args_list],
                         [(760, 485), (1150, 370), (687, 80), (395, 150), (1210, 76),
                          (845, 531), (43, 36)])
        self.assertFalse(r.state.role_verified)
        r.combat.run.assert_not_called()

    def test_reconnection_matches_the_challenge_card_instead_of_recommended_text(self):
        r = self.runner()
        recommendation = [row("出击", 520, 88), row("挑战", 700, 88),
                          row("记忆战场", 52, 618), row("往世乐土", 850, 619)]
        tabs = {"乐土入口-出击页": SimpleNamespace(box=[700, 88, 54, 32])}
        r.hit.side_effect = tabs.get
        self.step(r, NET, 0)
        for tick in (1, 2):
            self.step(r, recommendation, tick)
        r.click.assert_called_once_with(727, 104, 1)
        tabs["往世乐土-点击进入往世乐土"] = SimpleNamespace(box=[857, 163, 212, 410])
        for tick in (3, 4):
            self.step(r, recommendation + [row("万象虚境", 594, 591)], tick)
        r.click.assert_called_with(963, 368, 1)
        self.assertEqual(r.click.call_count, 2)

    def test_traditional_reconnect_uses_only_confirmed_continue(self):
        r = self.runner()
        pages = [
            ([row("補給", 1130, 559), row("出擊", 1117, 326)], "点击主菜单处的出击"),
            ([row("出擊", 520, 88), row("挑戰", 700, 88)], "乐土入口-出击页"),
            ([row("記憶戰場", 52, 618), row("往世樂土", 850, 591)], "往世乐土-点击进入往世乐土"),
            ([row("命定的歧路", 1160, 244), row("深層序列", 1160, 66)], None),
            ([row("當前挑戰進度", 705, 163), row("直接結算", 283, 521), row("繼續挑戰", 795, 521)], None),
        ]
        self.step(r, [row("網路連線失敗", 510, 182)], 0)
        for i, (page, node) in enumerate(pages):
            r.hit.side_effect = {node: SimpleNamespace(**page[-1])}.get
            self.step(r, page, 2*i+1)
            self.step(r, page, 2*i+2)
        self.assertEqual([c.args[:2] for c in r.click.call_args_list],
                         [(1167, 336), (750, 98), (900, 601), (1210, 76), (845, 531)])
        r.combat.run.assert_not_called()

    def test_return_to_bridge_mid_floor_rechecks_after_late_ad(self):
        home = [row("补给", 1130, 559), row("出击", 1117, 326)]
        ad = home + [row("点击前往", 421, 465), row("点击空白区域关闭", 568, 659)]
        for reconnect in (True, False):
            with self.subTest(reconnect=reconnect):
                r = self.runner()
                matches = {"点击主菜单处的出击": SimpleNamespace(box=[1128, 330, 100, 52])}
                r.hit.side_effect = matches.get
                if reconnect:
                    self.step(r, NET, 0)
                self.step(r, home, 1)
                matches["舰桥-活动广告遮挡"] = True
                matches["舰桥-关闭活动广告"] = SimpleNamespace(box=[1216, 17, 42, 44])
                self.step(r, ad, 2)
                r.click.assert_not_called()
                self.step(r, ad, 3)
                r.click.assert_called_once_with(1237, 39, .8, hold=.15)
                del matches["舰桥-活动广告遮挡"]
                self.step(r, home, 4)
                self.assertEqual(r.click.call_count, 1)
                self.step(r, home, 5)
                r.click.assert_called_with(1178, 356, 1)
                self.assertEqual(r.click.call_count, 2)
                r.combat.run.assert_not_called()

    def test_dark_bridge_or_stuck_promotion_never_taps_the_banner(self):
        home = [row("补给", 1130, 559), row("出击", 1117, 326)]
        for box, count in ((None, 0), ([430, 465, 100, 40], 0), ([1216, 17, 42, 44], 3)):
            with self.subTest(box=box):
                r = self.runner()
                matches = {"舰桥-活动广告遮挡": True}
                if box:
                    matches["舰桥-关闭活动广告"] = SimpleNamespace(box=box)
                r.hit.side_effect = matches.get
                for tick in range(15):
                    self.step(r, home, tick)
                matches.clear()  # 缺少提示文案，舰桥仍然发暗
                self.step(r, home, 16)
                self.step(r, home, 17)
                with self.assertRaisesRegex(RunHalt, "恢复超时"):
                    self.step(r, home, 76)
                self.assertEqual(r.click.call_count, count)
                self.assertTrue(all(c.args[:2] == (1237, 39) for c in r.click.call_args_list))
                r.combat.run.assert_not_called()

    def test_reconnect_does_not_skip_unrelated_event_story(self):
        r = self.runner()
        event = [row("隐藏", 20, 20), row("历史", 185, 20), row("自动", 1050, 20),
                 row("跳过", 1150, 20), row("安禾大厦，灯火辉煌，人来人往。", 200, 575)]
        self.step(r, NET, 0)
        for tick in range(1, 5):
            self.step(r, event, tick)
        self.assertIsNotNone(r._recovery.reconnect)
        r.click.assert_not_called()
        r.combat.run.assert_not_called()
        r.context.tasker.controller.post_click_key.assert_not_called()

    def test_reconnection_never_uses_account_or_team_prompts(self):
        r = self.runner()
        home = [row("女武神", 30, 260), row("补给", 1062, 432), row("出击", 1100, 360)]
        self.step(r, NET, 0)
        for i, label in enumerate(("选择账号", "重新登录", "确定队伍", "开始战斗", "每日签到")):
            self.step(r, home + [row(label, 580, 296)], i*2 + 1)
            self.step(r, home + [row(label, 580, 296)], i*2 + 2)
        r.click.assert_not_called()
        r.combat.run.assert_not_called()

    def test_reconnection_while_settling_never_opens_another_challenge(self):
        r = self.runner(extra=True)
        r.settlement_requested = True
        for tick, frame in enumerate([NET, NET, LOBBY, LOBBY]):
            self.step(r, frame, tick)
        self.assertEqual(r.click.call_count, 1)
        self.assertFalse(r.settlement_result_seen)
        self.step(r, SCORE, 5)
        with self.assertRaisesRegex(RunHalt, "已完成"):
            self.step(r, LOBBY, 6)
        self.assertEqual(r.state.result, "通关")
