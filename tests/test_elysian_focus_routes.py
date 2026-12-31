"""用 Maa 的内存控制器检查桌面乐土导航，测试不操作真实窗口。"""
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from maa.controller import CustomController
from maa.custom_action import CustomAction
from maa.resource import Resource
from maa.tasker import Tasker
import numpy as np

from agent.custom.action import ElysianFocusRoutes as routes


ENTRY = "往世乐土-入口分流"
COINS = "乐土币-分流"
ASSETS = Path(__file__).resolve().parents[1] / "assets" / "resource"


class Screen(CustomController):
    def connect(self):
        self.events = []
        self.left = 214
        return True

    def request_uuid(self):
        return "elysian-focus-replay"

    def get_features(self):
        return 0

    def screencap(self):
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        frame[101:112, self.left:self.left+10] = 255
        return frame

    def click(self, x, y):
        self.events.append((x, y))
        return True

    def click_key(self, keycode):
        self.events.append(keycode)
        return True


class Configure(CustomAction):
    def run(self, context, argv):
        if argv.node_name != "初始化":
            return routes.run_guarded(context, argv, json.loads(argv.custom_action_param))
        self.changes = []
        for source, targets in ((ENTRY, ["点击"]), (ENTRY, ["点击"]), (COINS, ["补刷"])):
            changes = {source: {"next": targets}}
            routes.protect_routes(context, changes)
            self.changes.append(changes)
            if not context.override_pipeline(changes):
                return False
        self.click = context.get_node_data("点击")
        return True


class FocusRoutesTests(unittest.TestCase):
    def test_scoped_wrapping_real_pipeline_and_native_execution(self):
        self.replay(False)

    def test_replay_moved_color_match_after_focus_wait(self):
        self.replay(True)

    def replay(self, refocus):
        resource, screen, tasker, configure = Resource(), Screen(), Tasker(), Configure()
        self.assertTrue(resource.post_bundle(ASSETS / "base").wait().succeeded)
        self.assertTrue(resource.register_custom_action("ElysianConfigure", configure))
        self.assertTrue(screen.post_connection().wait().succeeded)
        self.assertTrue(tasker.bind(resource, screen))
        nodes = {
            "初始化": {"action": "Custom", "custom_action": "ElysianConfigure", "next": [ENTRY]},
            ENTRY: {"next": ["无关任务"], "on_error": []},
            "点击": {"recognition": "ColorMatch", "lower": [255] * 3, "upper": [255] * 3,
                   "count": 20, "action": "Click", "target": True, "target_offset": [10, 20, 0, 0], "max_hit": 1,
                   "next": ["按键"], "on_error": ["[JumpBack]恢复", "松键"]},
            "按键": {"action": "ClickKey", "key": 27},
            "恢复": {"action": "LongPress", "next": ["点击"]},
            "松键": {"action": "KeyUp", "key": 18},
            "无关任务": {"action": "Click"},
            "补刷": {"action": "KeyDown", "key": 18},
        }
        for node in nodes.values():
            node.update(pre_delay=0, post_delay=0, timeout=500)

        def fake_guard(context):
            wait = refocus and not screen.events
            if wait:
                screen.left += 100
            context.focus = Mock(waits=int(wait))
            return context

        with (patch.object(routes, "win32_hwnd", return_value=12),
              patch.object(routes, "guard_preparation", side_effect=fake_guard) as guard):
            job = tasker.post_task("初始化", nodes).wait()
        self.assertTrue(job.succeeded)
        first, repeated, coins = configure.changes
        self.assertEqual(set(first), {ENTRY, "点击", "按键", "恢复", "松键"})
        self.assertEqual(first["松键"], {"on_error": ["乐土关内-失败停止"]})
        self.assertNotIn("on_error", first["点击"])  # 保留既有的专用恢复
        self.assertEqual(set(repeated), {ENTRY})
        self.assertEqual(set(coins), {COINS, "补刷"})
        self.assertEqual(routes.native_action(configure.click["action"])["type"], "Click")
        self.assertTrue(configure.click["on_error"][0]["jump_back"])
        self.assertNotIn("点击", resource.node_list)
        self.assertEqual(guard.call_count, 2)
        self.assertEqual(len(screen.events), 2)
        (x, y), key = screen.events
        self.assertTrue(screen.left + 10 <= x < screen.left + 20 and 121 <= y < 132)
        self.assertEqual(key, 27)

    def test_without_win32_or_outside_elysian_branch_does_not_clone(self):
        context = Mock()
        for info, entry in (({"type": "adb"}, ENTRY), ({"type": "win32", "hwnd": 12}, "每日")):
            context.tasker.controller.info = info
            changes = {entry: {"action": "Click"}}
            routes.protect_routes(context, changes)
            self.assertEqual(changes, {entry: {"action": "Click"}})
        context.clone.assert_not_called()

    def test_refocus_rechecks_recognition_and_never_reuses_stale_box(self):
        context = Mock()
        context.focus.waits = 1
        params = {"focus_action": {"type": "Click", "param": {"target": True}}}
        argv = SimpleNamespace(node_name="选人", box=(0, 0, 20, 20))
        new_box = (520, 320, 40, 20)
        with patch.object(routes, "guard_preparation", return_value=context):
            for hit, algorithm in ((False, "OCR"), (True, "DirectHit")):
                context.run_recognition.return_value = SimpleNamespace(hit=hit, algorithm=algorithm)
                self.assertFalse(routes.run_guarded(context, argv, params))
            context.run_action.assert_not_called()
            context.run_recognition.return_value = SimpleNamespace(hit=True, algorithm="OCR", box=new_box)
            context.run_action.return_value.success = True
            self.assertTrue(routes.run_guarded(context, argv, params))
            self.assertEqual(context.run_action.call_args.kwargs["box"], new_box)
            context.focus.check.assert_called_with(point=(540, 330))
            context.focus.waits = 0
            context.run_recognition.reset_mock()
            context.run_action.return_value.success = False
            self.assertFalse(routes.run_guarded(context, argv, params))
            context.run_recognition.assert_not_called()
            self.assertEqual(context.run_action.call_args.kwargs["box"], argv.box)

    def test_lost_controller_or_new_ad_blocks_click(self):
        context = SimpleNamespace()
        argv = SimpleNamespace(node_name="点击主菜单处的出击", box=(10, 10, 60, 50))
        params = {"focus_action": {"type": "Click", "param": {"target": [50, 30, 20, 40]}}}
        with patch.object(routes, "guard_preparation", return_value=context):
            self.assertFalse(routes.run_guarded(context, argv, params))
            context.tasker, context.run_recognition, context.run_action = Mock(), Mock(), Mock()
            context.focus = Mock(waits=0)
            context.focus.check.side_effect = lambda **kw: setattr(context.focus, "waits", 1)
            context.run_recognition.return_value.hit = True
            self.assertFalse(routes.run_guarded(context, argv, params))
            context.focus.check.assert_called_once_with(capture=True, point=(60, 50))
            self.assertEqual(context.run_recognition.call_args.args[0], "舰桥-活动广告遮挡")
            context.run_action.assert_not_called()


class EffectsConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.context = Mock()
        self.context.tasker.stopping = False
        self.context.focus.waits = 0
        self.context.run_action.return_value.success = True
        self.argv = SimpleNamespace(node_name="乐土战前-确认关卡效果变化", box=(606, 634, 65, 38))
        self.params = {"focus_action": {"type": "Click", "param": {"target": True}}}
        self.lit = np.zeros((720, 1280, 3), dtype=np.uint8)
        self.lit[626:682, 522:758] = (136, 206, 251)
        self.hit = SimpleNamespace(hit=True, algorithm="And", box=(607, 635, 62, 37))
        self.capture = self.context.tasker.controller.post_screencap.return_value.wait.return_value.get
        self.capture.return_value = self.lit
        self.context.run_recognition.return_value = self.hit
        self.enterContext(patch.object(routes, "guard_preparation", return_value=self.context))
        self.enterContext(patch.object(routes.time, "sleep"))
        self.retry = self.enterContext(patch.object(routes, "retry_foreground_click", return_value=True))

    def dispatch(self):
        return routes.run_guarded(self.context, self.argv, self.params)

    def test_same_lit_confirmation_after_native_click_retries_once(self):
        self.assertTrue(self.dispatch())
        self.context.run_action.assert_called_once()
        self.assertEqual(self.capture.call_count, 2)
        self.assertEqual(self.context.run_recognition.call_count, 2)
        for args, _ in self.context.run_recognition.call_args_list:
            self.assertEqual(args[0], self.argv.node_name)
            self.assertIs(args[1], self.lit)
        self.retry.assert_called_once_with(self.context, (638, 653))

    def test_deploy_only_retries_for_two_lit_team_frames_with_start_button(self):
        self.argv.node_name = "乐土战前-确认出击"
        self.params["focus_action"]["param"]["target"] = [1006, 647, 246, 51]
        self.lit[643:702, 1000:1256] = (85, 224, 252)
        team = SimpleNamespace(hit=True, algorithm="TemplateMatch")
        start = SimpleNamespace(hit=True, algorithm="OCR", box=(1057, 649, 137, 44))
        for missing in (None, SimpleNamespace(hit=False), self.hit,
                        SimpleNamespace(hit=True, algorithm="OCR", box=(900, 649, 137, 44))):
            self.context.run_recognition.side_effect = [team, start, team, missing]
            self.assertTrue(self.dispatch())
        self.context.run_recognition.side_effect = [team, start]
        self.capture.side_effect = [self.lit, self.lit // 2]
        self.assertTrue(self.dispatch())
        self.retry.assert_not_called()
        self.capture.side_effect = None
        self.context.run_recognition.side_effect = [team, start] * 2
        self.assertTrue(self.dispatch())
        self.retry.assert_called_once_with(self.context, (1129, 672))

    def test_no_retry_if_closed_dimmed_moved_or_missing_combined_recognition(self):
        for frame in (None, self.lit // 2, self.lit[:500]):
            self.capture.side_effect = [self.lit, frame]
            self.assertTrue(self.dispatch())
        self.capture.side_effect = None
        for result in (None, SimpleNamespace(hit=False),
                       SimpleNamespace(hit=True, algorithm="OCR", box=self.hit.box),
                       SimpleNamespace(hit=True, algorithm="And", box=(615, 635, 62, 37))):
            self.context.run_recognition.side_effect = [self.hit, result]
            self.assertTrue(self.dispatch())
        self.retry.assert_not_called()

    def test_failed_dispatch_stopping_and_unrelated_buttons_never_retry(self):
        self.context.run_action.return_value.success = False
        self.assertFalse(self.dispatch())
        self.context.run_action.return_value.success = True
        self.context.tasker.stopping = True
        self.assertTrue(self.dispatch())
        self.context.tasker.stopping = False
        self.argv.node_name = "确定队伍"
        self.assertTrue(self.dispatch())
        self.capture.assert_not_called()
        self.retry.assert_not_called()
