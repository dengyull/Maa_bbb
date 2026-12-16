"""回放第一层暂停菜单，区分追忆之证的说明与已获得的刻印。"""
import threading
import time
import unittest
from unittest.mock import Mock

from agent.custom.action.ElysianRun import ElysianRun, RunHalt
from agent.custom.utils.ElysianPolicy import RunState, normalize


def line(text, x, y, w, h):
    return {"text": text, "box": [x, y, w, h]}


class PauseSignetsTests(unittest.TestCase):
    def setUp(self):
        run = self.runner = ElysianRun(threading.Event(), Mock(), Mock(), ".")
        run.state = RunState(
            role="嗨♪爱愿妖精♥", variant="elysian_loveelf", floor=1, role_verified=True, trial=True
        )
        run.floor_since = time.monotonic()
        run.final_exit = False
        run.build_signature = ""
        run.build_scrolls = 0
        run.phase = Mock()
        run.click = Mock(return_value=True)
        run.swipe = Mock()

    def replay(self, *rows):
        run = self.runner
        run.items = [
            line("く 返回", 14, 17, 92, 38),
            line("往世乐土", 46, 129, 127, 37),
            line("战况报告", 48, 206, 110, 32),
            line("状态列表", 49, 651, 111, 31),
            line("增益列表", 261, 19, 136, 39),
            line("追忆之证", 240, 107, 94, 28),
            line("善恶明证", 322, 153, 112, 36),
            line("选择「戒律」的刻印时其初始等级增加1级。拥有刻印【汝，当受万般戒律】时，规诫计数",
                 325, 191, 871, 27),
            line("达到100时，便能触发核心刻印的增幅效果；拥有刻印【汝，当为戒律所佑】时，其全伤害",
                 325, 225, 871, 22),
            line("《因你而在的故事》", 334, 315, 219, 27),
            line("饰品效果：充能到达600时，重置场上所有传送门，拥有「真我」刻印数量小于4个时，",
                 328, 353, 882, 18),
            *rows,
        ]
        run.text = normalize("".join(row["text"] for row in run.items))
        run.sync_pause()

    def assert_waiting_for_first_signet(self):
        run = self.runner
        self.assertFalse(run.state.build_verified)
        self.assertEqual(run.state.acquired, [])
        run.swipe.assert_not_called()
        run.click.assert_called_once()
        # 点击左上角返回，避免留在增益列表中反复查找尚未弹出的专属。
        x, y = run.click.call_args.args[:2]
        self.assertTrue(14 <= x < 106 and 17 <= y < 55)

    def test_remembrance_effect_does_not_grant_a_signet(self):
        self.replay()
        self.assert_waiting_for_first_signet()

    def test_exclusive_mentioned_in_effect_is_not_owned(self):
        self.replay(line("拥有「繁花」的祝福时，伤害提高。", 328, 383, 375, 23))
        self.assert_waiting_for_first_signet()

    def test_reduced_opening_does_not_grant_the_card_behind_pause(self):
        # B4 减负开场，暂停菜单只列出追忆之证。未选的第三张卡从底层透出。
        run = self.runner
        run.state = RunState(role="时序之律者", variant="elysian_bianli", role_verified=True)
        run.reduced_hud = True
        self.replay(
            line("真我」的刻印", 532, 95, 233, 41),
            line("「遍历」的祝福+", 648, 502, 205, 28),
        )
        self.assert_waiting_for_first_signet()

    def test_only_foreground_titles_count_when_cards_show_through(self):
        run = self.runner
        run.state.signet_families = {"金箭": "真我", "宝玉的宣叙": "黄金"}
        self.replay(
            line("「真我」的刻印", 252, 464, 145, 23),
            line("「繁花」的祝福+", 334, 512, 194, 28),
            line("「金箭」的祝福+", 330, 665, 198, 35),
            line("宝玉的宣叙", 645, 350, 170, 32),
        )
        self.assertTrue(run.state.build_verified)
        self.assertTrue(run.state.has("繁花"))
        self.assertTrue(run.state.has("金箭"))
        self.assertFalse(run.state.has("宝玉的宣叙"))

    def test_standalone_exclusive_title_verifies_the_build(self):
        self.replay(
            line("已获刻印", 240, 456, 94, 28),
            line("「繁花」的祝福", 322, 506, 172, 32),
        )
        self.assertTrue(self.runner.state.build_verified)
        self.assertTrue(self.runner.state.has("繁花"))
        self.assertFalse(self.runner.state.has("戒律"))
        self.runner.swipe.assert_not_called()

    def test_empty_first_floor_has_a_deadline(self):
        self.runner.floor_since -= 46
        with self.assertRaisesRegex(RunHalt, "未确认初始专属"):
            self.replay()
        self.runner.click.assert_not_called()
        self.runner.swipe.assert_not_called()
