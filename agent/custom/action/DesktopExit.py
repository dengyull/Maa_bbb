"""桌面端只在舰桥按 Esc，确认本次游戏窗口关闭后才结束任务。"""
import ctypes
import re
import time

from maa.custom_action import CustomAction


TITLES = ("崩坏3", "崩坏3 Steam版", "Honkai Impact 3", "崩壊3rd")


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
    if user.GetForegroundWindow() != hwnd:
        user.SetForegroundWindow(ctypes.c_void_p(hwnd))
        time.sleep(.25)
    return user.GetForegroundWindow() == hwnd


def window_pid(hwnd):
    pid = ctypes.c_ulong()
    ctypes.windll.user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
    return pid.value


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


class DesktopExit(CustomAction):
    def run(self, context, argv):
        hwnd = game_window()
        if not hwnd:
            print("无法唯一定位崩坏三窗口，停止退出", flush=True)
            return False
        controller = context.tasker.controller
        escapes = confirmations = 0
        for _ in range(12):
            if context.tasker.stopping:
                return False
            if not exists(hwnd):
                return bool(confirmations)
            frame = controller.post_screencap().wait().get()
            if frame is None:
                time.sleep(.5)
                continue
            ocr = context.run_recognition("桌面退出-询问和按钮", frame)
            dialog, point = quit_dialog(ocr.all_results if ocr and ocr.hit else [])
            if point:
                if confirmations >= 2 or context.tasker.stopping or not focused(hwnd):
                    return False
                if not controller.post_touch_down(*point).wait().succeeded:
                    return False
                try:
                    time.sleep(.14)
                finally:
                    released = controller.post_touch_up().wait().succeeded
                if not released:
                    return False
                confirmations += 1
                for _ in range(32):
                    if not exists(hwnd):
                        print("已确认本次崩坏三窗口关闭", flush=True)
                        return True
                    if context.tasker.stopping:
                        return False
                    time.sleep(.25)
                continue
            # 弹窗动画期间不再发 Esc，避免刚弹出就被关掉。
            if not dialog and not confirmations and escapes < 3:
                home = context.run_recognition("成功进入游戏主菜单", frame)
                if home and home.hit and not context.tasker.stopping and focused(hwnd):
                    if not controller.post_key_down(27).wait().succeeded:
                        return False
                    try:
                        time.sleep(.15)
                    finally:
                        released = controller.post_key_up(27).wait().succeeded
                    if not released:
                        return False
                    escapes += 1
                    time.sleep(1)
            time.sleep(.6)
        print("未确认游戏窗口关闭，保留现场", flush=True)
        return False
