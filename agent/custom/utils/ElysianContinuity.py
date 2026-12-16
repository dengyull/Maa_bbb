"""跨任务续接减负标记。仅凭旧积分或角色名不能认定为同一局。"""
import json
import os
import re
from datetime import datetime

from .ElysianPolicy import (choice_rows, normalize, read_floor, read_score, read_shop_coins,
                            shop_page, shop_rows, signet_key)


def _terminal(items):
    # 放弃确认框后仍能读到 18/18、积分和银币，不能把它当作可恢复的关内画面。
    return any(re.search(r"是否放弃|结算后将清空|直接结算|挑战结束|点击空白处关闭界面|重新挑战本层|当前挑战进度",
                         i["text"]) for i in items)


def hud_identity(items):
    if _terminal(items):
        return None
    floor, score = read_floor(items), read_score(items)
    coins = [i["text"].strip() for i in items if i["box"][0] >= 1190
             and i["box"][1] < 60 and re.fullmatch(r"[0-9]{1,5}", i["text"].strip())]
    if not floor or not 8 <= floor[0] <= 18 or floor[1] not in (17, 18) or not score or len(coins) != 1:
        return None
    return floor, score, int(coins[0])


def _process_exited(pid):
    """只查询旧进程是否已退出。无权限、PID 复用或无法查询时都不接管。"""
    if os.name != "nt" or type(pid) is not int or not 0 < pid < 2**32 or pid == os.getpid():
        return False
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return ctypes.get_last_error() == 87  # ERROR_INVALID_PARAMETER：PID 不存在
    try:
        return kernel.WaitForSingleObject(handle, 0) == 0
    finally:
        kernel.CloseHandle(handle)


def _interrupted(saved, last):
    if "last_frame" not in saved and "settlement_requested" not in saved:
        return saved["result"] == "已停止"  # 兼容旧版主动停止记录。
    if saved.get("settlement_requested") is not False or saved.get("last_frame") != last.name:
        return False
    if saved["result"] in ("已停止", "异常停止"):
        return True
    if saved["result"] != "运行中" or not _process_exited(saved.get("pid")):
        return False
    # 进程崩溃时可能只写出了状态，拒绝用很早以前留存的画面补最后一帧。
    at = datetime.fromtimestamp(int(last.name.split("-")[0]) / 1e9)
    return -1 <= (datetime.fromisoformat(saved["updated_at"]) - at).total_seconds() <= 30


def _boundary(frames, *, end=False):
    """读取任务交界的第一张完整 HUD 和遮挡它的菜单。不可跨过未知画面。"""
    panel = balance = None
    # 实测同一商店连续留图 80 张；接管时只需退出菜单，不允许先购物再补对余额。
    for frame in (reversed(frames[-128:]) if end else frames[:8]):
        items = json.loads(frame.read_text("utf-8"))
        if _terminal(items):
            break
        if {"战况报告", "往世乐土", "状态列表"} <= {
                i["text"].strip() for i in items if i["box"][0] < 210}:
            continue
        if shop_page(items):
            coins = read_shop_coins(items)
            goods = tuple((normalize(r["title"]), r["price"]) for r in shop_rows(items))
            if coins is None or (panel is None and not goods):
                break
            if panel is None:
                panel = ("shop", coins, goods)
            if panel[0] != "shop":
                break
            if balance is not None and coins != balance and (
                    not end or not any(price == coins - balance for _, price in goods)):
                break
            balance = coins
            continue
        if any(i["text"].strip() == "选择刻印" and i["box"][0] >= 970 and i["box"][1] >= 605
               for i in items):
            titles = tuple(r["text"] for r in choice_rows(items))
            if not titles or (panel and panel != ("choice", titles)):
                break
            panel = ("choice", titles)
            continue
        identity = hud_identity(items)
        if not identity:
            break
        if balance is not None:
            if identity[2] != balance:
                break
            # 商店不改层数、得分。任务边界取实际可见的余额，并要求两侧商品和价格也相同。
            identity = identity[:2] + (panel[1],)
        return identity, panel
    return None, None


