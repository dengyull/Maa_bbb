"""乐土收尾的权限、按钮与最终状态必须分别核对。"""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from agent.custom.action import ElysianIntegration as integration
from agent.custom.action import ElysianReturn as home
from agent.custom.action.ElysianRun import AssistantElysianRun, FloorRetry


def row(text, x=0, y=0):
    return {"text": text, "box": [x, y, 70, 30]}


DEFEAT = [row("重新挑战本层", 785, 645), row("直接结算", 1060, 646),
          row("挑战得分", 793, 362), row("5500", 1140, 364)]
BRIDGE = ([], {home.HOME: (1, 2, 3, 4)})


class Screen:
    def __init__(self, *pages):
        self.pages = list(pages)
        self.taps = []
        self.context = self
        self.wait = Mock()
        self.log = Mock()

    def read(self):
        self.frame = self.pages[0]
        if len(self.pages) > 1:
            self.pages.pop(0)
        return self.frame[0]

    def run_recognition(self, name, frame):
        return SimpleNamespace(hit=name in frame[1], box=frame[1].get(name))

    def tap(self, x, y, delay):
        self.taps.append((x, y))


class ReturnTests(TestCase):
    def test_abandon_waits_for_current_reduced_score_and_then_bridge(self):
        receipt = [row("挑战结束（减负战斗）"), row("挑战积分"), row("到达层数"),
                   row("点击空白处关闭界面", 560, 605)]
        screen = Screen(([row("战斗失败", 385, 215)], {}), BRIDGE,
                        (receipt + [row("8", 420, 220)], {}),
                        ([row("记忆碎片掉落已达上限"), row("确定", 612, 395)], {}),
                        (receipt + [row("9", 420, 220)], {}), BRIDGE, BRIDGE)
        settled = Mock()
        self.assertTrue(home.navigate(screen, abandoned_floor=9, on_defeat_settled=settled))
        self.assertEqual(screen.taps, [(640, 640), (647, 410), (595, 620)])
        settled.assert_not_called()
        self.assertEqual(len(screen.pages), 1)

    def test_abandon_receipt_cannot_authorize_a_second_settlement(self):
        for rows in (DEFEAT, [row("是否放弃并结算"), row("放弃", 396, 496), row("再想想", 760, 496)],
                     [row("当前挑战进度"), row("直接结算", 420, 490)], []):
            screen = Screen((rows, {home.HOME: (1, 2, 3, 4)}))
            self.assertFalse(home.navigate(screen, abandoned_floor=9))
            self.assertFalse(screen.taps)

    def test_settle_only_after_title_and_two_complete_frames_then_handle_ad(self):
        screen = Screen(
            (DEFEAT[:2], {}), (DEFEAT, {}), (DEFEAT, {}),
            ([row("战斗失败", 385, 215)], {}),
            ([row("返回", 40, 12), row("点击空白处关闭界面", 574, 610)], {}),
            ([row("返回", 40, 12)], {}), ([], {"点击返回主菜单": (158, 12, 90, 56)}),
            BRIDGE, ([], {**BRIDGE[1], "舰桥-活动广告遮挡": (2, 3, 4, 5),
                          "舰桥-关闭活动广告": (1228, 28, 20, 20)}), BRIDGE, BRIDGE)
        settled = Mock()
        self.assertTrue(home.navigate(screen, defeated=True, on_defeat_settled=settled))
        settled.assert_called_once_with()
        self.assertEqual(screen.taps, [(1095, 661), (640, 640), (609, 625),
                                      (75, 27), (203, 40), (1238, 38)])
        self.assertEqual(len(screen.pages), 1)

    def test_unknown_defeat_or_progress_never_settles(self):
        for rows, allowed in ((DEFEAT, False), (DEFEAT[:2], True), (DEFEAT[:-1], True),
                              (DEFEAT + [row("当前挑战进度")], True),
                              ([row("超时会导致战斗失败")], True),
                              ([row("直接结算", 576, 500), row("继续挑战", 963, 520)], True)):
            screen = Screen((rows, {}))
            self.assertFalse(home.navigate(screen, defeated=allowed))
            self.assertEqual(screen.taps, [])

    def test_settlement_is_not_repeated_while_loading(self):
        screen = Screen((DEFEAT, {}))
        settled = Mock()
        self.assertFalse(home.navigate(screen, defeated=True, on_defeat_settled=settled))
        settled.assert_not_called()
        self.assertEqual(screen.taps, [(1095, 661)])

    def test_bridge_alone_cannot_clear_farm_state(self):
        settled = Mock()
        for pages in ((BRIDGE,), ((DEFEAT, {}), (DEFEAT, {}), BRIDGE)):
            self.assertTrue(home.navigate(Screen(*pages), defeated=True, on_defeat_settled=settled))
        settled.assert_not_called()

    def test_confirmation_is_bound_to_current_defeat(self):
        confirm = [row("提前结算将清空本轮挑战进度"), row("取消", 450, 400), row("确定", 730, 400)]
        screen = Screen((confirm, {}), BRIDGE)
        self.assertTrue(home.navigate(screen, defeated=True))
        self.assertEqual(screen.taps, [(485, 415)])
        screen = Screen((DEFEAT, {}), (DEFEAT, {}), (confirm, {}), (confirm, {}), BRIDGE)
        self.assertTrue(home.navigate(screen, defeated=True))
        self.assertEqual(screen.taps, [(1095, 661), (765, 415)])

    def test_pause_never_clicks_abandon_and_settle(self):
        pause = [row("战况报告"), row("状态列表"), row("往世乐土"),
                 row("放弃并结算", 345, 635), row("放弃战斗", 710, 640), row("继续战斗", 1055, 640)]
        cancel = [row("是否放弃并结算"), row("放弃", 396, 400), row("再想想", 760, 400)]
        screen = Screen((pause, {}), (pause, {}), (cancel, {}), BRIDGE)
        self.assertTrue(home.navigate(screen))
        self.assertEqual(screen.taps, [(745, 655), (795, 415)])

    def test_update_dialog_blocks_taps_on_menu_behind_it(self):
        for title in ("数据已更新", "重启游戏", "重啟遊戲"):
            screen = Screen(([row(title, 560, 120), row("主菜单", 215, 22)], BRIDGE[1]))
            self.assertFalse(home.navigate(screen))
            self.assertEqual(screen.taps, [])

    def test_stop_never_reactivates_controller(self):
        ctx = Mock()
        ctx.tasker.stopping = True
        self.assertFalse(home.return_to_bridge(ctx, print, defeated=True))
        self.assertFalse(ctx.method_calls)

    def test_failed_goal_remains_failed_after_bridge(self):
        ctx = Mock()
        ctx.tasker.stopping = False
        with (patch.object(integration, "Logger"),
              patch.object(integration, "return_to_bridge", return_value=True) as back):
            for name, allowed in ((home.FAIL, True), ("乐土币-保留旧局", False)):
                argv = SimpleNamespace(node_name=name, custom_action_param={"failure": True, "defeated": True})
                self.assertFalse(integration.ElysianConfigure().run(ctx, argv))
                self.assertEqual(back.call_args.kwargs["defeated"], allowed)

    def test_defeat_permission_only_passes_from_verified_last_attempt(self):
        ctx = Mock()
        ctx.tasker.stopping = False
        stage = integration.ElysianStage()
        for count, checked, trial, arm in ((2, True, False, False), (3, False, False, False),
                                           (3, True, True, False), (3, True, False, True)):
            ctx.reset_mock()
            def failed(runner, context, argv):
                runner.state = SimpleNamespace(role_verified=checked, build_verified=True, trial=trial)
                runner.retry = FloorRetry(defeats=count)
                runner.wolf_immunity_reads = 0
                runner.final_clear = runner.settlement_requested = False
                return False
            with (patch.object(integration, "Logger"), patch.object(AssistantElysianRun, "run", failed)):
                self.assertFalse(stage.run(ctx, SimpleNamespace(custom_action_param={})))
            self.assertEqual(ctx.override_pipeline.called, arm)
            if arm:
                node = ctx.override_pipeline.call_args.args[0][home.FAIL]
                self.assertEqual(node["action"]["param"]["custom_action_param"], {"failure": True, "defeated": True})
