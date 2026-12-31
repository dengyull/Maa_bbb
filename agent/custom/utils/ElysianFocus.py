"""乐土 Win32 输入守卫。失焦后只切回原游戏，不沿用旧的战斗决定。"""
import ctypes
from ctypes import wintypes
import time

import numpy as np


class FocusInterrupted(RuntimeError):
    """关内要退出当前动作，先释放按键，再从新截图重做判断。"""


def _owner(hwnd):
    from ..action.DesktopExit import game_window, window_pid
    return window_pid(hwnd) if game_window() == hwnd else None


def _refocus(hwnd, pid):
    """只请求系统激活原窗口。结果由后续前台和遮挡检测确认。"""
    if _owner(hwnd) != pid:
        raise RuntimeError("原游戏进程或窗口已变化，取消切回")
    user = ctypes.windll.user32
    handle = wintypes.HWND(hwnd)
    if user.IsIconic(handle):
        user.ShowWindowAsync(handle, 9)  # SW_RESTORE
    return bool(user.SetForegroundWindow(handle))


def _screen_point(hwnd, point):
    user = ctypes.windll.user32
    handle = wintypes.HWND(hwnd)
    rect = wintypes.RECT()
    x, y = point
    if (not (0 <= x < 1280 and 0 <= y < 720)
            or not user.GetClientRect(handle, ctypes.byref(rect)) or rect.right <= 0 or rect.bottom <= 0):
        return None
    pt = wintypes.POINT(int(x * rect.right / 1280), int(y * rect.bottom / 720))
    return pt if user.ClientToScreen(handle, ctypes.byref(pt)) else None


def _visible(hwnd, point):
    user = ctypes.windll.user32
    handle = wintypes.HWND(hwnd)
    # 可见性检查只读取前台窗口，切回操作由 wait 统一限频。
    user.GetForegroundWindow.restype = wintypes.HWND
    if user.GetForegroundWindow() != hwnd or user.IsIconic(handle):
        return False
    if point is None:
        return True
    # 以当前调用线程的窗口坐标系换算。任务栏或其他窗口挡住落点时不按下。
    pt = _screen_point(hwnd, point)
    if pt is None:
        return False
    user.WindowFromPoint.restype = wintypes.HWND
    return user.WindowFromPoint(pt) == hwnd


def _same_page(before, after, point):
    if before is None or after is None or before.shape != after.shape or before.shape[:2] != (720, 1280):
        return False
    # 允许计时器和角色待机动画。按钮本身也必须保持原状。
    def changed(a, b):
        delta = np.abs(a[::3, ::3].astype(np.int16) - b[::3, ::3])
        return not delta.size or (np.max(delta, axis=2) > 38).mean() > .09

    if changed(before, after):
        return False
    if point is not None:
        x, y = map(int, point)
        area = np.s_[max(0, y-24):y+24, max(0, x-65):x+65]
        return not changed(before[area], after[area])
    return True


def win32_hwnd(context):
    controller = getattr(getattr(context, "tasker", None), "controller", None)
    info = getattr(controller, "info", None)
    if isinstance(info, dict) and info.get("type") == "win32":
        if not info.get("hwnd"):
            raise RuntimeError("桌面控制器未绑定游戏窗口")
        return int(info["hwnd"])
    return None


class _Focus:
    def __init__(self, tasker, hwnd, stage):
        self.tasker = tasker
        self.hwnd = hwnd
        self.pid = _owner(hwnd)
        if not self.pid:
            raise RuntimeError("未确认唯一的原游戏窗口，暂停输入")
        self.stage = stage
        self.interrupted = False
        self.point = None
        self.waits = 0
        self.budget = 120.
        self.seen = False

    def ready(self, point=None):
        if _owner(self.hwnd) != self.pid:
            raise RuntimeError("原游戏进程或窗口已变化，不向新窗口发送输入")
        return _visible(self.hwnd, point)

    def wait(self, point=None):
        start = time.monotonic()
        stable = None
        next_attempt = start
        attempts = 0
        self.waits += 1
        report = self.stage.report if self.stage is not None else print
        report("游戏失焦或落点被遮挡，暂停输入，检查原窗口")
        while True:
            if self.tasker.stopping or (self.stage is not None and self.stage.stop_event.is_set()):
                raise RuntimeError("等待游戏前台时任务已停止")
            now = time.monotonic()
            if now - start >= self.budget:
                raise RuntimeError("等待原游戏窗口累计超时，已停止并保留进度")
            if self.ready(point):
                if stable is None:
                    stable = now
                if now - stable >= .65:
                    break
            else:
                stable = None
                # 遮挡不一定是切走。游戏仍在前台时等待遮挡消失，不重复激活它。
                if now >= next_attempt and not _visible(self.hwnd, None):
                    accepted = _refocus(self.hwnd, self.pid)
                    attempts += 1
                    next_attempt = now + 2.
                    if attempts == 1 or attempts % 5 == 0:
                        status = "已受理" if accepted else "未受理，稍后重试"
                        report(f"请求切回原游戏窗口，第 {attempts} 次，系统{status}")
            time.sleep(.1)
        elapsed = time.monotonic() - start
        self.budget -= elapsed
        self.interrupted = False
        self.point = None
        report(f"原游戏窗口已恢复，切回请求 {attempts} 次，等待 {elapsed:.1f} 秒，重新读取画面")
        return elapsed

    def check(self, *, capture=False, point=None):
        if self.interrupted:
            raise FocusInterrupted("等待原窗口")
        if self.ready(point):
            return
        if self.stage is not None:
            self.interrupted, self.point = True, point
            raise FocusInterrupted("关内失焦，丢弃当前动作")
        # 战前在截图处直接等待。若已识别完毕、尚未按下，恢复后必须复核旧画面。
        controller = self.tasker.controller
        before = controller.cached_image if self.seen and not capture else None
        self.wait(point)
        if not capture:
            after = controller.post_screencap().wait().get()
            if not _same_page(before, after, point) or not self.ready(point):
                raise RuntimeError("前台恢复后无法确认原页面，取消旧操作")

    def recover(self):
        stage = self.stage
        if not stage.combat.release(self.tasker_context):
            raise RuntimeError("失焦时无法松开战斗按键")
        elapsed = self.wait(self.point)
        # 仅暂停已消耗的等待时间，不清零尝试次数或商店扣款记录。
        for key in ("floor_since", "progress_at", "nav_started", "enter_at", "gate_recovery_at"):
            if getattr(stage, key, 0):
                setattr(stage, key, getattr(stage, key) + elapsed)
        if stage.retry.started is not None:
            stage.retry.started += elapsed
        if stage._recovery:
            stage._recovery.since += elapsed
        stage.frame_target = stage.floor_candidate = stage.retry.hud = None
        stage.active_hud_frames = 0


