"""仅供本机技能测试注册。正式任务和普通战斗试跑不会加载这个入口。"""
import time

from agent.custom.action.ElysianIntegration import (
    DEEP_NODE, DEPLOY_NODE, REDUCED_INFO, TEAM_NODE, ElysianConfigure, ElysianStage,
)
from agent.custom.action.ElysianPreparation import PreparationUI
from agent.custom.action.ElysianReturn import navigate
from agent.custom.action.ElysianRun import (
    RunHalt, TRIAL_RESULTS, _find_text, normalize_stage_text, stage_pause_page,
)
from agent.custom.utils.ElysianPolicy import read_floor, read_score


DONE = "两层技能试跑已结算"
STAGE = "乐土关内-接管"
START = "往世乐土-开始任务层"
PENDING = "往世乐土-有未完成的进度-直接结算"
ABANDON = [200, 565, 370, 155]
CONFIRM = [300, 430, 340, 130]


class SkillConfigure(ElysianConfigure):
    """只允许新开减负局。不给旧局、普通战斗及领奖链提供入口。"""

    def run(self, context, argv):
        ok = super().run(context, argv)
        if not ok or getattr(argv, "node_name", START) != START:
            return ok
        routes = context.get_node_data(DEEP_NODE)["next"]
        return context.override_pipeline({
            DEEP_NODE: {"next": [r for r in routes if r["name"] not in
                                 ("往世乐土-点击普通战斗", TEAM_NODE)]},
            PENDING: {"action": "DoNothing", "next": ["乐土关内-失败停止"]},
            "往世乐土-继续未完成的挑战": {"enabled": False},
            STAGE: {"next": [], "focus": {"Node.Action.Succeeded": DONE}},
        })


def confirmed_exit(rows, floor):
    text = normalize_stage_text("".join(item["text"] for item in rows))
    return bool("是否放弃并结算本次挑战" in text and "清空本轮" in text
                and "至少通关" not in text and "当前挑战进度" not in text
                and read_floor(rows) in ((floor, 17), (floor, 18))
                and _find_text(rows, "^放弃$", CONFIRM)
                and _find_text(rows, "^再想想$", [650, 430, 340, 130]))


class SkillStage(ElysianStage):
    trial_results = TRIAL_RESULTS | {DONE}

    def __init__(self):
        super().__init__()
        self.fought = []
        self.cleared = []
        self.exit_started = False
        self.reward_deadline = None

    def run(self, context, argv):
        if (context.get_hit_count(DEPLOY_NODE) != 1 or not context.get_hit_count(REDUCED_INFO)
                or context.get_hit_count(PENDING) or context.get_node_data(STAGE).get("next")):
            print("未确认本次唯一减负出击或试跑出口，拒绝接管", flush=True)
            return False
        return super().run(context, argv)

    def phase(self, name, detail=""):
        floor = self.state.floor
        if name == "战斗":
            if not (self.state.role_verified and self.state.build_verified and 8 <= floor <= 10):
                raise RunHalt("技能试跑未核实角色、流派或实战楼层")
            if floor not in self.fought:
                if len(self.fought) != len(self.cleared) or len(self.fought) >= 2:
                    raise RunHalt("技能试跑层数异常，不启动下一层战斗")
                self.fought.append(floor)
        elif name == "已获得刻印" and floor in self.fought and floor not in self.cleared:
            self.cleared.append(floor)
        super().phase(name, detail)

    def gate_panel(self):
        if len(self.fought) >= 2:
            raise RunHalt("第二战后仍在锚点面板，不继续传送")
        return super().gate_panel()

    def navigate_after_battle(self):
        if len(self.fought) < 2:
            return super().navigate_after_battle()
        if self.cleared != self.fought or self.state.floor != self.cleared[-1]:
            if self.reward_deadline is None:
                self.reward_deadline = time.monotonic() + 35
            if time.monotonic() >= self.reward_deadline:
                raise RunHalt("第二战未确认刻印，不传送或结算")
            self.phase("等候第二战奖励")
            return
        if self.exit_started or not (self.state.role_verified and self.state.build_verified):
            raise RunHalt("技能测试收尾状态异常，不重复发起结算")
        self.exit_started = True
        self.finish_skill()

    def finish_skill(self):
        floor = self.state.floor
        self.phase("技能测试收尾", f"战斗层 {self.cleared} 已各自出招、取得战后刻印")
        # 从这里起只执行退出动作，绝不把退出动画中的战斗失败交给重试流程。
        for _ in range(3):
            self.read()
            if read_floor(self.items) in ((floor, 17), (floor, 18)) and not self.signet_page():
                self.click(43, 36, 1)
            self.read()
            if stage_pause_page(self.text) and self.find("^放弃并结算$", ABANDON) and self.find(
                    "^继续战斗$", [840, 565, 440, 155]):
                break
            self.stop_event.wait(.45)
        else:
            raise RunHalt("两层后未核实暂停菜单，保留原局")
        self.phase("技能测试暂停", "选择放弃并结算")
        if not self.click_text("^放弃并结算$", ABANDON, .8):
            raise RunHalt("暂停页未找到放弃并结算")
        consecutive = 0
        for _ in range(6):
            self.read()
            consecutive = consecutive + 1 if confirmed_exit(self.items, floor) else 0
            if consecutive == 2:
                break
            self.stop_event.wait(.3)
        else:
            raise RunHalt("未连续核对同一楼层与放弃提示，保留确认框")
        self.phase("技能测试确认放弃", f"当前第 {floor} 层，得分 {read_score(self.items)}")
        if not self.click_text("^放弃$", CONFIRM, 1):
            raise RunHalt("未发送放弃动作")
        ui = PreparationUI(self.context, self.report)
        if not navigate(ui, abandoned_floor=floor):
            raise RunHalt("放弃后未能核实本局成绩和舰桥")
        self.read()
        self.phase(DONE, "已关闭未通关成绩并返回舰桥，不领奖或补刷")
        self.state.result = DONE
        raise RunHalt(DONE)
