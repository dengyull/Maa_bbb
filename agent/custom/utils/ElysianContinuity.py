"""跨任务续接减负标记。仅凭旧积分或角色名不能认定为同一局。"""
import json
import os
import re
from datetime import datetime

from .ElysianDifficulty import DIFFICULTIES
from .ElysianPolicy import (choice_rows, normalize, read_floor, read_score, read_shop_coins,
                            shop_page, shop_rows, signet_key)


def _terminal(items):
    # 放弃确认框后仍能读到 18/18、积分和银币，不能把它当作可恢复的关内画面。
    return any(re.search(r"是否放弃|结算后将清空|直接结算|挑战结束|点击空白处关闭界面|重新挑战本层|当前挑战进度",
                         i["text"]) for i in items)


def _hud_coins(items):
    coins = [i["text"].strip() for i in items if i["box"][0] >= 1190
             and i["box"][1] < 60 and re.fullmatch(r"[0-9]{1,5}", i["text"].strip())]
    return int(coins[0]) if len(coins) == 1 else None


def hud_identity(items):
    if _terminal(items):
        return None
    floor, score, coins = read_floor(items), read_score(items), _hud_coins(items)
    if not floor or not 8 <= floor[0] <= 18 or floor[1] not in (17, 18) or not score or coins is None:
        return None
    return floor, score, coins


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


def _defeat_page(items):
    """只允许跨过已确认的战败提示或重试页，不能跨过放弃、进度或结算。"""
    text = normalize("".join(row["text"] for row in items))
    if any(key in text for key in ("是否放弃", "结算后将清空", "点击空白处关闭界面", "挑战结束", "当前挑战进度")):
        return False
    if "直接结算" in text or "重新挑战本层" in text:
        def button(title, low, high):
            return any(normalize(row["text"]) == title and low <= row["box"][0] <= high
                       and 600 <= row["box"][1] <= 700 for row in items)
        return (button("重新挑战本层", 700, 888) and button("直接结算", 990, 1230)
                and "挑战得分" in text)
    return ("装甲强化" in text and "英桀的刻印" in text and
            any(normalize(row["text"]) == "战斗失败" and 300 <= row["box"][0] <= 460
                and 150 <= row["box"][1] <= 245 for row in items))


def _retry_stop(saved):
    return (saved.get("result") == "需要处理" and saved.get("phase") == "本层战斗失败"
            and saved.get("floor_defeats") == 3 and 8 <= saved["floor"] <= 17
            and saved.get("reason", "").startswith("同层连续战败 3 次"))


def _interrupted(saved, last):
    if "last_frame" not in saved and "settlement_requested" not in saved:
        return saved["result"] == "已停止"  # 兼容旧版主动停止记录。
    if saved.get("settlement_requested") is not False or saved.get("last_frame") != last.name:
        return False
    if saved["result"] in ("已停止", "异常停止"):
        return True
    if _retry_stop(saved):
        return _defeat_page(json.loads(last.read_text("utf-8")))
    return (saved["result"] == "运行中" and _process_exited(saved.get("pid"))
            and _recent_frame(saved, last))


def _recent_frame(saved, last):
    # 进程可能只写出了状态，拒绝用很早以前留存的画面补最后一帧。
    at = datetime.fromtimestamp(int(last.name.split("-")[0]) / 1e9)
    return -1 <= (datetime.fromisoformat(saved["updated_at"]) - at).total_seconds() <= 30


def _recheck_timeout(saved, last, identity, recheck_hud):
    """仅对等待超时停机的原始末帧补识别楼层。原图上的得分和银币须已读出并相符。"""
    if (not recheck_hud or not 8 <= saved["floor"] <= 16
            or saved["result"] != "需要处理" or saved.get("phase") != "等待画面"
            or saved.get("reason") != "当前画面连续 35 秒未能识别，已停止并保存截图"
            or saved.get("last_frame") != last.name or saved.get("settlement_requested") is not False
            or not _process_exited(saved.get("pid")) or not _recent_frame(saved, last)):
        return False
    items = json.loads(last.read_text("utf-8"))
    image = last.with_suffix(".png")
    if (_terminal(items) or shop_page(items) or read_floor(items) is not None
            or (read_score(items), _hud_coins(items)) != identity[1:]
            or not image.is_file() or not image.stat().st_size):
        return False
    try:
        return hud_identity(recheck_hud(image, items)) == identity
    except RuntimeError:
        return False


