"""国服桌面端特别演出大作战。仅在对应界面操作，局内金币与账号货币隔离。"""

import ctypes
import json
import re
import sys
import time
import traceback
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from maa.custom_action import CustomAction

from ..utils import DesktopInput
from ..utils.ShowBoard import (
    SHOP_X,
    bench_slots,
    board_slots,
    card_costs,
    court_branch,
    enabled_slots,
    shop_cards,
    shop_roles,
)
from ..utils.ShowBuild import Build
from ..utils.ShowMenu import current_score, decide_menu, event_hub
from ..utils.ShowRound import (
    Screen,
    free_refresh,
    item_slots,
    open_positions,
    place,
    target,
    value,
)

_GAME_TITLES = ("崩坏3", "崩坏3 Steam版", "Honkai Impact 3", "崩壊3rd")


def _game_window(user):
    """只在能唯一确定游戏窗口时使用桌面鼠标。"""
    find = user.FindWindowW
    find.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
    find.restype = ctypes.c_void_p
    matches = [hwnd for title in _GAME_TITLES if (hwnd := find("UnityWndClass", title))]
    return matches[0] if len(matches) == 1 else None


class StopShow(Exception):
    pass


class SpecialShowDaily(CustomAction):
    def run(self, context, argv):
        runner = None
        try:
            params = argv.custom_action_param or {}
            if isinstance(params, str):
                params = json.loads(params)
            runner = ShowRunner(context, params)
            # Maa 的回调会把 None 当作成功，只有任务明确返回 True 才算完成。
            return runner.play() is True
        except StopShow as exc:
            error = str(exc)
        except Exception:
            error = traceback.format_exc()
        try:
            if runner is not None:
                runner.log(error)
            else:
                print("特别演出初始化失败", error, flush=True)
        except (OSError, ValueError):
            pass
        return False


