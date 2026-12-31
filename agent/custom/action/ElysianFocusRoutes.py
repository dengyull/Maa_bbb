"""为本次乐土导航补齐失败出口，在 Win32 上额外保护原生输入。"""
import time

from maa.context import Context

from .ElysianReturn import FAIL
from ..utils.ElysianFocus import guard_preparation, retry_foreground_click, win32_hwnd


_ENTRY = "往世乐土-入口分流"
_COINS = "乐土币-分流"
_INPUT = "乐土导航-执行原生输入"
_EFFECTS_CONFIRM = "乐土战前-确认关卡效果变化"
_DEPLOY = "乐土战前-确认出击"
# 松键和抬手必须能在失焦时执行。
_INPUTS = {
    "Click", "LongPress", "Swipe", "MultiSwipe", "Scroll", "TouchDown", "TouchMove",
    "ClickKey", "LongPressKey", "KeyDown", "InputText",
}


def native_action(action):
    """重复配置战前链时，仍按原始动作判断出击节点。"""
    param = action.get("param", {})
    if action.get("type") == "Custom" and param.get("custom_action") == "ElysianConfigure":
        value = param.get("custom_action_param")
        if isinstance(value, dict) and isinstance(value.get("focus_action"), dict):
            return value["focus_action"]
    return action


def protect_routes(context, patch):
    """按待提交的实际跳转图包装输入。补刷分流改变后只需从该分流重新检查。"""
    entry = _ENTRY if _ENTRY in patch else _COINS
    if entry not in patch:
        return
    desktop = bool(win32_hwnd(context))
    # Resource 离线预览没有上下文。只在实际任务内修改可达节点，不能影响其他任务。
    cleanup = isinstance(context, Context) and bool(context.get_node_data(FAIL))
    if not desktop and not cleanup:
        return
    # 在副本上让 Maa 合并资源、简写节点和本轮动态配置，避免提前改动任务。
    graph = context.clone()
    if not graph.override_pipeline(patch):
        raise ValueError("无法解析乐土导航跳转")
    pending = [entry]
    visited = set()
    while pending:
        name = pending.pop()
        if name in visited:
            continue
        visited.add(name)
        node = graph.get_node_data(name)
        if not node or not node.get("enabled", True):
            continue
        for key in ("next", "on_error"):
            for edge in node.get(key, []):
                if not edge.get("anchor"):
                    pending.append(edge["name"])
        action = node["action"]
        params = action.get("param", {}).get("custom_action_param")
        terminal = isinstance(params, dict) and params.get("failure")
        # JumpBack 子动作失败时不会继承父节点的 on_error。不要覆盖专门的恢复路径。
        if cleanup and not node.get("on_error") and not terminal and name != FAIL:
            patch.setdefault(name, {})["on_error"] = [FAIL]
        if desktop and action["type"] in _INPUTS:
            # 原识别、JumpBack、重复次数和前后延时全部由外层节点保留。
            patch.setdefault(name, {})["action"] = {"type": "Custom", "param": {
                "custom_action": "ElysianConfigure", "custom_action_param": {"focus_action": action},
            }}


def _click_point(action, box):
    """按 Maa 的目标框和偏移检查按钮中心是否被其他窗口遮挡。"""
    if action["type"] not in ("Click", "LongPress"):
        return None
    param = action["param"]
    target = param.get("target", True)
    if target is True:
        target = box
    if target is None or isinstance(target, str):
        return None  # 引用其他节点的目标由 Maa 解析
    x, y, w, h = target
    dx, dy, dw, dh = param.get("target_offset", (0, 0, 0, 0))
    return x + dx + (w + dw) // 2, y + dy + (h + dh) // 2