def _boundary(frames, *, end=False, retry=False):
    """读取任务交界的第一张完整 HUD 和遮挡它的菜单。不可跨过未知画面。"""
    panel = balance = None
    # 实测同一商店连续留图 80 张；接管时只需退出菜单，不允许先购物再补对余额。
    for frame in (reversed(frames[-128:]) if end else frames[:8]):
        items = json.loads(frame.read_text("utf-8"))
        if retry and _defeat_page(items):
            continue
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


def resume_origin(output, state, identity, required, *, shop_visits=None, recheck_hud=None):
    """回溯相邻中断的初始战前难度及减负来源，仅在整条证据链成立时合并已完成商店。"""
    if not (identity and output and state.role_verified and state.build_verified) or state.trial:
        return None
    if identity[0] != (state.floor, state.total):
        return None
    owned = {signet_key(title) for title in state.acquired}
    completed = set()
    before = None
    try:
        current = sorted(output.glob("*-floor*.json"))
        panel = None
        retry_entry = bool(current and _defeat_page(json.loads(current[0].read_text("utf-8"))))
        if current:
            opening, panel = _boundary(current, retry=retry_entry)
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
            if not frames:
                return None
            retry_stop = _retry_stop(saved)
            if retry_entry and not retry_stop:
                return None
            if _interrupted(saved, frames[-1]):
                boundary = _boundary(frames, end=True, retry=retry_stop)
                if boundary != (identity, panel) and not (
                        boundary == (None, None) and panel is None and _interrupted_animation(frames, saved, identity)):
                    return None
            elif panel is not None or not _recheck_timeout(saved, frames[-1], identity, recheck_hud):
                return None
            if state.floor == 17 and identity[0][0] == 17 and before is None:
                # 在首领战结束后、进英桀门前停止。只能沿同一局回溯真实的战前得分。
                for sample in reversed(frames[-80:]):
                    items = json.loads(sample.read_text("utf-8"))
                    if _terminal(items):
                        break
                    floor = read_floor(items)
                    if not floor:
                        continue
                    if floor != identity[0]:
                        break
                    score = read_score(items)
                    if score is not None and 0 < score < identity[1]:
                        before = score
                        break
            # 只有 leave_shop 记录的楼层表示已完成。旧版本中间一段可能没有继承前一段的记录。
            visits = saved.get("shop_visits")
            if isinstance(visits, list):
                completed.update(f for f in visits if type(f) is int and 1 <= f <= min(saved_floor[0], state.floor))
            first = json.loads(frames[0].read_text("utf-8"))
            retry_entry = _defeat_page(first)
            opening, panel = _boundary(frames, retry=retry_entry)
            reduced = any(i["box"][0] < 310 and i["box"][1] < 75 and
                          re.fullmatch(r"抵[达達][层層][数數][-－—–:：]?[减減][负負][层層]", i["text"].strip())
                          for i in first)
            # 连续在额外房间中断可逐段回溯。真正从 17 跨到 18 的那段仍须验证进门。
            if extra and (reduced or opening != identity) and not _extra_gate_verified(frames, identity[1]):
                return None
            # 战前实际核对的难度只写在初始启动记录。不能从较晚接管时的 GUI 配置推断。
            difficulty = saved.get("start_difficulty", "")
            if not isinstance(difficulty, str) or (difficulty and difficulty not in DIFFICULTIES):
                return None
            if reduced or difficulty:
                if _terminal(first) or retry_entry or (reduced and read_floor(first)):
                    return None
                if shop_visits is not None:
                    shop_visits[:] = sorted(completed.union(shop_visits))
                return previous.name, reduced, difficulty, before
            identity = opening
            if not identity:
                return None
            start = datetime.strptime(previous.name, "%Y%m%d-%H%M%S")
    except (OSError, OverflowError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        # 缺帧、残缺日志或旧格式一概不沿用减负标记。
        return None
    return None


def reduced_origin(output, state, identity, required, *, shop_visits=None):
    """兼容仅关心减负标记的调用方。"""
    completed = [] if shop_visits is None else list(shop_visits)
    origin = resume_origin(output, state, identity, required, shop_visits=completed)
    if origin and origin[1]:
        if shop_visits is not None:
            shop_visits[:] = completed
        return origin[0]
    return None
