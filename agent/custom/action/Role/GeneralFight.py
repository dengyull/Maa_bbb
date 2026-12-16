"""
通用 战斗逻辑
v1.0.0
作者 miaojiuqing
"""
from maa.context import Context
from maa.custom_action import CustomAction

from ...utils.BattleCore import CombatActions


class GeneralFight(CustomAction):
    def run(
        self, context: Context, argv: CustomAction.RunArg
    ) -> CustomAction.RunResult:
        combat = CombatActions(context, "GeneralFight")
        # 画面切换或用户停止就结束本轮，把控制权交还识别节点。
        if combat.attack() and combat.use_skill():
            for _ in range(10):
                if not combat.attack() or not combat.wait_ms(50):
                    break
            else:
                if (combat.dodge() and combat.wait_ms(10) and combat.long_press_attack()
                        and combat.co_operation() and combat.use_ultimate_skill()):
                    combat.switch()
        return CustomAction.RunResult(success=True)
