"""回放 1280×720 乐土关内接管识别，不连接控制器或游戏。"""
from contextlib import redirect_stdout
from io import StringIO
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
import numpy as np

from agent.custom.action.ElysianIntegration import ElysianInStage, ElysianStage
from agent.custom.action.ElysianRun import recover_floor_hud
from agent.custom.utils.ElysianPolicy import read_floor


def line(text, x, y, width=100):
    return SimpleNamespace(text=text, box=[x, y, width, 20])


class HandoverTests(unittest.TestCase):
    def test_missing_floor_on_bright_tree_uses_two_matching_gold_crops(self):
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        frame[20, 183] = [138, 209, 254]
        rows = [line("得分7700", 56, 96), line("5599/5599", 362, 640), line("1460", 1214, 18, 42)]
        ocr = SimpleNamespace(hit=True, all_results=rows)
        def result(value):
            return SimpleNamespace(hit=True, filtered_results=[line(value, 0, 0)])

        for label, suffix in (("抵达层数：8/17", "层数-8/17"), ("抵达层数-12/17", "层数-12/17")):
            ctx = Mock()
            ctx.run_recognition.side_effect = [ocr, result(label), result(suffix)]
            hit = ElysianInStage().analyze(ctx, SimpleNamespace(image=frame))
            self.assertIsNotNone(hit)
            self.assertEqual(ctx.run_recognition.call_args.args[1][20, 183].tolist(), [230]*3)
            self.assertEqual(frame[20, 183].tolist(), [138, 209, 254])

        records = [vars(row) for row in rows]
        for label, suffix in (("抵达层数-8/17", "层数-9/17"), ("抵达层数-8/17", "层数-8717"),
                              ("抵达层数-17/17", "层数-17/17"), ("抵达层数-18/17", "层数-18/17")):
            ctx = Mock()
            ctx.run_recognition.side_effect = [result(label), result(suffix)]
            self.assertIsNone(read_floor(recover_floor_hud(ctx, frame, records)))
        ctx = Mock()
        for sample in (records[1:], records[:1], records+[vars(line("直接结算", 800, 618))],
                       records+[vars(line("抵达层数-9/17", 97, 12))]):
            self.assertIs(recover_floor_hud(ctx, frame, sample), sample)
        ctx.run_recognition.assert_not_called()

    def analyze(self, *rows, health=False):
        image = object()

        def recognize(node, frame):
            self.assertIs(frame, image)
            if node == "乐土自动-OCR":
                return SimpleNamespace(hit=bool(rows), all_results=rows)
            return SimpleNamespace(hit=node == "角色战斗-生命HUD" and health)

        # 回调会将异常转成未命中，反例必须能区分真正的拒绝和实现错误。
        output = StringIO()
        with redirect_stdout(output):
            result = ElysianInStage().analyze(
                SimpleNamespace(run_recognition=recognize), SimpleNamespace(image=image))
        self.assertNotIn("识别失败", output.getvalue())
        return result

    def test_shop_tabs_with_buy_button_or_currency_and_offer(self):
        tabs = [line("购买刻印", 60, 112), line("升级刻印", 60, 190)]
        button = line("购买刻印", 1100, 650)
        coins = line("1187", 1180, 44, 60)
        offer = [line("黄金的咏叹", 582, 164), line("普通", 1150, 164), line("250", 1150, 223)]
        self.assertIsNotNone(self.analyze(*tabs, button))
        self.assertIsNotNone(self.analyze(*tabs, coins, *offer))
        for partial in (tabs, [*tabs, coins], [*tabs, *offer], [button, coins, *offer]):
            with self.subTest(partial=partial):
                self.assertIsNone(self.analyze(*partial))

    def test_exclusive_and_ordinary_choices_without_floor_counter(self):
        self.assertIsNotNone(self.analyze(
            line("「真我」的刻印", 520, 95), line("「初念」的祝福+", 645, 197),
            line("专属", 1180, 195), line("选择刻印", 1097, 656)))
        self.assertIsNotNone(self.analyze(
            line("请选择英桀的刻印", 520, 146), line("红色的，热热的", 640, 200),
            line("普通", 1180, 195), line("当前刻印", 805, 650)))

    def test_only_elysian_defeat_tips_can_resume_before_retry_buttons(self):
        title = line("战斗失败", 336, 182, 265)
        tips = [line("不同的角色适合选择不同英桀的刻印", 342, 324),
                line("可尝试前往装甲强化提升角色等级", 317, 481)]
        self.assertIsNotNone(self.analyze(title, *tips))
        self.assertIsNone(self.analyze(title))
        self.assertIsNone(self.analyze(line("超时会导致战斗失败", 336, 182), *tips))
        self.assertIsNone(self.analyze(title, *tips, line("直接结算", 1068, 645)))

    def test_retry_layer_must_be_separate_from_settlement(self):
        score = line("挑战得分", 786, 361)
        retry = line("重新挑战本层", 789, 647, 188)
        settle = line("直接结算", 1068, 645, 126)
        self.assertIsNotNone(self.analyze(score, retry, settle))
        self.assertEqual(self.analyze(retry, settle).detail["scene"], "retry")
        self.assertIsNone(self.analyze(score, line("重新挑战本层", 1068, 645), settle))
        self.assertIsNone(self.analyze(retry, settle, line("当前挑战进度", 604, 217)))
        self.assertIsNone(self.analyze(score, line("重新挑战本层直接结算", 789, 647)))
        self.assertIsNone(self.analyze(score, settle))
        self.assertIsNone(self.analyze(score, retry, settle, line("是否放弃并结算", 550, 322)))

    def test_pause_menu(self):
        self.assertIsNotNone(self.analyze(
            line("往世乐土", 50, 110), line("战况报告", 50, 220), line("状态列表", 50, 330)))

    def test_pause_effect_text_does_not_turn_into_initial_choices(self):
        result = self.analyze(
            line("往世乐土", 50, 110), line("战况报告", 50, 220), line("状态列表", 50, 330),
            line("核心刻印的增幅效果", 326, 225), line("真我", 510, 96), line("的刻印", 640, 96))
        self.assertEqual(result.detail["scene"], "resume")
        stage = ElysianStage()
        stage.text = "往世乐土战况报告状态列表选择刻印时真我的刻印"
        self.assertFalse(stage.signet_page())

    def test_in_stage_dialogue_requires_controls_and_elysian_content(self):
        # B4 第 8–16 层。无说话人的商店/额外刻印提示也使用剧情顶栏。
        buttons = [line("隐藏。", 54, 23), line("自动▶", 1026, 23), line("跳过", 1154, 22)]
        for content in (line("爱莉希雅", 369, 526), line("帕朵菲莉丝", 370, 528),
                        line("“专家维尔薇", 376, 522), line("华", 344, 528),
                        line("欢迎来到菲莉丝的商店，请问您需要", 204, 577),
                        line("限时挑战成功，额外获得一次选择刻印的机会。", 206, 578),
                        line("已获得三个来自同一位英桀的刻", 206, 578)):
            with self.subTest(text=content.text):
                result = self.analyze(*buttons, content)
                self.assertEqual(result.detail["scene"], "dialogue")
        self.assertIsNotNone(self.analyze(line("历史", 196, 23), buttons[-1], line("凯文", 365, 525)))
        for other in (line("琪亚娜", 370, 528), line("开场白", 370, 528),
                      line("爱莉希雅", 206, 578), line("选择刻印", 206, 578),
                      line("限时挑战成功", 500, 477)):
            with self.subTest(text=other.text):
                self.assertIsNone(self.analyze(*buttons, other))
        self.assertIsNone(self.analyze(*buttons))
        self.assertIsNone(self.analyze(buttons[-1], line("凯文", 365, 525)))
        self.assertIsNone(self.analyze(*buttons, line("凯文", 365, 525), line("抵达层数-4/17", 97, 13)))

    def test_modal_takes_precedence_over_pause_or_signet_background(self):
        for modal in ("当前挑战进度", "直接结算继续挑战", "是否放弃并结算", "到达层数挑战积分"):
            with self.subTest(modal=modal):
                self.assertIsNone(self.analyze(
                    line("往世乐土", 50, 110), line("战况报告", 50, 220), line("状态列表", 50, 330),
                    line("真我的刻印", 500, 95), line(modal, 560, 440)))

    def test_owned_signet_list(self):
        self.assertIsNotNone(self.analyze(
            line("刻印列表", 570, 20), line("「真我」的刻印", 50, 90),
            line("「初念」的祝福+", 205, 138)))
        self.assertIsNotNone(self.analyze(line("刻印列表", 570, 20), line("「狩焰」的祝福+", 205, 138)))
        self.assertIsNone(self.analyze(line("刻印列表", 570, 20)))
        self.assertIsNone(self.analyze(line("刻印列表", 50, 270), line("「狩焰」的祝福+", 205, 138)))

    def test_signet_term_needs_elysian_context_before_handover(self):
        close = line("×", 1210, 40)
        body = line("伤害提升", 269, 316)
        title = line("刻印术语", 560, 30)
        self.assertIsNotNone(self.analyze(close, body, title))
        self.assertIsNotNone(self.analyze(close, body, line("当前刻印", 800, 650)))
        self.assertIsNone(self.analyze(close, body))
        self.assertIsNone(self.analyze(close, body, line("角色详情", 560, 30)))
        self.assertIsNone(self.analyze(close, title, line("5846983", 269, 316)))
        self.assertIsNone(self.analyze(close, body, title, line("是否放弃并结算", 390, 320)))

    def test_detail_closes_before_underlying_owned_list_or_shop(self):
        stage = ElysianStage()
        stage.context = Mock()
        stage.context.tasker.stopping = False
        stage.read, stage.phase, stage.stop_event.wait = Mock(), Mock(), Mock()
        stage.sync_owned = Mock()
        stage.settlement_requested = False
        stage.gate_recovery_phase = None
        stage.detail_attempts = 0
        shop = [line("购买刻印", 60, 112), line("升级刻印", 60, 190), line("购买刻印", 1100, 650)]
        owned = [line("刻印列表", 570, 20), line("「真我」的刻印", 50, 90)]
        detail = [line("×", 1210, 40), line("伤害提升", 269, 316)]
        for rows in (shop + owned + detail, shop + owned):
            self.assertIsNotNone(self.analyze(*rows))
            stage.items = [vars(row) for row in rows]
            stage.text = "".join(row.text for row in rows)
            stage.step()
            self.assertEqual(stage.resume_shop_attempts, 0)
            self.assertEqual(stage.sync_owned.call_count, int(rows == shop + owned))
        stage.context.tasker.controller.post_click_key.assert_called_once_with(27)

    def test_anchor_panel_with_and_without_a_floor_counter(self):
        header = line("请选择下一层（挑战奖励层）传送锚点", 445, 70, 390)
        cards = [line("「黄金」", 295, 200), line("「空梦」", 585, 200), line("「真我」", 885, 200)]
        self.assertIsNotNone(self.analyze(line("第1层", 140, 25), header))
        self.assertIsNotNone(self.analyze(header, *cards))

    def test_battle_ended_health_missing_but_stage_and_score_visible(self):
        stage = line("抵达层数-15/17", 94, 10)
        self.assertIsNotNone(self.analyze(stage, line("得分：15000", 24, 87)))
        self.assertIsNotNone(self.analyze(stage, line("得分", 24, 85, 45), line("15000", 78, 87)))
        self.assertIsNone(self.analyze(stage))
        self.assertIsNone(self.analyze(stage, line("得分：15000", 960, 225)))
        self.assertIsNone(self.analyze(stage, line("600/600", 1005, 478)))

    def test_reduced_stage_with_health(self):
        stage = line("抵达层数-减负层", 45, 30)
        self.assertIsNotNone(self.analyze(stage, health=True))
        self.assertIsNotNone(self.analyze(stage, line("4144/5848", 361, 637)))

    def test_unrelated_scenes_and_incomplete_ocr(self):
        for scene, rows in (
            ("其他商店", [line("乐土商店", 56, 90), line("购买", 1100, 650),
                          line("500", 1160, 30), line("时序通行证", 600, 165)]),
            ("其他战斗", [line("敌人波次1/3", 93, 30), line("4144/5848", 361, 637)]),
            ("仅有战斗得分", [line("得分：15000", 24, 87), line("4144/5848", 361, 637)]),
            ("准备页", [line("出战位", 170, 150), line("支援位", 750, 140),
                        line("真我·人之律者", 350, 540), line("开始战斗", 1050, 650)]),
            ("战前增益", [line("请选择增益效果", 480, 105), line("深层序列", 1060, 45)]),
            ("登录页", [line("点击进入", 595, 636), line("账号登录", 580, 296)]),
            ("普通单字", [line("刻", 555, 185)]),
            ("空白", []),
        ):
            with self.subTest(scene=scene):
                self.assertIsNone(self.analyze(*rows))


if __name__ == "__main__":
    unittest.main()
