"""深层序列新局战前设置。只操作难度和主战位，出击由后继节点独立复核。"""
import time

from maa.custom_action import CustomAction

from .ElysianIntegration import EFFECTS_NODE, action_parameters, mark_difficulty_verified
from ..utils.ElysianDifficulty import select_difficulty
from ..utils.ElysianRoster import choose_armor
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

    def tap(self, x, y, delay=.6):
        self.check()
        if not self.controller.post_touch_down(int(x), int(y)).wait().succeeded:
            raise RuntimeError("战前点击按下失败")
        try:
            self.wait(.14)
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
            def report(message):
                logger.info(message)
                if not context.tasker.stopping:
                    logger.ui(message, "cyan")
            ui = PreparationUI(context, report)
            params = action_parameters(argv)
            difficulty = params.get("difficulty", "")
            if params.get("step") == "difficulty":
                select_difficulty(ui, difficulty)
                if not mark_difficulty_verified(context, difficulty):
                    raise RuntimeError("未能记录本次难度确认结果")
            elif params.get("step") == "team":
                if difficulty and params.get("verified") is not True:
                    raise RuntimeError("请返回深层序列页核对指定难度，未出击")
                choose_armor(ui, params.get("role"))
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