def _retry_effects(context, action, point):
    """消息点击可能已派发但未生效，补按后仍由后继节点确认弹窗消失。"""
    if point is None or not (615 <= point[0] <= 665 and 640 <= point[1] <= 670):
        return
    for delay in (.55, .25):
        time.sleep(delay)
        if context.tasker.stopping:
            return
        frame = context.tasker.controller.post_screencap().wait().get()
        if getattr(frame, "shape", None) != (720, 1280, 3):
            return
        # 确认文字两侧必须为亮起的金色按钮，排除倒计时、转场和遮罩。
        for x in (550, 730):
            b, g, r = frame[643:663, x-10:x+10].transpose(2, 0, 1)
            if ((r > 215) & (g > 165) & (b < 180) & (r > g)).mean() < .8:
                return
        # 复用组合识别，同帧同时核对标题与底部「确认」，不能只看一个按钮。
        result = context.run_recognition(_EFFECTS_CONFIRM, frame)
        if not result or not result.hit or result.algorithm != "And":
            return
        current = _click_point(action, result.box)
        if current is None or any(abs(a - b) > 5 for a, b in zip(point, current)):
            return
    if not context.tasker.stopping and retry_foreground_click(context, current):
        print("关卡效果变化仍未关闭，已复核并前台补按一次确认", flush=True)


def _retry_deploy(context, point):
    """加载时旧队伍页可能短暂残留。等转场后仍停在可出击的队伍页才补一次。"""
    if point is None or not (1110 <= point[0] <= 1145 and 660 <= point[1] <= 685):
        return
    waits = context.focus.waits
    for delay in (3.5, .65):
        time.sleep(delay)
        if context.tasker.stopping:
            return
        frame = context.tasker.controller.post_screencap().wait().get()
        if getattr(frame, "shape", None) != (720, 1280, 3) or context.focus.waits != waits:
            return
        for x in (1030, 1220):
            b, g, r = frame[662:682, x-10:x+10].transpose(2, 0, 1)
            if ((r > 220) & (g > 185) & (b < 135)).mean() < .85:
                return
        team = context.run_recognition(_DEPLOY, frame)
        if not team or not team.hit or team.algorithm != "TemplateMatch":
            return
        button = context.run_recognition("乐土战前-复核出击按钮", frame)
        if not button or not button.hit or button.algorithm != "OCR":
            return
        x, y, w, h = button.box
        if not (x <= point[0] < x + w and y <= point[1] < y + h):
            return
    if not context.tasker.stopping and retry_foreground_click(context, point):
        print("已复核队伍页和开始战斗按钮，前台补按一次出击", flush=True)


def run_guarded(context, argv, params):
    """等待过前台恢复时，重新识别并用新命中框执行原生动作。"""
    action = params.get("focus_action")
    if not isinstance(action, dict) or action.get("type") not in _INPUTS:
        return False
    guarded = guard_preparation(context)
    focus = getattr(guarded, "focus", None)
    if focus is None:
        # 仅 Win32 绑定成功的任务才有此包装，不能在控制器丢失后直通输入。
        return False
    box = argv.box
    point = _click_point(action, box)
    if point is not None and not focus.waits:
        focus.check(capture=True, point=point)
    if focus.waits:
        frame = guarded.tasker.controller.post_screencap().wait().get()
        if frame is None:
            return False
        if argv.node_name == "点击主菜单处的出击":
            ad = guarded.run_recognition("舰桥-活动广告遮挡", frame)
            if ad is None or ad.hit:
                return False
        result = guarded.run_recognition(argv.node_name, frame)
        if not result or not result.hit or result.algorithm == "DirectHit":
            return False
        box = result.box
        point = _click_point(action, box)
        focus.check(point=point)
    # 使用独立动作节点，避免再进入 ElysianConfigure 或重复执行外层延时和跳转。
    detail = guarded.run_action(_INPUT, box=box, pipeline_override={
        _INPUT: {"action": action, "pre_delay": 0, "post_delay": 0},
    })
    if not detail or not detail.success:
        return False
    if argv.node_name == _EFFECTS_CONFIRM and action["type"] == "Click":
        _retry_effects(guarded, action, point)
    elif argv.node_name == _DEPLOY and action["type"] == "Click":
        _retry_deploy(guarded, point)
    return True
