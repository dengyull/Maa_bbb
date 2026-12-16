"""从战斗角色选项及旧流派配置回放全角色连招。仅加载本地 Maa 资源，所有输入在内存中记录。"""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace as NS
import threading
import unittest
from unittest.mock import patch

import jsonc
from maa.resource import Resource

from agent.custom.action.ElysianIntegration import ElysianConfigure, read_settings, setting
from agent.custom.action.ElysianRun import ElysianRun
from agent.custom.action.Role import CharacterCombat as combat
from agent.custom.utils.CharacterProfiles import CHARACTER_PROFILES
from agent.custom.utils.ElysianPolicy import RunState


ASSETS = Path(__file__).resolve().parents[1] / "assets"
ROLE = "往世乐土-关内角色"
BUILD = "往世乐土-关内流派"


class Replay:
    """保留资源提供的按键和坐标，只替换设备截图、识别结果和实际按键。"""
    def __init__(self, resource):
        self.resource = resource
        self.nodes = set(resource.node_list)
        self.tasker = NS(stopping=False, controller=self)
        self.now = 0.0
        self.held = set()
        self.events = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def get_node_data(self, name):
        return self.resource.get_node_data(name) if name in self.nodes else None

    def override_pipeline(self, overrides):
        self.nodes.update(overrides)
        return self.resource.override_pipeline(overrides)

    def post_screencap(self):
        return NS(wait=lambda: NS(get=lambda: "战斗画面"))

    def run_recognition(self, name, image):
        return NS(hit=name == "战斗逻辑-战斗中" and image == "战斗画面")

    def _event(self, kind, code, down):
        key = (kind, code)
        if down:
            if key in self.held:
                raise AssertionError(f"重复按下 {key}")
            self.held.add(key)
        else:
            self.held.remove(key)
        self.events.append(key)
        return NS(wait=lambda: NS(succeeded=True))

    def post_key_down(self, key):
        return self._event("key", key, True)

    def post_key_up(self, key):
        return self._event("key", key, False)

    def post_touch_down(self, x, y, contact=0):
        return self._event("touch", contact, True)

    def post_touch_up(self, contact=0):
        return self._event("touch", contact, False)

    def run_action(self, name, pipeline_override=None):
        action = self.get_node_data(name)["action"]
        override = (pipeline_override or {}).get(name, {}).get("action", {})
        kind = override.get("type", action["type"])
        params = {**action["param"], **override.get("param", {})}
        if kind in ("KeyDown", "KeyUp"):
            keys = params["key"]
            for key in ([keys] if isinstance(keys, int) else keys):
                self._event("key", key, kind == "KeyDown")
        elif kind in ("TouchDown", "TouchUp"):
            self._event("touch", params["contact"], kind == "TouchDown")
        elif kind == "ClickKey":
            self.events.append(("key", params["key"]))
        elif kind == "Click":
            self.events.append(("touch", params["target"]))
        else:
            raise AssertionError(f"出招节点 {name} 未映射到按键或坐标")
        return NS(success=True)


class RosterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.task = jsonc.loads((ASSETS / "tasks/周常/往世乐土.json").read_text(encoding="utf-8"))
        cls.options = cls.task["option"]

    def test_all_profiles_are_selectable_and_replayable(self):
        roles = self.options[ROLE]["cases"]
        variants = self.options[BUILD]
        self.assertIn(ROLE, self.task["task"][0]["option"])
        self.assertNotIn(BUILD, self.task["task"][0]["option"])
        self.assertGreaterEqual(len(roles), 68)
        self.assertCountEqual([case["name"] for case in roles], list(CHARACTER_PROFILES))
        follow = next(c for c in variants["cases"] if c["name"] == variants["default_case"])
        builds = {}
        for case in variants["cases"]:
            if case is follow:
                continue
            config = case["pipeline_override"]["乐土关内-角色配置"]["action"]["param"]["custom_action_param"]
            key = (config["character"], config["variant"])
            self.assertNotIn(key, builds)
            builds[key] = case
        self.assertEqual(set(builds), {(role, variant) for role, record in CHARACTER_PROFILES.items()
                                       for variant in record["variants"]})
        for controller in ("安卓端", "桌面端"):
            self.assertIn(controller, self.options[ROLE]["controller"])
            self.assertIn(controller, variants["controller"])
            resource = Resource()
            self.assertTrue(resource.post_bundle(ASSETS / "resource/base").wait().succeeded)
            if controller == "桌面端":
                self.assertTrue(resource.post_bundle(ASSETS / "resource/resource_win32").wait().succeeded)
            ctx = Replay(resource)
            self.assertTrue(ctx.override_pipeline(self.options["往世乐土-真我刻印自选"]["pipeline_override"]))
            with patch.object(combat, "time", ctx), redirect_stdout(StringIO()):
                for case in roles:
                    role = case["name"]
                    with self.subTest(controller=controller, role=role):
                        self.assertTrue(ctx.override_pipeline(case["pipeline_override"]))
                        self.assertTrue(ctx.override_pipeline(follow["pipeline_override"]))
                        default = read_settings(ctx)
                        self.assertEqual(default["role"], role)
                        profile = CHARACTER_PROFILES[role]["variants"][default["variant"]]
                        recommended = profile["signet_plan"]["exclusive"][:2]
                        self.assertEqual(case["label"], role + " · " + "+".join(recommended))
                        for variant in CHARACTER_PROFILES[role]["variants"]:
                            self.assertTrue(ctx.override_pipeline(builds[role, variant]["pipeline_override"]))
                            self.assertTrue(ElysianConfigure().run(ctx, None))
                            stage = setting(ctx, "乐土关内-接管")
                            self.assertEqual((stage["role"], stage["variant"]), (role, variant))
                            self.replay_build(ctx, stage, "key" if controller == "桌面端" else "touch")

    def replay_build(self, ctx, stage, expected_device):
        runner = ElysianRun(threading.Event(), lambda _: None, lambda _: None, ASSETS)
        runner.state = RunState(**stage)
        plan = runner.profile()["signet_plan"]
        required = runner.required_signet()
        self.assertEqual(required, plan["exclusive"][0])
        self.assertTrue(plan["gates"])
        self.assertTrue(set(runner.profile().get("cycle_by_signet", {})) <= set(plan["exclusive"]))
        params = {"character": stage["role"], "variant": stage["variant"], "confirmed_signet": required}
        args = NS(task_detail=NS(task_id=1), custom_action_param=params)
        ctx.events.clear()
        # 首轮仅有起手专属，同层取得后续专属，再切换楼层触发新一轮起手。
        for floor, acquired in ((1, [required]), (1, plan["exclusive"]), (2, plan["exclusive"])):
            params.update(floor=floor, acquired=acquired)
            self.assertTrue(runner.combat.run(ctx, args))
            self.assertFalse(runner.combat.pending_up)
        self.assertTrue(runner.combat.release(ctx))
        self.assertIsNone(runner.combat.hold_key)
        self.assertFalse(ctx.held)
        self.assertEqual({kind for kind, _ in ctx.events}, {expected_device})


if __name__ == "__main__":
    unittest.main()