class _Proxy:
    def __init__(self, raw, focus):
        self._raw = raw
        self.focus = focus

    def __getattr__(self, name):
        return getattr(self._raw, name)


class _Controller(_Proxy):
    def post_screencap(self):
        self.focus.check(capture=True)
        self.focus.seen = True
        return self._raw.post_screencap()

    def __getattr__(self, name):
        method = super().__getattr__(name)
        if name not in ("post_click", "post_touch_down", "post_touch_move", "post_swipe",
                        "post_key_down", "post_click_key", "post_scroll", "post_relative_move"):
            return method  # 松键、抬手必须始终可用

        def guarded(*args, **kwargs):
            point = None
            if name in ("post_click", "post_touch_down", "post_swipe") and len(args) >= 2:
                point = args[:2]
            self.focus.check(point=point)
            return method(*args, **kwargs)
        return guarded


class _Context(_Proxy):
    def __init__(self, context, focus):
        super().__init__(context, focus)
        self.tasker = _Proxy(context.tasker, focus)
        self.tasker.controller = _Controller(context.tasker.controller, focus)

    def run_action(self, name, *args, **kwargs):
        action = (kwargs.get("pipeline_override") or {}).get(name, {}).get("action", {})
        kind = action.get("type") if isinstance(action, dict) else action
        if not (name.startswith("桌面-松开") or name == "松开攻击_action" or kind in ("KeyUp", "TouchUp")):
            self.focus.check()
        return self._raw.run_action(name, *args, **kwargs)


def guard_preparation(context):
    hwnd = win32_hwnd(context)
    if not hwnd or isinstance(context, _Context):
        return context
    focus = _Focus(context.tasker, hwnd, None)
    focus.check(capture=True)
    return _Context(context, focus)


def retry_foreground_click(context, point):
    """导航已复核原页且消息点击无效时，向原游戏窗口补一次前台点击。"""
    if not isinstance(context, _Context) or context.focus.stage is not None:
        return False
    focus = context.focus
    focus.check(point=point)
    user = ctypes.windll.user32
    target = _screen_point(focus.hwnd, point)
    if (target is None or context.tasker.stopping or user.GetAsyncKeyState(1) & 0x8000
            or not user.SetCursorPos(target.x, target.y)):
        raise RuntimeError("无法安全定位游戏按钮，取消补点")
    time.sleep(.09)
    pos = wintypes.POINT()
    current = _screen_point(focus.hwnd, point)
    if (current is None or (current.x, current.y) != (target.x, target.y)
            or not user.GetCursorPos(ctypes.byref(pos)) or (pos.x, pos.y) != (target.x, target.y)
            or context.tasker.stopping or user.GetAsyncKeyState(1) & 0x8000 or not focus.ready(point)):
        raise RuntimeError("游戏窗口或鼠标位置已变化，取消补点")
    user.mouse_event(2, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTDOWN
    try:
        time.sleep(.24)
    finally:
        user.mouse_event(4, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTUP
    return True


def guard_stage(context, stage):
    hwnd = win32_hwnd(context)
    if not hwnd:
        return context
    focus = _Focus(context.tasker, hwnd, stage)
    focus.tasker_context = context
    return _Context(context, focus)


def check_combat_focus(context):
    if isinstance(context, _Context):
        context.focus.check()


def guarded_step(stage, halt):
    context = stage.context
    if not isinstance(context, _Context):
        return stage.step()
    try:
        context.focus.check()
        stage.step()
    except (RuntimeError, halt):
        # 战斗和移动模块会把输入异常转换为动作失败。只恢复已明确记录的失焦。
        if not context.focus.interrupted:
            raise
    if context.focus.interrupted:
        context.focus.recover()
