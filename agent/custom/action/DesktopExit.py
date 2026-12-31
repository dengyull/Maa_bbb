"""桌面退出任务。只在舰桥按 Esc，关闭前复核当前页面和原游戏窗口。"""
import ctypes
import re
import threading
import time

from maa.custom_action import CustomAction

from ..utils import DesktopInput
from ..utils.ElysianRoster import visible_cards
from ..utils.ShowMenu import decide_menu, event_hub
from ..utils.ShowRound import Screen


TITLES = ("崩坏3", "崩坏3 Steam版", "Honkai Impact 3", "崩壊3rd")
WM_CLOSE = 0x0010
_show_results = {}
_show_lock = threading.Lock()
_SHOW_STEPS = {"特别演出-OCR", "特别演出-舰桥", DesktopInput.HOLD_NODE, DesktopInput.RELEASE_NODE}


def mark_show_status(context, complete: bool):
    """每日胜场开始时登记未完成，达标后用同一个任务号更新。"""
    get_job = getattr(context, "get_task_job", None)
    job_id = getattr(get_job(), "job_id", None) if get_job else None
    if not isinstance(job_id, int):
        return
    with _show_lock:
        _show_results[job_id] = complete
        # 用户可能没有勾选退出。只保留最近的少量任务，不写入共享资源或配置。
        if len(_show_results) > 32:
            del _show_results[next(iter(_show_results))]


def _take_show_status(tasker, task_id):
    """仅限同一 Tasker 紧接活动的准备退出。内部识别和按键也会分配任务号。"""
    if not isinstance(task_id, int):
        return None
    with _show_lock:
        candidates = sorted((k for k in _show_results if k < task_id), reverse=True)
    for previous in candidates:
        detail = tasker.get_task_detail(previous)
        if not detail or detail.entry != "特别演出-开始任务层":
            continue
        # 从退出向前核对，只跳过本活动的内部步骤。缺失记录或插入其他任务都不沿用标记。
        for step in range(task_id - 1, previous, -1):
            inner = tasker.get_task_detail(step)
            if not inner or inner.entry not in _SHOW_STEPS:
                return None
        with _show_lock:
            return _show_results.pop(previous, None)
    return None


def _unfinished_elysian(tasker, task_id):
    """退出紧跟未完成的乐土时保留现场。单独执行退出仍按原页面核验。"""
    query = getattr(tasker, "get_task_detail", None)
    if not query or not isinstance(task_id, int):
        return False
    for step in range(task_id - 1, max(0, task_id - 513), -1):
        detail = query(step)
        if not detail:
            break
        if detail.entry == "往世乐土-开始任务层":
            return not detail.status.succeeded
        if detail.entry not in ("自定义信息_为了防止重复所以名字长一点", "乐土刷级-通用-关卡效果变化",
                                "乐土自动-OCR", DesktopInput.HOLD_NODE, DesktopInput.RELEASE_NODE):
            break
    return False


def show_exit_page(screen):
    """活动完成记录和同帧菜单必须同时成立。200/200 为活动额度，不能代替每日胜场。"""
    hub = event_hub(screen)
    if hub and hub[0] == "claimed":
        return "特别演出每日奖励已领取"
    # 即使额度已满，也必须核对能否新开局，拒绝有未完成对局的「继续对战」。
    action = decide_menu(screen.rows, require_wins=True)
    if action and action[0] == "start" and screen.hit("^夺幕同台$", 550, 155, 730, 227):
        return "夺幕同台大厅"
    if (action and action[0] == "duel" and screen.hit("^特[别別]演出大作战$")
            and screen.hit("^(演出安排|幕布之后|表演指南|剧务处)$")):
        return "特别演出活动首页"
    return None


def game_window():
    if not hasattr(ctypes, "windll"):
        return None
    user = ctypes.windll.user32
    # FindWindowW 只能找到第一个同名窗口，不能据此认定只有一个游戏实例。
    find = user.FindWindowExW
    find.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p]
    find.restype = ctypes.c_void_p
    match = None
    for name in TITLES:
        hwnd = find(None, None, "UnityWndClass", name)
        if hwnd:
            if match or find(None, hwnd, "UnityWndClass", name):
                return None
            match = hwnd
    return match


def exists(hwnd):
    return bool(ctypes.windll.user32.IsWindow(ctypes.c_void_p(hwnd)))


def focused(hwnd):
    user = ctypes.windll.user32
    user.GetForegroundWindow.restype = ctypes.c_void_p
    return user.GetForegroundWindow() == hwnd


def window_pid(hwnd):
    pid = ctypes.c_ulong()
    ctypes.windll.user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
    return pid.value


def request_close(hwnd):
    return bool(ctypes.windll.user32.PostMessageW(ctypes.c_void_p(hwnd), WM_CLOSE, 0, 0))