class ShowRunner:
    LIMIT = 40 * 60
    MAX_STARTS = 2
    MIN_GAME_TIME = 16 * 60
    MAX_ROUND_FRAMES = 100
    MAX_PREP_FRAMES = 64
    # 预留最后 20 帧补位并处理未满编确认。
    PREP_FALLBACK = MAX_PREP_FRAMES - 20
    # 国服 9.2 活动页标明结束时间为 2027-01-28 03:59，按服务器时间判断。
    CLOSE = datetime(2027, 1, 28, 4, tzinfo=timezone(timedelta(hours=8)))

    def __init__(self, context, options):
        self.context = context
        self.ctrl = context.tasker.controller
        self.trace = options.get("trace") is True
        self.practice = options.get("rehearsal") is True
        self.assist = options.get("mode") == "assist"
        self.daily = not (self.assist or self.practice)
        self.needs_six = self.quota_full = self.mission_done = False
        self.root = Path("debug") / "special-show"
        self.start = time.monotonic()
        self.root.mkdir(parents=True, exist_ok=True)
        self.run_id = time.strftime("%Y%m%d-%H%M%S")
        self.logfile = self.root / (self.run_id + ".log")
        self.tab_tried = self.returning = self.fallback = False
        self.pending = self.outcome = ""
        self.lobby_button = None
        self.lobby_frame = 0
        self.lobby_score = None
        self.menu_misses = self.done_reads = 0
        self.in_game = self.round_end = False
        self.recheck = self.hub_missing = self.claiming = False
        self.reward_seen = False
        self.hub_tries = 0
        self.signin_closes = 0
        self.started = self.count = self.idle = 0
        self.previous = None
        self.game_reset()

    def game_reset(self):
        self.build = Build(daily=self.daily)
        self.assigned = Counter()
        self.score_reads = self.final_reads = 0
        self.post_full = 0
        self.menu_visits = Counter()
        self.resume_candidate = None
        self.resumed = False
        self.rounds = 0
        self.round_end = False
        self.rune_choice = None
        self.rune_refreshes = 0
        self.gold_shop = False
        self.reset_round()

    def reset_round(self):
        self.reset_formation_recovery()
        self.reset_choice_recovery()
        self.finish_preparation = False
        self.prep_frames = self.shop_entries = self.round_frames = 0
        self.last_preparation = None
        self.shop_done = False
        self.restock_cap = 0
        self.refreshed = 0
        self.bought = self.training = self.swaps = 0
        self.skip = set()
        self.order = None
        self.low_cost_bought = False
        self.retries = Counter()
        self.moves = Counter()
        self.item = ""
        self.item_pos = None
        self.item_count = 0
        self.item_target = None
        self.item_vitality = None
        self.examined = Counter()
        self.targets = []
        self.used = []
        self.layout = []
        self.blocked_team = None
        self.court_targets = set()
        self.target_attempts = 0
        self.short_team = 0
        self.short_prompt_seen = False
        self.sped = False
        self.gold = None

    def log(self, *data):
        line = f"{int(time.monotonic() - self.start):04d} " + " ".join(map(str, data))
        # 监控程序短暂占用日志时允许重试，不能让写日志的异常穿过自定义动作回调。
        for attempt in range(4):
            try:
                with self.logfile.open("a", encoding="utf-8") as out:
                    print(line, file=out)
                break
            except PermissionError:
                if attempt == 3:
                    break
                time.sleep(0.08)
            except OSError:
                break
        try:
            print("特别演出", line, flush=True)
        except (OSError, ValueError):
            pass

    def check(self):
        if self.context.tasker.stopping:
            raise StopShow("任务已停止")
        if time.monotonic() - self.start > self.LIMIT:
            raise StopShow("达到活动时间上限，保留对局")

    def wait(self, seconds):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            self.check()
            time.sleep(min(0.18, max(0, until - time.monotonic())))

    def click(self, pos, delay=0.52, *, drag=None, retry=False):
        self.check()
        x, y = map(int, pos[:2])
        if (retry or drag) and self.native_mouse((x, y), drag):
            self.wait(delay)
            return
        held = DesktopInput.hold(self.context)
        try:
            if not self.ctrl.post_touch_down(x, y).wait().succeeded:
                raise StopShow("点击失败")
            try:
                self.wait(0.18)
                if drag:
                    for i in range(1, 13):
                        self.check()
                        px = round(x + (drag[0] - x) * i / 12)
                        py = round(y + (drag[1] - y) * i / 12)
                        if not self.ctrl.post_touch_move(px, py).wait().succeeded:
                            raise StopShow("拖动失败")
                        self.wait(0.025)
                    self.wait(0.09)
            finally:
                if not self.ctrl.post_touch_up().wait().succeeded:
                    raise StopShow("松开失败")
        finally:
            DesktopInput.release(self.context, held)
        self.wait(delay)

    def native_mouse(self, point, drag):
        """部分 Wine 环境在还原光标时丢失鼠标移动。只对前台游戏客户区发送拖动和重试。"""
        if sys.platform != "win32" or not DesktopInput.available(self.context):
            return False
        from ctypes import wintypes

        user = ctypes.windll.user32
        hwnd = _game_window(user)
        user.GetForegroundWindow.restype = wintypes.HWND
        if not hwnd or user.GetForegroundWindow() != hwnd:
            return False
        rect = wintypes.RECT()
        if (
            not user.GetClientRect(wintypes.HWND(hwnd), ctypes.byref(rect))
            or rect.right < 640
            or rect.bottom < 360
        ):
            return False

        def move(x, y):
            self.check()
            # 小窗口下，最右和最下的像素取整后可能恰好落在客户区之外。
            pt = wintypes.POINT(
                min(round(x * rect.right / 1280), rect.right - 1),
                min(round(y * rect.bottom / 720), rect.bottom - 1),
            )
            if (
                user.GetForegroundWindow() != hwnd
                or not (0 <= x < 1280 and 0 <= y < 720)
                or not user.ClientToScreen(wintypes.HWND(hwnd), ctypes.byref(pt))
                or not user.SetCursorPos(pt.x, pt.y)
            ):
                raise StopShow("游戏窗口失去焦点，停止拖动")

        x, y = point
        move(x, y)
        self.wait(0.09)
        if user.GetForegroundWindow() != hwnd:
            raise StopShow("游戏不在前台")
        user.mouse_event(2, 0, 0, 0, 0)
        try:
            self.wait(0.16)
            if drag:
                for i in range(1, 17):
                    move(x + (drag[0] - x) * i / 16, y + (drag[1] - y) * i / 16)
                    self.wait(0.024)
                self.wait(0.1)
        finally:
            user.mouse_event(4, 0, 0, 0, 0)
        return True

    def observe(self):
        self.check()
        frame = self.ctrl.post_screencap().wait().get()
        for delay in (0.4, 0.9):
            if frame is not None:
                break
            self.log("截图为空，重新取帧")
            self.wait(delay)
            frame = self.ctrl.post_screencap().wait().get()
        if frame is None or frame.shape != (720, 1280, 3):
            raise StopShow("请使用 16:9 桌面控制器")
        ocr = self.context.run_recognition("特别演出-OCR", frame)
        rows = [{"text": r.text, "box": list(r.box)} for r in ocr.all_results] if ocr and ocr.hit else []
        self.frame, self.screen = frame, Screen(rows)
        self.count += 1
        if self.trace:
            from PIL import Image

            name = self.root / f"{self.run_id}-{self.count:04d}"
            try:
                name.with_suffix(".json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
                Image.fromarray(frame[:, :, ::-1]).save(name.with_suffix(".jpg"), quality=90)
            except OSError as exc:
                self.trace = False
                self.log("保存调试截图失败，本次停止保存并继续对局", exc)
        return self.screen

    def reset_formation_recovery(self):
        self.shop_opens = self.shop_closes = 0
        self.refresh_snapshot = None
        self.refresh_waited = False
        self.prompt_clicks = 0

    def shop(self):
        s, frame = self.screen, self.frame
        self.shop_opens = 0
        if self.shop_done or self.finish_preparation:
            self.shop_done = True
            if self.shop_closes >= 3:
                raise StopShow("角色名录连续收起失败，暂停操作")
            self.shop_closes += 1
            self.click((1152, 671), 0.88, retry=True)
            return
        self.build.update(s.traits)
        bench = bench_slots(frame)
        waiting = sum(t != "empty" for x, y, t in bench)
        n, cap = s.population or (0, 0)
        deficit = cap - n - waiting
        openings = open_positions(self.layout, bench, s.population)
        if openings:
            deficit, rows = openings
        if s.gold is not None:
            self.gold = s.gold
        # 单位数可能漏识。没有可靠读数时只尝试一费补位，不能用猜测的余额刷新或买经验。
        available = self.gold if self.gold is not None else max(0, deficit)
        budget = max(0, available)
        flags = [up for stocked, up in shop_cards(frame)]
        costs = card_costs(frame)
        names = s.roster
        shelf = tuple(zip(names, costs))
        if self.refresh_snapshot is not None:
            if shelf == self.refresh_snapshot:
                if not self.refresh_waited:
                    self.refresh_waited = True
                    self.wait(0.7)
                    return
                self.log("刷新后货架未变化，停止刷新并返回棋盘")
                self.shop_done = True
                self.shop_closes += 1
                self.click((1154, 672), 0.85, retry=True)
                return
            self.refresh_snapshot = None
            self.skip.clear()
        if self.order:
            i, name, before, paid, *recruit = self.order
            if not costs[i] or (before is not None and s.gold is not None and s.gold < before):
                self.log("购入已确认", name)
                self.build.purchased(paid, *recruit)
                self.low_cost_bought |= paid <= 2
                self.bought += 1
                self.skip.add(i)
            elif names[i] == name and self.retries[i] < 1:
                self.log("商品未变化，重试", name)
                self.retries[i] += 1
                self.click((SHOP_X[i], 381), 0.85, retry=True)
                return
            else:
                self.skip.add(i)
                self.log("未能确认购买，跳过", name)
            self.order = None
        # 两次购买后已有足够棋子时，只追升阶和明确缺少的分支。
        # 先过滤再评分，否则不符合条件的高分牌会遮住真正能买的牌。
        missing_core = self.daily and self.build.forming
        check_branches = missing_core and s.population is not None and bool(self.build.dorms)
        gaps = set()
        if check_branches:
            gaps = self.build.missing_branches(court_branch(frame, c) for c in bench if c[2] != "empty")
            if not gaps and deficit <= 0:
                missing_core = False  # 候补已补齐缺口，不为等待读盘而花金币刷新。
        recruits = [None] * 5
        for i in range(5):
            if i in self.skip or (waiting >= 5 and not flags[i] and deficit <= 0):
                costs[i] = 0
            elif costs[i] and not flags[i]:
                branch = self.build.card_branch(names[i], costs[i]) if check_branches else None
                if branch in gaps:
                    recruits[i] = branch
                elif deficit <= 0 and (self.bought >= 2 or branch):
                    # 即使还没买满两张，也别重复买已够数的同分支非升阶棋子。
                    costs[i] = 0
        # 缺多名首发时，每个空位至少留一枚金币。左上角余次和刷新价格分开显示。
        free = bool(s.hit(r"^刷新:?[1-9]\d?$", 1015, 400, 1192, 440)) or free_refresh(frame)
        seek_core = missing_core and free and self.refreshed < 4 and waiting < 4
        audition = self.gold_shop and budget >= 7 and deficit <= 0 and waiting < 5
        reserve = 7 if audition else max(0, deficit - 1)
        if openings and deficit > 0:
            # 候补前排挤满时只买能实际填空位的棋子，升阶不会增加出战人数。
            roles = shop_roles(frame)
            for i, role in enumerate(roles):
                if flags[i] or (role != "both" and role not in rows):
                    costs[i] = 0
            seek_core = False
        choice = self.build.choose_card(
            names,
            costs,
            flags,
            max(0, budget - reserve),
            s.level,
            fill=deficit > 0 and not seek_core,
            low_cost_bought=self.low_cost_bought,
        )
        limit = 5 + min(3, self.short_team * 2)
        if choice is not None and self.bought < limit and waiting < 6:
            self.log(
                "买棋",
                self.build.style,
                names[choice],
                costs[choice],
                "升阶" if flags[choice] else "",
                "余额",
                self.gold if self.gold is not None else "未读出",
            )
            self.order = choice, names[choice], self.gold, costs[choice], recruits[choice]
            if self.gold is not None:
                self.gold -= costs[choice]
            self.click((SHOP_X[choice], 384), 0.78, retry=True)
            return
        need_court = missing_core and 1 <= s.level <= 4
        if (
            (free or self.gold is not None)
            and self.refreshed < (6 if free else 3 if need_court else 2)
            and waiting < 6
            and self.bought < limit
            and (
                (need_court and budget >= (5 if s.level == 1 else 7) and waiting < 4)
                or audition
                or (free and budget > 0)
                or (budget >= max(3, 2 + deficit) and deficit > 0)
                or (s.level >= 6 and budget >= 10 and self.bought < 2)
            )
        ):
            self.log("刷新棋子", self.refreshed, "可用", budget)
            self.gold_shop = False
            if self.gold is not None and not free:
                self.gold = max(0, budget - 2)
            self.refreshed += 1
            self.refresh_snapshot = shelf
            self.refresh_waited = False
            self.click((1100, 477), 0.62, retry=True)
            return
        self.shop_done = True
        self.shop_closes += 1
        self.log("收起商店", self.build.style, "备选", waiting, "人口", s.population)
        self.click((1154, 672), 0.55, retry=True)

    def reset_choice_recovery(self):
        self.item_attempts = set()
        self.item_closing = False
        self.item_waited = False
        self.rune_label = ""
        self.rune_picks = self.rune_confirms = self.result_retries = 0

    def use_item(self):
        s = self.screen
        if not self.item_pos or not self.in_game:
            raise StopShow("未由本局道具栏打开，停止使用")
        if s.stage != "item" or s.hit("是否|水晶|^确认$"):
            self.wait(0.55)
            return
        # 物品消耗后同一格会自动补位。未经棋盘复核数量变化，不再点第二次使用。
        key = self.item_pos, self.item_count
        use = s.hit("^使用$|^装配$", 418, 542, 861, 668)
        close = s.hit("空白.*关闭", 475, 650, 805, 711)
        if key in self.item_attempts or self.finish_preparation:
            if not self.item_waited and not self.item_closing and not self.finish_preparation:
                self.item_waited = True
                self.wait(0.75)
                return
            self.item_closing = True
            self.examined[self.item_pos] = 3
            if close or use:
                self.log("退出重复道具详情", self.item_pos)
                self.click(close or (638, 679), 0.72, retry=self.idle % 2 == 0)
            else:
                self.wait(0.55)
            return
        self.item_waited = self.item_closing = False
        self.item = s.read(560, 207, 982, 526)
        # 试镜替换的是下次刷新的商店商品，不会动棋盘或候补。
        audition = (
            self.item.startswith("明星试镜下次手动刷新角色名录")
            and "替换成金色稀有度棋子" in self.item
            and (self.gold or 0) >= 7
        )
        costly = "拼命竞演" in self.item or ("消耗" in self.item and "活力" in self.item)
        trade = re.search(r"消耗([1-9][0-9]?)活力值,?获得([1-9][0-9]?)金币", self.item)
        # 活力来自打开道具前的棋盘。只接受已识别的局内换金，至少保留一半活力。
        allow_trade = (
            self.item.startswith("拼命竞演")
            and trade is not None
            and self.item_vitality is not None
            and self.item_vitality - int(trade[1]) >= 50
        )
        # 道具仅来自本局右侧道具栏。转换、移除等不可逆效果不盲目使用。
        if (
            not use
            or not self.item
            or re.search("移除|出售|销毁|重铸|分解|清空|随机变|消失|洗牌|打乱", self.item)
            or (costly and not allow_trade)
            or ("替换" in self.item and not audition)
            or ("随机" in self.item and "棋子" in self.item and len(self.used) >= 5)
        ):
            self.log("保留道具", self.item)
            self.examined[self.item_pos] = 3
            self.item_attempts.add(key)
            self.item_closing = True
            self.item = ""
            if close or use:
                self.click(close or (638, 679))
            else:
                self.wait(0.55)
            return
        self.log("使用道具", self.item)
        self.item_attempts.add(key)
        if audition:
            self.gold_shop = True
        self.target_attempts = 0
        self.click(use, 0.68, retry=True)

    def equip(self):
        s = self.screen
        if not self.item_pos or not self.in_game:
            raise StopShow("未确认棋盘道具来源")
        if s.stage != "target" or s.hit("是否|水晶|^确认$"):
            self.wait(0.55)
            return
        role = self.build.target_order(self.item)
        active = enabled_slots(self.frame, self.targets)
        reserves = enabled_slots(self.frame, self.used)

        def priority(c):
            # 定向技能优先给留场的庭院棋子，仍受可选目标、排位和已装配数量限制。
            bonus = 2 if self.daily and c in self.court_targets else 0
            return value(self.frame, c) + bonus

        slot = target(role if active else "bench", active, reserves, priority, self.assigned)
        if (
            not slot
            or not self.item
            or self.target_attempts >= 2
            or self.item_closing
            or self.finish_preparation
            or (self.item_target and slot[:2] != self.item_target)
        ):
            self.item_attempts.add((self.item_pos, self.item_count))
            self.examined[self.item_pos] = 3
            self.item_closing = True
            button = s.hit("^取消选择$", 1050, 94, 1270, 162)
            if button:
                self.log("取消道具选人", self.item_pos)
                self.click(button, 0.72, retry=self.idle % 2 == 1)
            else:
                self.wait(0.6)
            return
        # 尚停留在选择页面时，重复点击不应改变棋子的装备权重。
        self.item_target = slot[:2]
        self.target_attempts += 1
        self.log("装配", self.item[:14], role, slot)
        self.click(slot, 0.74, retry=True)

    def board(self):
        s, frame = self.screen, self.frame
        self.shop_closes = 0
        self.blocked_team = None
        slots, bench = board_slots(frame), bench_slots(frame)
        self.used = [c for c in bench if c[2] != "empty"]
        self.targets = [c for c in slots if c[2] != "empty"]
        self.build.update(s.traits)
        wins = re.fullmatch(r"([0-8])/8", s.read(807, 10, 913, 59))
        current = s.read(611, 32, 672, 78)
        if wins and current.isdecimal():
            self.build.progress(int(wins[1]), int(current))
        if s.gold is not None:
            self.gold = s.gold
        if not slots or (s.population and s.population[0] != len(self.targets)):
            self.log("复核站位", s.population, slots)
            self.wait(0.8)
            return
        self.layout = slots
        inventory = item_slots(frame)
        if self.item_pos and self.item and len(inventory) < self.item_count:
            if self.item_target:
                self.assigned[self.item_target] += 1
            self.log(
                "道具消耗已确认",
                self.item[:16],
                self.item_target or "直接使用",
                self.item_count,
                "->",
                len(inventory),
            )
        self.item_pos = self.item_target = None
        self.item = ""
        branches = {c: court_branch(frame, c) for c in self.targets + self.used}
        self.court_targets = {c for c in self.targets if branches[c]}
        self.build.set_court(branches[c] for c in self.targets)

        def priority(c):
            # 场上和候补同时评估，避免买到了庭院棋子却留在候补区。
            return value(frame, c) + self.build.court_bonus(branches.get(c), c in self.targets)

        # 同一路线连续两次仍需要拖动时换落点。场内换位不走反向路线，
        # 防止两枚通用棋子在两排之间反复互换。欠员返回时保留本回合记录。
        blocked = set()
        for (src, dst), attempts in self.moves.items():
            if attempts >= 2:
                blocked.add((src[:2], dst[:2]))
            if src[1] < 550:
                blocked.add((dst[:2], src[:2]))
        replace = not self.finish_preparation and self.swaps < (4 if self.daily else 1)
        move = place(slots, bench, s.population, priority, replace=replace, blocked=blocked)
        if move and sum(self.moves.values()) < 14:
            src, dst = move
            if src[1] > 550 and dst[2] != "empty":
                self.swaps += 1
            self.moves[move] += 1
            self.log("布阵", self.build.style, s.population, src, dst)
            self.click(src, 0.77, drag=dst)
            return
        if any(c[2] not in ("both", "front" if c[1] < 345 else "back") for c in self.targets):
            raise StopShow("存在未解决的前后排冲突")
        for pos in () if self.finish_preparation else inventory:
            if self.examined[pos] >= 3 or not self.targets or sum(self.examined.values()) >= 12:
                continue
            self.item_pos = pos
            self.item_count = len(inventory)
            hp = s.read(545, 12, 599, 47)
            self.item_vitality = int(hp) if re.fullmatch(r"[1-9][0-9]?|100", hp) else None
            self.examined[pos] += 1
            self.click(pos, retry=True)
            return
        gold = self.gold or 0
        # 攒有大量金币时先升本，尤其是获得经济类戏注之后。每组购买都在
        # 可负担且不跨级的范围内，下组开始前必须重读经验、金币与人口。
        experience = re.fullmatch(r"(\d{1,3})/(\d{1,3})", s.read(148, 557, 239, 602))
        filled = s.population and s.population[0] >= s.population[1]
        if (
            not self.finish_preparation
            and filled
            and experience
            and 1 < s.level < 8
            and gold >= 12
            and self.training < 10
            and s.hit("购买经验", 88, 630, 237, 703)
        ):
            remaining = int(experience[2]) - int(experience[1])
            count = min(4, 10 - self.training, (gold - 5) // 4, (remaining + 3) // 4)
            if count > 0 and (self.shop_done or gold >= 23):
                self.training += count
                self.gold -= 4 * count
                self.log("补充经验", s.level, experience[0], gold, "次数", count)
                for _ in range(count):
                    self.click((150, 664), 0.36, retry=True)
                self.wait(0.45)
                return
        # 本轮升本后可能增加人口，先尝试补位，避免用出战确认弹窗探测。
        openings = open_positions(slots, bench, s.population)
        if (
            not self.finish_preparation
            and self.shop_done
            and self.training
            and s.population
            and not filled
            and (not self.used or (openings and openings[0]))
            and gold > 0
            and s.population[1] > self.restock_cap
        ):
            self.restock_cap = s.population[1]
            self.shop_done = False
            self.log("升级后补齐空位", s.population)
        if not self.shop_done and self.shop_opens >= 2:
            self.log("角色名录未能打开，跳过本轮购买")
            self.shop_done = True
        if not self.shop_done and not self.finish_preparation:
            self.shop_opens += 1
            self.log(
                "打开商店", self.build.style, "庭院人数", self.build.court_count, self.build.dorms, s.traits
            )
            self.click((1144, 670), 0.58, retry=True)
            return
        if (
            not self.finish_preparation
            and filled
            and 1 < s.level < 8
            and gold >= 4
            and self.training < 4
            and (gold >= 7 or self.used or "成长基金" in "".join(self.build.runes))
        ):
            self.log("购买局内经验", s.level, gold)
            self.gold -= 4
            self.training += 1
            self.click((150, 664), 0.55, retry=True)
            return
        if not self.targets:
            raise StopShow("场上无可用棋子，暂停对局")
        if openings and (
            openings[0] == s.population[1] - s.population[0]
            or (self.moves and (not move or sum(self.moves.values()) >= 14))
        ):
            self.blocked_team = s.population
        self.log(
            "出战阵容",
            self.build.dorms,
            s.traits,
            "戏注",
            [r[:12] for r in self.build.runes],
            "剩余道具",
            len(inventory),
        )
        self.log(
            "开始战斗", self.rounds + 1, s.population, self.build.style, "胜场", s.read(807, 10, 913, 59)
        )
        self.short_prompt_seen = False
        self.prompt_clicks = 0
        self.click((1166, 486), 3.8, retry=True)

    def round_step(self, stage):
        s = self.screen
        if stage in ("board", "shop", "weather", "fight", "runes"):
            self.round_end = False
        if stage in ("weather", "loot"):
            close = s.hit("空白.*关闭", 460, 625, 850, 712)
            if close and s.stage == stage and not s.hit("是否|水晶|^确认$"):
                if stage == "weather":
                    self.build.update([], s.read(274, 211, 1015, 574))
                    self.log("天气", self.build.weather)
                self.click(close, 1, retry=self.idle % 2 == 1)
            else:
                self.wait(0.85)
        elif stage == "runes":

            def confirm(page):
                button = page.hit("^确[认定]选择$", 475, 616, 805, 688)
                if not button:
                    return False
                # 看到确认键后不再点卡片，避免取消已选项。手动接管的未知选项不代为确认。
                if (
                    self.rune_choice is None
                    or self.rune_confirms >= 3
                    or page.hit("水晶|是否|取消选择|^点击选择$")
                    or (self.rune_label and not page.runes[self.rune_choice].startswith(self.rune_label))
                ):
                    self.wait(0.65)
                    return True
                self.rune_confirms += 1
                self.click(button, 1.25, retry=self.rune_confirms != 2)
                return True

            if s.stage != "runes" or s.hit("水晶|是否|取消选择"):
                self.wait(0.65)
                return
            if confirm(s):
                return
            if not all(s.runes) or not s.hit("^点击选择$", 475, 616, 805, 688):
                self.wait(0.65)
                return
            if self.rune_choice is None:
                reroll = self.build.refresh_rune(s.runes)
                if (
                    reroll is not None
                    and self.rune_refreshes < 3
                    and s.hit("剩余刷新次数")
                    and s.hit("^[1-3]$", 550, 114, 735, 164)
                ):
                    x = 325 + 315 * reroll
                    refresh = s.hit("^刷新$", x - 110, 541, x + 110, 602)
                    if refresh:
                        self.rune_refreshes += 1
                        self.log("刷新专属戏注", s.runes[reroll][:16])
                        self.click(refresh, 1.2, retry=True)
                        return
                self.rune_choice = self.build.choose_rune(s.runes)
                if self.rune_choice is None:
                    raise StopShow("无法确认有保留当前阵容的戏注，停止选择")
                x = 325 + 315 * self.rune_choice
                self.rune_label = s.read(x - 147, 323, x + 147, 369) or s.runes[self.rune_choice][:4]
                if "大洗牌" in s.runes[self.rune_choice]:
                    self.assigned.clear()
                self.log("选择专属戏注", self.build.style, s.runes[self.rune_choice], "备选", s.runes)
            index = self.rune_choice
            if self.rune_picks >= 3 or not self.rune_label or not s.runes[index].startswith(self.rune_label):
                self.wait(0.65)
                return
            # 同一张牌选不中时，切换输入方式，最后再试说明区域，避开下方刷新键。
            self.rune_picks += 1
            self.click(
                (325 + 315 * index, 405 if self.rune_picks == 3 else 347), 0.58, retry=self.rune_picks != 2
            )
            after = self.observe()
            if after.stage == "runes":
                confirm(after)
        elif stage == "board":
            self.rune_choice = None
            self.rune_refreshes = 0
            self.rune_label = ""
            self.rune_picks = self.rune_confirms = 0
            self.board()
        elif stage == "shop":
            self.shop()
        elif stage == "item":
            self.use_item()
        elif stage == "target":
            self.equip()
        elif stage == "details":
            close = s.hit("空白.*关闭", 460, 625, 850, 712)
            piece = s.hit("当前阶段|相关羁绊", 20, 42, 805, 205) and s.hit(
                "定位|上一阶|下一阶", 20, 80, 975, 480
            )
            if s.stage == "details" and (close or piece) and not s.hit("是否|水晶|^确认$"):
                self.click(close or (638, 675), 0.65, retry=self.idle % 2 == 1)
            else:
                self.wait(0.6)
        elif stage == "fight":
            if not self.sped and s.hit(r"(?i)^[x×]1$", 1195, 53, 1255, 102):
                self.sped = True
                self.click((1224, 45))
            self.wait(3.0)
        elif stage == "result":
            btn = s.hit("^继续对[局决战]$", 610, 552, 1000, 653)
            if s.stage != "result" or s.hit("对局结束|积分变化|^退出$|^返回$|是否|水晶"):
                self.wait(0.68)
                return
            if btn and not self.round_end:
                self.round_end = True
                self.rounds += 1
                self.log("回合结算", self.rounds, s.read(455, 85, 845, 310))
                self.reset_round()
                self.click(btn, 1.85, retry=True)
            elif btn and self.result_retries < 2 and self.idle >= (4, 9)[self.result_retries]:
                self.result_retries += 1
                self.click(btn, 1.65, retry=self.result_retries == 2)
            else:
                self.wait(0.68)

    def check_preparation(self, stage):
        if self.pending and stage is None and self.count - self.lobby_frame > 20:
            raise StopShow("未确认开局或继续结果，不再尝试进入对局")
        if self.in_game:
            self.round_frames += 1
            if self.round_frames > self.MAX_ROUND_FRAMES:
                raise StopShow("回合内反复切页未能结算，保留对局")
        # 单页超时看不到棋盘、商店和装备页之间的往返。按回合计数，不跨回合累计。
        if stage not in ("board", "shop", "item", "target", "details"):
            return
        self.prep_frames += 1
        if stage == "shop" and self.last_preparation != stage:
            self.shop_entries += 1
        self.last_preparation = stage
        if self.prep_frames > self.MAX_PREP_FRAMES:
            raise StopShow("精简备战后仍无法出战，保留当前局")
        if not self.finish_preparation and (
            self.prep_frames >= self.PREP_FALLBACK
            or self.shop_entries >= 5
            or (stage == "board" and self.idle >= 22)
            or (stage == "shop" and self.idle >= 13)
        ):
            self.finish_preparation = True
            self.log("备战多次未结束，停止选购和换装，优先补位出战", self.prep_frames, self.shop_entries)

    def resume_lobby(self, s):
        # 对战尚未结算时回到大厅，只允许在相邻两帧确认同一积分、同一继续按钮后恢复一次。
        action, pos = decide_menu(s.rows, require_wins=True) or ("", None)
        if action != "continue" or self.lobby_score is None or current_score(s.rows) != self.lobby_score:
            self.resume_candidate = None
            self.wait(0.8)
            return
        previous = self.resume_candidate
        self.resume_candidate = self.count, pos
        if (
            self.resumed
            or self.pending
            or not previous
            or previous[0] != self.count - 1
            or any(abs(a - b) >= 12 for a, b in zip(previous[1], pos))
        ):
            self.wait(0.8)
            return
        self.log("对局中返回大厅，核实积分后继续原局", self.lobby_score)
        self.resumed = True
        self.pending = "continue"
        self.lobby_frame = self.count
        self.lobby_button = None
        self.click(pos, 2.7, retry=True)

    def check_navigation(self, signature):
        # 活动列表和主页交替出现时，单页 idle 会被重置。只在已识别的菜单上执行退回。
        if self.recheck and signature not in ("menu-done", "menu-quota"):
            self.post_full = 0
        if not self.daily or self.in_game or self.pending or signature == "menu-other":
            return
        key = self.returning, signature
        self.menu_visits[key] += 1
        if self.menu_visits[key] < 8:
            return
        if self.returning:
            raise StopShow("返回途中重复进入同一菜单，未确认舰桥")
        self.returning = True
        self.outcome = "重复进入活动菜单，未确认每日进度，返回舰桥"
        self.log(self.outcome, signature)

    def confirm_formation(self, s):
        """先回棋盘补位，复核过站位后才允许少人出战。"""
        # 一个弹窗可能连续出现数帧。只有真正回到棋盘并再次出战，才计作另一次尝试。
        if not self.short_prompt_seen:
            self.short_team += 1
            self.short_prompt_seen = True
            self.prompt_clicks = 0
        cancel = s.hit("^取消$", 325, 491, 624, 598)
        confirm = s.hit("^确认$", 653, 491, 937, 598)
        can_fight = (
            self.blocked_team == s.population
            and 0 < s.population[0] < s.population[1]
            and (self.short_team > 2 or self.finish_preparation)
        )
        # 一个确认弹窗只发一次确认。等动画结束，不把下一次点击落在新页面。
        if self.prompt_clicks >= (1 if can_fight else 2):
            self.wait(0.8)
            return
        if not can_fight and self.short_team <= 2 and cancel:
            self.log("未满编，返回棋盘重新检查")
            self.in_game = True
            self.shop_done = self.finish_preparation
            self.prompt_clicks += 1
            self.click(cancel, 0.91, retry=True)
            return
        if can_fight and confirm and cancel:
            self.log("已复核合法站位且无法继续补位，以当前阵容出战", s.population)
            self.prompt_clicks += 1
            self.click(confirm, 3.8, retry=True)
            return
        raise StopShow("无法补齐出战人数")

    def handle_hub(self, s, hub):
        """根据活动列表的每日任务状态领奖或核对对战上限。"""
        action, pos = hub
        if action in ("inspect", "quota") and self.reward_seen and not s.hit("^每日胜场$"):
            action = "claimed"
        self.log("活动任务", action, s.read(295, 350, 975, 460)[:95])
        if self.returning:
            self.click((242, 35), 1.55, retry=self.idle >= 2)
        elif action == "select":
            self.click(pos, 1.15, retry=self.idle >= 3)
        elif action == "quota":
            if self.recheck and self.post_full >= 2:
                self.log("结算后连续确认满额，活动列表无待领取每日胜场，直接回舰桥")
                self.returning, self.outcome = True, "满额"
                self.click((242, 35), 1.55)
                return
            self.needs_six = self.recheck = False
            self.click(pos, 2.7, retry=True)
        elif action == "reward":
            self.claiming = True
            self.click(pos, 1.21)
        elif action == "claimed":
            self.mission_done = True
            self.needs_six = self.recheck = False
            entry = s.hit("^前往活动$", 1022, 135, 1254, 575)
            if self.quota_full:
                self.returning = True
                self.outcome = "每日奖励已领取"
                self.click((242, 35), 1.55)
            elif entry:
                self.click(entry, 2.6, retry=True)
            else:
                self.wait(0.9)
        elif action == "go" and not self.claiming:
            self.needs_six = True
            self.recheck = False
            self.click(pos, 2.7)
        else:
            self.wait(0.9)
        return

    def handle_bridge(self):
        """确认返回舰桥，或从舰桥选择活动入口。"""
        if self.returning:
            return self.outcome in ("满额", "无活动", "每日奖励已领取")
        if self.pending:
            raise StopShow("开局后意外返回舰桥，保留当前对局")
        self.menu_visits["bridge"] += 1
        if self.menu_visits["bridge"] > 5:
            raise StopShow("多次回到舰桥，未确认当前活动进度")
        if self.recheck:
            self.hub_missing = False
        self.log("从舰桥进入", "出击" if self.hub_missing else "活动")
        self.click((1160, 353) if self.hub_missing else (96, 189), 1.45)
        return

    def enter_duel(self, s, action, pos):
        """按本次大厅的积分与按钮位置核实重试，避免重复开局。"""
        score = current_score(s.rows)
        if self.pending:
            # 只在同一大厅补点。分数缺失、变化或离开过大厅都不再补点。
            if (
                action != self.pending
                or self.in_game
                or self.recheck
                or score is None
                or score != self.lobby_score
                or not self.lobby_button
                or any(abs(a - b) >= 12 for a, b in zip(pos, self.lobby_button))
            ):
                self.lobby_button = None
            if self.lobby_button and self.count - self.lobby_frame in (3, 7):
                self.log("仍在夺幕同台大厅，重试按钮", action)
                self.click(pos, 2.7, retry=True)
                return
            self.wait(1)
            return
        elapsed = time.monotonic() - self.start
        if action == "start" and (
            self.started >= self.MAX_STARTS or self.LIMIT - elapsed < max(self.MIN_GAME_TIME, elapsed + 80)
        ):
            self.returning = True
            self.outcome = "开局次数或剩余时间不足，未确认满额"
            self.log(self.outcome)
            return
        self.pending = action
        self.lobby_score = score
        self.log("夺幕同台当前积分", score if score is not None else "未识别，禁用补点")
        self.lobby_button = pos
        self.lobby_frame = self.count
        self.done_reads = 0
        self.click(pos, 2.7, retry=True)

    def menu(self):
        s = self.screen
        if (
            s.hit("可出战棋子数未达到上限", 377, 210, 914, 414)
            and s.hit("是否确认出战", 377, 210, 914, 414)
            and s.population
        ):
            return self.confirm_formation(s)
        if self.practice or self.assist:
            if self.recheck and (s.hit("^常规彩排$|^高难竞演$") or decide_menu(s.rows)):
                self.outcome = "当前对局已结束"
                return True
            self.wait(1)
            return
        if self.in_game:
            return self.resume_lobby(s)
        if (
            s.hit("签到奖励", 432, 8, 866, 61)
            and s.hit("^每日签到$", 20, 77, 218, 164)
            and s.hit("^领取$", 575, 632, 901, 710)
        ):
            # 跨刷新时，回舰桥可能自动弹出签到页。单项运行只收起它，保留签到给日常。
            if self.signin_closes >= 3:
                raise StopShow("签到页未能关闭")
            self.signin_closes += 1
            self.log("收起每日签到页")
            if not self.ctrl.post_key_down(27).wait().succeeded:
                raise StopShow("无法发送返回键")
            try:
                self.wait(0.16)
            finally:
                released = self.ctrl.post_key_up(27).wait().succeeded
            if not released:
                raise StopShow("无法松开返回键")
            self.wait(1.5)
            return
        if self.claiming and s.hit("获得奖励|获得物品", 380, 82, 905, 246):
            btn = s.hit("^确定$", 372, 416, 961, 666)
            if btn:
                self.log("已确认奖励弹窗")
                self.reward_seen = True
                self.click(btn, 1.1)
                return
        hub = event_hub(s, self.frame)
        if hub:
            return self.handle_hub(s, hub)
        home = self.context.run_recognition("特别演出-舰桥", self.frame)
        if home and home.hit:
            return self.handle_bridge()
        if s.hit("主菜单", 150, 8, 320, 64) and s.hit("前往活动|前情提要"):
            self.hub_tries += 1
            if self.hub_tries >= 3:
                if self.recheck:
                    self.returning = True
                    self.outcome = "结算后无法复核每日胜场，暂停开局"
                else:
                    self.hub_missing = True
                self.click((241, 34), 1.4)
            else:
                self.wait(0.75)
            return
        action, pos = decide_menu(s.rows, tab_tried=self.tab_tried) or ("", None)
        if action == "done":
            self.quota_full = True
            if self.needs_six and not self.recheck and not self.returning:
                action, pos = decide_menu(s.rows, tab_tried=self.tab_tried, require_wins=True) or ("", None)
        # 满额时外层界面标记仍是 done。以复核后的实际按钮判断是否始终处于同一大厅。
        if self.pending and action != self.pending:
            self.lobby_button = None
        if self.recheck and not self.returning and action:
            self.post_full = self.post_full + 1 if action == "done" else 0
            score = current_score(s.rows)
            if score is not None:
                self.log("结算后大厅积分", score)
            self.log("回活动列表核对每日进度")
            if action in ("event", "tab"):
                self.hub_missing = False
                self.hub_tries = 0
                self.click((117, 39), 1.8)
            else:
                self.click((57, 34), 1.8, retry=True)
            return
        if self.returning:
            if action or s.hit("^挑战$", 620, 75, 825, 130) or s.hit("^对战记录$", 736, 627, 986, 714):
                self.click((57, 34), 1.55, retry=True)
                return
        elif action:
            self.log("菜单", action, pos)
            if action == "tab":
                self.tab_tried = True
            if action == "done":
                self.done_reads += 1
                if self.done_reads >= 2:
                    self.outcome = "满额"
                    self.returning = True
                self.wait(0.5)
                return
            if action in ("start", "continue"):
                return self.enter_duel(s, action, pos)
            self.click(pos, 2.7 if action != "tab" else 1.15, retry=action == "duel")
            return
        if self.tab_tried and s.hit("挑战", 595, 68, 840, 128) and s.hit("活动", 814, 68, 980, 128):
            self.menu_misses += 1
            if self.menu_misses % 3:
                self.wait(0.6)
                return
            if self.returning or self.fallback:
                self.returning = True
                self.outcome = self.outcome or "无活动"
                self.log("推荐和活动均未识别到活动，跳过")
                self.click((117, 39), 1)
            else:
                self.fallback = True
                self.log("活动未命中，按名称检查推荐")
                self.click((375, 102), 1)
            return
        self.wait(1)

    def play(self):
        self.log("开始", "彩排接管" if self.practice else "通用接管" if self.assist else "每日胜场")
        if self.daily and datetime.now(self.CLOSE.tzinfo) >= self.CLOSE:
            self.log("本期特别演出大作战已结束，自动跳过")
            return True
        while True:
            s = self.observe()
            if s.hit(r"消耗水晶|充值|购买次数|是否购买|支付|重新登录|网络异常|退出游戏"):
                raise StopShow("存在付费、登录或退出提示，停止操作")
            back = s.hit("^返回$", 382, 554, 929, 687)
            if (
                back
                and s.hit("积分变化", 329, 367, 925, 555)
                and s.hit("对局失败|对局胜利|完美胜利|胜利累计", 367, 126, 920, 346)
            ):
                self.score_reads += 1
                if self.score_reads > 4:
                    raise StopShow("积分结算页面未切换")
                self.log("积分结算", s.read(329, 367, 925, 555))
                self.click(back, 4, retry=self.score_reads % 2 == 1)
                self.recheck = True
                self.in_game = False
                if self.assist:
                    return True
                continue
            exit_button = s.hit("^退出$", 425, 571, 899, 714)
            if (
                exit_button
                and s.hit("胜利累计|符文|羁绊", 298, 188, 982, 539)
                and s.hit("对局结束|完美胜利|对局胜利|对战结束|对局失败", 416, 61, 864, 215)
            ):
                self.final_reads += 1
                if self.final_reads > 5:
                    raise StopShow("整局结算页面未切换")
                self.log("整局结算，退出对局")
                self.click(exit_button, 3.1, retry=self.final_reads % 2 == 1)
                self.recheck = True
                self.in_game = False
                if self.practice:
                    return True
                continue
            stage = None if self.returning or self.recheck else s.stage
            signature = stage or "menu"
            if signature == "menu":
                hub = event_hub(s, self.frame)
                signature = "menu-" + (hub or decide_menu(s.rows) or ("other",))[0]
                self.check_navigation(signature)
            if signature != self.previous:
                if self.pending:
                    self.lobby_button = None
                self.log("界面", self.count, signature)
                self.previous = signature
                self.idle = 0
            else:
                self.idle += 1
            self.check_preparation(stage)
            if self.idle >= (28 if stage in ("board", "fight") else 16):
                raise StopShow(f"未确认页面进展，暂停 {signature}")
            if stage:
                if stage in ("board", "shop", "weather", "fight", "result", "runes"):
                    if self.pending == "start":
                        self.game_reset()
                        self.started += 1
                    self.in_game = True
                    self.pending = ""
                if not self.in_game:
                    raise StopShow("当前界面缺少活动对局上下文")
                self.round_step(stage)
            else:
                result = self.menu()
                if result is not None:
                    self.log("已返回舰桥" if self.daily else "接管结束", self.outcome)
                    return result