def _interrupted_animation(frames, saved, identity):
    """战斗演出短暂遮住 HUD。只接受紧接两张相同战斗 HUD 的短暂空帧。"""
    floor, total = identity[0]
    if (not 8 <= floor < 17 or saved.get("phase") != "等待画面"
            or saved.get("last_frame") != frames[-1].name):
        return False
    events = (frames[-1].parent / "events.log").read_text("utf-8").splitlines()
    label = f"第 {floor} / {total} 层 · "
    if (len(events) < 2 or not events[-2][9:].startswith(label + "战斗 · ")
            or not events[-1][9:].startswith(label + "等待画面 · ")):
        return False
    # 仅限最后 8 秒内至多三帧没有有效文字的演出。不得越过菜单、分数或其它楼层。
    end = int(frames[-1].name.split("-")[0])
    same = 0
    for path in reversed(frames[-5:]):
        if end - int(path.name.split("-")[0]) > 8_000_000_000:
            return False
        items = json.loads(path.read_text("utf-8"))
        if hud_identity(items) == identity:
            same += 1
            if same == 2:
                return True
        elif (same or len(items) > 4 or
              any(not re.fullmatch(r"[A-Za-z0-9]{1,3}", row["text"].strip()) for row in items)):
            return False
    return False


def _extra_gate_verified(frames, score):
    """中途停止在额外房间时，核对首领得分上升、英桀门文字及进门前积分。"""
    gate = False
    for frame in reversed(frames[-80:]):
        items = json.loads(frame.read_text("utf-8"))
        if _terminal(items):
            return False
        floor = read_floor(items)
        if not floor or floor[0] == 18:
            continue
        if floor not in ((17, 17), (17, 18)):
            break
        value = read_score(items)
        if value is None:
            continue
        if value != score:
            return gate and 0 < value < score
        if any(i["text"].strip() == "前往" for i in items) and any(
                i["box"][0] < 320 and re.search("下一层.*(作战|挑战)", i["text"]) for i in items):
            gate = True
    return False


def reduced_origin(output, state, identity, required, *, shop_visits=None):
    """只回溯首尾画面一致的相邻中断。整条链核验通过后才合并已完成的商店楼层。"""
    if not (identity and output and state.role_verified and state.build_verified) or state.trial:
        return None
    if identity[0] != (state.floor, state.total):
        return None
    owned = {signet_key(title) for title in state.acquired}
    completed = set()
    try:
        current = sorted(output.glob("*-floor*.json"))
        panel = None
        if current:
            opening, panel = _boundary(current)
            if opening != identity:
                return None
        history = sorted((p for p in output.parent.iterdir() if p.name < output.name
                          and re.fullmatch(r"\d{8}-\d{6}", p.name) and p.is_dir()), reverse=True)
        start = datetime.strptime(output.name, "%Y%m%d-%H%M%S")
        for previous in history[:5]:
            saved = json.loads((previous / "state.json").read_text("utf-8"))
            gap = (start - datetime.fromisoformat(saved["updated_at"])).total_seconds()
            if (not 0 <= gap <= 1800 or saved["trial"]
                    or not (saved["role_verified"] and saved["build_verified"])
                    or (saved["role"], saved["variant"]) != (state.role, state.variant)):
                return None
            saved_floor = saved["floor"], saved["total"]
            extra = identity[0][0] == 18
            # 进门后的第一帧可能先于楼层二次复核就被保存，此时状态仍在 17 层。
            if saved_floor != identity[0] and not (extra and saved_floor in ((17, 17), (17, 18))):
                return None
            owned &= {signet_key(title) for title in saved["acquired"]}
            if signet_key(required) not in owned or sum(len(key) >= 4 for key in owned) < 2:
                return None
            frames = sorted(previous.glob("*-floor*.json"))
            if not frames or not _interrupted(saved, frames[-1]):
                return None
            boundary = _boundary(frames, end=True)
            if boundary != (identity, panel) and not (
                    boundary == (None, None) and panel is None and _interrupted_animation(frames, saved, identity)):
                return None
            # 只有 leave_shop 记录的楼层表示已完成。旧版本中间一段可能没有继承前一段的记录。
            visits = saved.get("shop_visits")
            if isinstance(visits, list):
                completed.update(f for f in visits if type(f) is int and 1 <= f <= min(saved_floor[0], state.floor))
            first = json.loads(frames[0].read_text("utf-8"))
            opening, panel = _boundary(frames)
            reduced = any(i["box"][0] < 310 and i["box"][1] < 75 and
                          re.fullmatch(r"抵[达達][层層][数數][-－—–:：]?[减減][负負][层層]", i["text"].strip())
                          for i in first)
            # 连续在额外房间中断可逐段回溯。真正从 17 跨到 18 的那段仍须验证进门。
            if extra and (reduced or opening != identity) and not _extra_gate_verified(frames, identity[1]):
                return None
            if reduced:
                if _terminal(first) or read_floor(first):
                    return None
                if shop_visits is not None:
                    shop_visits[:] = sorted(completed.union(shop_visits))
                return previous.name
            identity = opening
            if not identity:
                return None
            start = datetime.strptime(previous.name, "%Y%m%d-%H%M%S")
    except (OSError, OverflowError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        # 缺帧、残缺日志或旧格式一概不沿用减负标记。
        return None
    return None