def quit_dialog(rows):
    """要求同帧出现退出游戏提问和独立的肯定按钮。其他退出或结算弹窗不处理。"""
    question = False
    buttons = []
    for row in rows:
        x, y, w, h = row.box
        cx, cy = int(x + w/2), int(y + h/2)
        text = re.sub(r"\s+", "", row.text)
        if 310 <= cx <= 970 and 210 <= cy <= 365 and re.search(
                r"(?:真的要|是否|确定要|確定要)退出[游遊][戏戲]", text):
            question = True
        if 650 <= cx <= 1000 and 370 <= cy <= 540 and re.fullmatch(
                r"是|是的|确[定认]|確[定認]|退出(?:[游遊][戏戲])?", text):
            buttons.append((cx, cy))
    return question, buttons[0] if question and len(buttons) == 1 else None


def other_dialog(rows):
    # 中央还有疑似确认框时，不能凭遮罩下面的底栏或舰桥图标继续。
    return any(re.search(r"是否|退出|取消|确[定认]|確[定認]|提示|暂停|暫停|^(?:是的?|否)$",
                         re.sub(r"\s+", "", row.text)) for row in rows)


def deep_sequence_page(context, frame, rows):
    """深层入口在奖励进度条上方。只识别当前帧，不执行深层节点的战前动作。"""
    # 难度下拉菜单与关卡效果弹窗都可能露出背后的底栏。
    if (frame[260:520, 600:840] > 215).mean() > .65:
        return False
    node = "乐土自动-OCR"
    header = context.run_recognition(node, frame, {node: {"roi": [470, 51, 650, 165]}})
    if not header or not header.hit:
        return False
    for row in (*header.all_results, *rows):
        if re.search(r"[关關]卡效果[变變]化|[当當]前挑[战戰][进進]度|[继繼][续續]挑[战戰]|直接[结結]算",
                     re.sub(r"\s+", "", row.text)):
            return False
    if not any(490 <= r.box[0] <= 565 and 65 <= r.box[1] <= 100
               and re.match(r"本期剩[余餘][时時][间間]", re.sub(r"\s+", "", r.text))
               for r in header.all_results):
        return False
    bottom = context.run_recognition(node, frame, {node: {"roi": [400, 527, 870, 82]}})
    if not bottom or not bottom.hit:
        return False
    score, start = [], []
    for row in bottom.all_results:
        x, y, w, h = row.box
        if 450 <= x+w/2 <= 595 and 535 <= y+h/2 <= 569:
            score.append(re.sub(r"\s+", "", row.text))
        if 1060 <= x+w/2 <= 1215 and 540 <= y+h/2 <= 595:
            start.append(re.sub(r"\s+", "", row.text))
    return (score in (["预计通关积分"], ["預計通關積分"])
            and start in (["开始战斗"], ["開始戰鬥"]))


def verified_exit_page(context, frame, rows):
    """核对底栏按钮以及同帧页面特征。战败页只请求关窗，不触碰重试或结算。"""
    if getattr(frame, "shape", None) != (720, 1280, 3):
        return None
    deep = context.run_recognition("往世乐土-已进入深层序列", frame)
    if deep and deep.hit:
        return "深层序列" if deep_sequence_page(context, frame, rows) else None
    node = "乐土自动-OCR"
    result = context.run_recognition(node, frame, {node: {"roi": [744, 617, 533, 92]}})
    if not result or not result.hit:
        return None
    labels = []
    for row in result.all_results:
        x, y, w, h = row.box
        if 642 <= y + h/2 <= 691:
            labels.append((x + w/2, re.sub(r"\s+", "", row.text)))
    right = [s for x, s in labels if 1080 <= x <= 1225]
    if len(right) != 1:
        return None
    if right[0] in ("确定队伍", "確定隊伍"):
        if (any(890 <= x <= 1020 and s in ("角色详情", "角色詳情") for x, s in labels)
                and len({x for x, _ in visible_cards(frame)}) >= 3):
            return "选人"
    elif right[0] in ("开始战斗", "開始戰鬥"):
        team = context.run_recognition("往世乐土-已进入三位导航界面", frame)
        if team and team.hit:
            return "战前队伍"
    elif right[0] in ("直接结算", "直接結算"):
        retry = [s for x, s in labels if 820 <= x <= 950]
        if len(retry) == 1 and retry[0] in ("重新挑战本层", "重新挑戰本層"):
            for row in rows:
                x, y, w, h = row.box
                if (785 <= x + w/2 <= 910 and 350 <= y + h/2 <= 410
                        and re.sub(r"\s+", "", row.text) in ("挑战得分", "挑戰得分")):
                    return "乐土战败"
    return None


