"""乐土收尾只往舰桥走，不重进、不领奖，不改变本局的通关判定。"""
import time
from collections import Counter

from .ElysianRun import _find_text, retry_button, stage_pause_page
from ..utils import DesktopInput
from ..utils.ElysianFocus import guard_preparation
from ..utils.ElysianPolicy import normalize


HOME = "成功进入游戏主菜单"
FAIL = "乐土关内-失败停止"


def _center(box):
    x, y, w, h = box
    return int(x + w / 2), int(y + h / 2)


def _decision(rows, match, *, defeated, requested, paused, abandoned_floor=None):
    """所有依据必须来自同一截图。优先处理弹窗，禁止穿透到底层的返回键。"""
    text = normalize("".join(r["text"] for r in rows))

    def button(pattern, roi):
        item = _find_text(rows, pattern, roi)
        return _center(item["box"]) if item else None

    def target(name):
        box = match(name)
        return _center(box) if box is not None else None

    if retry := target("乐土入口-网络重试"):
        return "重连", retry
    if ("锈蚀之徽" in text or "记忆碎片" in text) and "上限" in text and not any(
            word in text for word in ("是否放弃", "直接结算", "继续挑战", "取消")):
        close = button("^(确定|确认)$", [300, 280, 700, 300])
        return ("关闭掉落上限提示", close) if close else None
    # 主动放弃后也会先出现“战斗失败”。等待本层成绩，防止点穿加载动画，
    # 不给这个分支任何结算旧局、重试或领取周常的权限。
    if abandoned_floor is not None:
        if any(k in text for k in ("是否放弃", "重新挑战本层", "直接结算", "继续挑战", "取消")):
            return None
        if ("超时" not in text and "抵达层数" not in text and
                button("^(战斗失败|挑战失败)$", [150, 80, 1000, 410])):
            return "关闭放弃后的战斗失败提示", (640, 640)
        if (all(k in text for k in ("挑战结束", "减负战斗", "到达层数", "挑战积分"))
                and button(f"^{abandoned_floor}$", [350, 210, 195, 96])):
            close = button("点击空白.*关闭界面", [300, 535, 680, 185])
            return ("关闭成绩页", close) if close else None
        return None
    if "提前结算" in text and "清空" in text:
        # 仅允许本次收尾刚刚从战败页发起的确认。进度页自带的结算按钮永远不按。
        yes = button("^确定$", [645, 355, 300, 140])
        no = button("^取消$", [340, 355, 300, 140])
        if yes and no:
            return ("确认本次战败结算", yes) if requested and "当前挑战进度" not in text else ("取消提前结算", no)
        return None
    if "是否放弃" in text or "是否退出" in text or "清空本轮" in text:
        cancel = button("^(再想想|取消)$", [290, 350, 700, 220])
        saved = ("保留进度", "保存进度", "保留本层", "保留挑战进度", "保存挑战进度")
        if paused and any(s in text for s in saved) and not any(
                s in text for s in ("不保留", "不保存", "结算", "清空", "无法", "不会", "丢失")):
            leave = button("^(退出|放弃|确定)$", [290, 350, 700, 220])
            if leave and cancel:
                return "保留进度退出", leave
        return ("取消未核实的退出", cancel) if cancel else None
    if "当前挑战进度" in text or ("继续挑战" in text and "直接结算" in text):
        # 退出进度预览，不在这里结算任何存档。
        back = button("^返回$", [0, 0, 152, 80])
        return ("退出进度预览", back) if back else None
    if any(k in text for k in ("重新挑战本层", "直接结算", "挑战得分")):
        if defeated and not requested and retry_button(rows, text) and button(
                r"^[0-9]{1,5}$", [1000, 310, 280, 150]):
            return "结算已战败的本局", button("^直接结算$", [990, 600, 290, 110])
        return None
    if "战斗失败" in text or "挑战失败" in text:
        if (defeated and "超时" not in text and "抵达层数" not in text
                and button("^(战斗失败|挑战失败)$", [150, 80, 1000, 410])):
            return "关闭战败提示", (640, 640)
        return None
    # 结算动画开始时标题和积分尚未出现，先点前景的空白提示，不能点透出的大厅返回。
    close = button("点击空白.*关闭界面", [300, 535, 680, 185])
    if requested and close:
        return "关闭成绩页", close
    if "挑战结束" in text or "挑战积分" in text or "挑战成功" in text:
        if close and "挑战积分" in text and ("到达层数" in text or "挑战难度" in text):
            return "关闭成绩页", close
        return None
    if stage_pause_page(text):
        # 中间的「放弃战斗」与左侧「放弃并结算」语义不同，绝不按后者。
        leave = button("^(暂离|保存并退出|放弃战斗)$", [420, 570, 425, 150])
        if leave and button("^继续战斗$", [840, 570, 440, 150]):
            return "退出当前战斗", leave
        if tab := button("^战况报告$", [0, 150, 230, 156]):
            return "查看退出选项", tab
        return None
    if ("抵达层数" in text and not any(k in text for k in ("选择刻印", "购买刻印", "确认购买"))
            and match("角色战斗-生命HUD") is not None):
        return "打开暂停菜单", (43, 36)
    if "关卡效果变化" in text or "關卡效果變化" in text:
        confirm = button("^(确认|確認)$", [480, 585, 320, 135])
        return ("关闭关卡效果变化", confirm) if confirm else None
    if match("舰桥-跨日签到页") is not None:
        close = target("乐土币-跨日签到返回")
        return ("关闭签到", close) if close else None
    if match("舰桥-活动广告遮挡") is not None:
        close = target("舰桥-关闭活动广告")
        return ("关闭舰桥广告", close) if close else None
    if any(word in text for word in ("是否", "消耗", "确认购买", "确定购买", "取消", "确认即将")):
        return None
    if match(HOME) is not None:
        return "舰桥", None
    if home := button("^(主菜单|主選單)$", [110, 0, 295, 75]) or target("点击返回主菜单"):
        return "返回主菜单", home
    if back := button("^[<《く]?返回$", [0, 0, 152, 80]) or target("往世乐土-打完领奖-领完奖点返回"):
        return "返回上级", back
    if "确定队伍" in text and ("快速编队" in text or "队伍增益" in text):
        return "退出选人", (119, 39)
    if close := target("点击叉叉"):
        return "关闭弹窗", close
    return None


