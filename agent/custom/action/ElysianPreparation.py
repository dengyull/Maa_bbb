"""深层序列新局战前设置。只操作难度和主战位，出击由后继节点独立复核。"""
import time

from maa.custom_action import CustomAction

from .ElysianIntegration import (COIN_CHECK, COIN_DIFFICULTY, EFFECTS_NODE, REDUCED_INFO,
                                action_parameters, mark_difficulty_verified, picker_checkpoint,
                                plan_coin_round, preparation_action, setting)
from .ElysianMission import capture_drops
from .ElysianFallback import ROUND_RESETS
from ..utils.ElysianCoins import read_weekly_drops, verify_weekly_score
from ..utils.ElysianDifficulty import select_difficulty
from ..utils.ElysianRoster import choose_armor, return_to_deep
from ..utils.Logger import Logger


class PreparationUI:
    def __init__(self, context, log):
        self.context = context
        self.log = log
        self.controller = context.tasker.controller
        self.frame = None

    def check(self):
        if self.context.tasker.stopping:
            raise RuntimeError("战前准备已停止")

    def wait(self, delay):
        end = time.monotonic() + delay
        while time.monotonic() < end:
            self.check()
            time.sleep(max(0, min(.04, end - time.monotonic())))

    def capture(self):
        self.check()
        self.frame = self.controller.post_screencap().wait().get()
        if getattr(self.frame, "shape", None) != (720, 1280, 3):
            raise RuntimeError("战前画面需为 16:9，无法核对控件位置")
        return self.frame

    def read(self, roi=None, *, check_effects=False):
        node = "乐土自动-OCR"
        frame = self.capture()
        if check_effects:
            # 深层模板命中后弹窗仍可能出现。与底栏共用同一帧，避免读到遮罩下的旧倍率。
            effects = self.context.run_recognition(EFFECTS_NODE, frame)
            if effects is None:
                raise RuntimeError("未能检查关卡效果变化")
            if effects.hit:
                result = self.context.run_task(EFFECTS_NODE)
                if not result or not result.nodes or result.nodes[-1].name != "乐土战前-关卡效果变化已关闭":
                    raise RuntimeError("未能关闭关卡效果变化")
                frame = self.capture()
        patch = {node: {"roi": list(roi)}} if roi else {}
        found = self.context.run_recognition(node, frame, patch)
        if found is None:
            raise RuntimeError("战前文字识别未完成")
        return [{"box": list(item.box), "text": item.text} for item in found.all_results] if found.hit else []

    def tap(self, x, y, delay=.6, *, hold=.14):
        self.check()
        if not self.controller.post_touch_down(int(x), int(y)).wait().succeeded:
            raise RuntimeError("战前点击按下失败")
        try:
            self.wait(hold)
        finally:
            if not self.controller.post_touch_up().wait().succeeded:
                raise RuntimeError("战前点击松开失败")
        self.wait(delay)

    def swipe(self, x, y1, y2):
        self.check()
        node = "乐土战前-条目检测"
        result = self.context.run_action(node, pipeline_override={node: {"action": {
            "type": "Swipe", "param": {"begin": [x, y1, 1, 1], "end": [x, y2, 1, 1],
                                        "duration": 480, "end_hold": 360}
        }}})
        if not result or not result.success:
            raise RuntimeError("战前列表滑动失败")
        self.wait(.5)


class ElysianPreparation(CustomAction):
    def run(self, context, argv):
        logger = Logger("乐土战前", context)
        try:
            from ..utils.ElysianFocus import guard_preparation
            def report(message):
                logger.info(message)
                if not context.tasker.stopping:
                    logger.ui(message, "cyan")
            # 截图和输入使用前台保护。配置补刷跳转需要原生 Maa Context 才能补齐各节点的异常出口。
            ui = PreparationUI(guard_preparation(context), report)
            params = action_parameters(argv)
            difficulty = params.get("difficulty", "")
            stage = setting(context, "乐土关内-接管")
            binding = stage.get("mission")
            if params.get("step") == "coins":
                drops = read_weekly_drops(ui)
                if params.get("verify_score"):
                    verify_weekly_score(ui, params["verify_score"])
                patch = plan_coin_round(context, drops, params.get("previous"))
                ui.check()
                original = params.get("original_difficulty")
                if drops[0] < drops[1]:
                    # 空倍率只核对当前选择，避免补刷改变以后「沿用游戏设置」的周常难度。
                    if original is None:
                        original = select_difficulty(ui, "")
                    patch[COIN_CHECK] = {"action": preparation_action(
                        step="coins", previous=list(drops), original_difficulty=original)}
                elif original and original != COIN_DIFFICULTY:
                    if select_difficulty(ui, original) != original:
                        raise RuntimeError("补刷前难度未恢复")
                capture_drops(binding, drops, original, verified_score=params.get("verify_score"))
                # Maa 按任务累计命中。只在确认本轮掉落后，为下一局恢复原来的单局重试次数。
                for name in ROUND_RESETS if drops[0] < drops[1] else ():
                    if context.get_hit_count(name) and not context.clear_hit_count(name):
                        raise RuntimeError(f"无法复位本轮入口次数：{name}")
                if not context.override_pipeline(patch):
                    raise RuntimeError("未能配置乐土币后续流程")
                report(f"本周乐土币掉落 {drops[0]}/{drops[1]}，" +
                       ("本周已满" if drops[0] == drops[1] else "使用同一角色补刷劫烧减负"))
            elif params.get("step") == "difficulty":
                picker_checkpoint(binding, "clear")
                actual = select_difficulty(ui, difficulty)
                if not mark_difficulty_verified(context, difficulty, actual):
                    raise RuntimeError("未能记录本次难度确认结果")
            elif params.get("step") == "team":
                if difficulty and params.get("verified") is not True:
                    raise RuntimeError("请返回深层序列页核对指定难度，未出击")
                if (binding and params.get("verified") and context.get_hit_count(REDUCED_INFO)
                        and binding["goal"] != "coins"):
                    picker_checkpoint(binding, "save")
                choose_armor(ui, params.get("role"))
                picker_checkpoint(binding, "clear")
            elif params.get("step") in ("return_picker", "return_team"):
                picker = params["step"] == "return_picker"
                if not binding or (picker and not picker_checkpoint(binding, "check")):
                    raise RuntimeError("没有相符的近期减负选人记录，保留当前页面")
                return_to_deep(ui, stage["role"], picker)
                picker_checkpoint(binding, "clear")
            else:
                raise RuntimeError("未指定战前步骤")
            return True
        except Exception as exc:
            logger.error(str(exc))
            if not context.tasker.stopping:
                logger.ui(f"乐土战前已停止，未出击。{exc}", "red")
            return False
        finally:
            logger.destroy()