def wait_closed(tasker, hwnd):
    for _ in range(32):
        if tasker.stopping:
            return False
        if not exists(hwnd):
            print("已确认本次崩坏三窗口关闭", flush=True)
            return True
        time.sleep(.25)
    return False


class DesktopExit(CustomAction):
    def run(self, context, argv):
        if (getattr(argv, "node_name", None) != "关闭游戏"
                or getattr(getattr(argv, "task_detail", None), "entry", None) != "准备退出"):
            return False
        show = _take_show_status(context.tasker, getattr(argv.task_detail, "task_id", None)) if context else None
        if show is False:
            print("本轮特别演出每日胜场未确认完成，保留现场", flush=True)
            return False
        if context and _unfinished_elysian(context.tasker, getattr(argv.task_detail, "task_id", None)):
            print("上一项乐土任务未完成，保留进度和当前游戏窗口", flush=True)
            return False
        hwnd = game_window()
        if not hwnd or not (pid := window_pid(hwnd)):
            print("无法唯一定位崩坏三窗口，停止退出", flush=True)
            return False
        tasker = context.tasker
        controller = tasker.controller

        def ready():
            return (game_window() == hwnd and window_pid(hwnd) == pid and focused(hwnd)
                    and not tasker.stopping)

        escapes = confirmations = 0
        previous = None
        close_sent = touch_failed = False
        for _ in range(12):
            if tasker.stopping:
                return False
            if not exists(hwnd):
                return bool(confirmations or close_sent)
            if not ready():
                return False
            frame = controller.post_screencap().wait().get()
            if frame is None:
                previous = None
                time.sleep(.5)
                continue
            ocr = context.run_recognition("桌面退出-询问和按钮", frame)
            if ocr is None or tasker.stopping:
                return False
            rows = ocr.all_results if ocr.hit else []
            event = None
            if show:
                result = context.run_recognition("特别演出-OCR", frame)
                if not result or not result.hit:
                    previous = None
                    time.sleep(.5)
                    continue
                event = Screen([{"text": r.text, "box": list(r.box)} for r in result.all_results])
                if event.stage or event.hit(
                    "戏注|剩余刷新次数|继续对战|对局结束|对战结束|胜利累计|积分结算|积分变化|"
                    "对局胜利|完美胜利|对局失败|对战失败|活力值结算|是否确认出战"
                ):
                    print("特别演出仍在对局或结算中，保留现场", flush=True)
                    return False
            dialog, point = quit_dialog(rows)
            candidate = None
            if point and confirmations < 2 and not touch_failed:
                if not ready():
                    return False
                if not controller.post_touch_down(*point).wait().succeeded:
                    touch_failed = True
                    candidate = "退出确认"
                else:
                    try:
                        time.sleep(.14)
                    finally:
                        released = controller.post_touch_up().wait().succeeded
                    if not released:
                        return False
                    confirmations += 1
                    if wait_closed(tasker, hwnd):
                        return True
            elif point:
                candidate = "退出确认"
            # 弹窗动画期间不再发 Esc，避免刚弹出就被关掉。
            elif not dialog and not confirmations and not close_sent and not other_dialog(rows):
                # 跨日签到覆盖舰桥，不能点领取，也不能把透出的舰桥按钮当作可操作界面。
                signin = (getattr(frame, "shape", None) == (720, 1280, 3)
                          and context.run_recognition("舰桥-跨日签到页", frame))
                if event and (event.hit("^(夺幕同台|对战记录|每日胜场)$") or event_hub(event)):
                    # 遮罩中有时也能识别到舰桥按钮，不在活动菜单或未领任务页按 Esc。
                    candidate = show_exit_page(event)
                elif signin and signin.hit:
                    candidate = "跨日签到页"
                elif (home := context.run_recognition("成功进入游戏主菜单", frame)) and home.hit:
                    if not ready():
                        return False
                    if escapes >= 3 or not controller.post_key_down(27).wait().succeeded:
                        escapes = 3
                        candidate = "舰桥"
                    else:
                        try:
                            time.sleep(.15)
                        finally:
                            released = controller.post_key_up(27).wait().succeeded
                        if not released:
                            return False
                        escapes += 1
                        time.sleep(1)
                elif not event:
                    candidate = verified_exit_page(context, frame, rows)
            # 只在连续两帧均明确识别为同一安全页面时，向原窗口发一次关闭请求。
            # 若正常关闭引出游戏自己的退出确认，仍按上面的同帧问句和按钮规则处理。
            if candidate and candidate == previous and not close_sent:
                if not ready() or not request_close(hwnd):
                    return False
                close_sent = True
                print(f"已在{candidate}请求正常关闭游戏窗口", flush=True)
                if wait_closed(tasker, hwnd):
                    return True
            previous = candidate
            time.sleep(.6)
        print("未确认游戏窗口关闭，保留现场", flush=True)
        return False
