"""
完成后通知
作者:overflow65537
"""

from maa.context import Context
from maa.custom_action import CustomAction
from maa.define import OCRResult
import json


class Notice(CustomAction):
    @staticmethod
    def _save_start(context: Context, value: str) -> None:
        # 各个每日任务有不同的 Context，共用同一份 Resource。
        context.tasker.resource.override_pipeline(
            {"资源变量": {"focus": {"start_crystal": value}}}
        )

    @staticmethod
    def _get_start(context: Context) -> str:
        resource = context.get_node_object("资源变量")
        focus = resource.focus if resource is not None else None
        value = focus.get("start_crystal") if isinstance(focus, dict) else None
        return value if isinstance(value, str) and value.isdecimal() else ""

    @staticmethod
    def _read_crystal(context: Context, image=None) -> str:
        if image is None or not image.size:
            image = context.tasker.controller.post_screencap().wait().get()
        if image is None:
            return ""
        # 乐土战前页右上角也有数字。起止两次均在同一帧确认舰桥和水晶。
        home = context.run_recognition("成功进入游戏主菜单", image)
        if not home or not home.hit:
            return ""
        result = context.run_recognition("识别水晶", image)
        best = result.best_result if result and result.hit else None
        if not isinstance(best, OCRResult) or best.score < 0.9:
            return ""
        value = best.text.strip()
        return value if value.isdecimal() else ""

    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult:
        action = json.loads(argv.custom_action_param).get("action")
        if action == "reset_crystal":
            # 只在显式启动任务时重置，回舰桥、处理登录弹窗都不能覆盖首个有效值。
            self._save_start(context, "")
        elif action == "set_crystal":
            if not self._get_start(context):
                # 优先用命中舰桥的原始画面，避免再次截图时月卡弹窗已出现。
                image = getattr(getattr(argv, "reco_detail", None), "raw_image", None)
                self._save_start(context, self._read_crystal(context, image))
        elif action == "show_crystal":
            start = self._get_start(context)
            # 即使本次结束读数不可用，也不能向下一轮遗留初值。
            self._save_start(context, "")
            if start:
                end = self._read_crystal(context)
                if end:
                    profit = int(end) - int(start)
                    self.custom_notify(context, f"初始水晶: {start}, 结束水晶: {end}, 收益: {profit}")
        return CustomAction.RunResult(success=True)

    def custom_notify(self, context: Context, msg: str):
        """自定义通知"""
        context.override_pipeline(
            {"custom通知": {"focus": {"Node.Recognition.Succeeded": msg}}}
        )
        context.run_task("custom通知")