def navigate(ui, *, defeated=False, on_defeat_settled=None, abandoned_floor=None):
    deadline = time.monotonic() + 60
    counts = Counter()
    pending = None
    blank = 0

    def match(name):
        detail = ui.context.run_recognition(name, ui.frame)
        if detail is None:
            raise RuntimeError(f"收尾识别失败，未确认{name}")
        return detail.box if detail.hit else None

    while time.monotonic() < deadline:
        rows = ui.read()
        text = normalize("".join(r["text"] for r in rows))
        if "数据已更新" in text or "重启游戏" in text or "重啟遊戲" in text or "數據已更新" in text:
            ui.log("检测到游戏热更新，保留当前进度，重启客户端后继续任务")
            return False
        awaiting = abandoned_floor if not counts["关闭成绩页"] else None
        action = _decision(rows, match, defeated=defeated, requested=bool(counts["结算已战败的本局"]),
                           paused=bool(counts["退出当前战斗"]), abandoned_floor=awaiting)
        if not action:
            pending = None
            blank += 1
            if blank >= (24 if defeated or counts or awaiting is not None else 5):
                break
            ui.wait(.4)
            continue
        blank = 0
        name, point = action
        if name in ("舰桥", "结算已战败的本局", "确认本次战败结算", "退出当前战斗", "保留进度退出"):
            if pending != name:
                pending = name
                ui.wait(.35)
                continue
            if name == "舰桥":
                ui.log("连续两帧确认已返回舰桥")
                if (on_defeat_settled and counts["结算已战败的本局"] and counts["关闭成绩页"]):
                    on_defeat_settled()
                return True
        pending = None
        limit = {"返回上级": 6, "结算已战败的本局": 1, "确认本次战败结算": 1,
                 "退出当前战斗": 1, "保留进度退出": 1}.get(name, 3)
        if counts[name] >= limit:
            break
        counts[name] += 1
        ui.log(f"乐土收尾 · {name}")
        ui.tap(*point, delay=1.2)
    ui.log("乐土收尾未能确认舰桥，未启动新挑战")
    return False


def return_to_bridge(context, report, *, defeated=False, on_defeat_settled=None):
    from .ElysianPreparation import PreparationUI
    if context.tasker.stopping:
        return False
    # 领奖过程中可能在按住 Alt 与抬键之间失败，先解除本任务的按键。
    if DesktopInput.available(context) and context.get_hit_count("往世乐土-打完领奖-按住alt后点击进入-按住"):
        DesktopInput.release(context, True)
    ui = PreparationUI(guard_preparation(context), report)
    return navigate(ui, defeated=defeated, on_defeat_settled=on_defeat_settled)
