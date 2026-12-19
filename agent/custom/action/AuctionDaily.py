"""桌面端「一槌定暴富！」。以活动任务页进度为准，仅补当天缺少的对局。"""
import re
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

from maa.custom_action import CustomAction

from ..utils.AuctionEntry import covered, route
from ..utils.AuctionBid import Auction, Digits
from ..utils.ElysianFocus import guard_preparation
from ..utils.Logger import Logger
from ..utils.ShowRound import Screen


def _lobby_controls(s):
    return (s.hit(r"[槌锤]定暴富", 65, 5, 275, 62)
            and s.hit("^入场消耗$", 940, 550, 1100, 628)
            and s.hit("^开始匹配$", 975, 628, 1260, 695))


def _partner_intro(s):
    # 横幅右侧依次是搭档名、简介、技能名和效果。大厅常驻搭档栏在更右侧。
    return (s.hit("^.{1,16}$", 642, 253, 913, 298)
            and s.hit(".{4,}", 642, 301, 1135, 341)
            and s.hit("^.{2,16}$", 642, 345, 913, 383)
            and s.hit("藏品|揭示|鉴定|辨识|品质|轮廓|出价|竞拍|收益", 642, 386, 1135, 445))


def _dimmed(frame):
    # 介绍遮罩下仍能读出背景按钮，但白色按钮底板已变暗。
    return frame is not None and (frame[653:684, 999:1236].min(axis=2) > 160).mean() < .15


def lobby(s, frame=None):
    return (not covered(s.lines) and not s.hit("^(领取奖励|点击空白.*关闭)$")
            and not _partner_intro(s) and not _dimmed(frame) and _lobby_controls(s))


def progress(s):
    """排除累计次数 9/10 和任务奖励 15/300，按任务描述与同一行进度配对。"""
    counts = set()
    for text, _, y in s.region(365, 158, 781, 618):
        if re.search("今日完成2次竞拍对局", text):
            for n, _, _ in s.region(477, y-58, 655, y-21):
                if re.fullmatch("[012]/2", n):
                    counts.add(int(n[0]))
    return counts.pop() if len(counts) == 1 else None


class NavigationError(RuntimeError):
    """业务流程无法继续，仍可在确认页面后原路返回。"""


class Daily:
    def __init__(self, context, log):
        self.context = guard_preparation(context)
        self.ctrl = self.context.tasker.controller
        self.log = log
        self.games = 0
        self.progress = self.before = None
        self.match = None
        self.done = False
        self.return_only = False
        self.reward = False
        self.visits = Counter()
        self.hits = 0
        self.last = None
        self.still = 0
        self.home = 0

    def observe(self):
        frame = self.ctrl.post_screencap().wait().get()
        if frame is None or frame.shape != (720, 1280, 3):
            raise RuntimeError("请使用 16:9 桌面游戏画面")
        ocr = self.context.run_recognition("一槌定暴富-OCR", frame)
        lines = [{"text": item.text, "box": list(item.box)} for item in ocr.all_results] if ocr else []
        return frame, Screen(lines)

    def press(self, x, y, duration=.14):
        if self.context.tasker.stopping or not self.ctrl.post_touch_down(x, y).wait().succeeded:
            raise RuntimeError("竞拍操作中止")
        try:
            time.sleep(duration)
        finally:
            if not self.ctrl.post_touch_up().wait().succeeded:
                raise RuntimeError("无法松开鼠标")

    def exit_by_space(self):
        # 大厅里 Space 是匹配。只在独立新帧仍是同一局的完整结算时短按一次。
        frame, screen = self.observe()
        if not screen.hit("^竞拍结束$", 420, 20, 850, 100) or covered(screen.lines):
            return
        action = self.match.settle(screen, frame)
        if not action or action[0] != "离开结算":
            return
        self.log.info("已复核竞拍结算页，使用 Space 退出")
        self.press_space()

    def press_space(self):
        if self.context.tasker.stopping or not self.ctrl.post_key_down(32).wait().succeeded:
            raise RuntimeError("竞拍空格键未按下")
        try:
            time.sleep(.12)
        finally:
            if not self.ctrl.post_key_up(32).wait().succeeded:
                raise RuntimeError("无法松开竞拍空格键")

    def start_match(self):
        # 关闭任务页后可能还在转场。用新帧再次核对，不在输入后补点或补按。
        frame, screen = self.observe()
        button = lobby(screen, frame)
        if (not button or not screen.hit("^5000$", 1155, 561, 1267, 621)
                or not screen.hit("^跳蚤市场$", 125, 490, 288, 553)):
            raise NavigationError("匹配前复核未通过，取消本次输入")
        info = self.ctrl.info or {}
        if (info.get("type") == "win32" and info.get("keyboard_method")
                and screen.hit("(?i)^space$", 1055, 687, 1185, 716)):
            self.log.info("已复核跳蚤市场与 5000 入场费，使用 Space 开始匹配")
            self.press_space()
        else:
            self.log.info("竞拍操作 开始匹配 %s", button)
            self.press(*button, .21)

    def move(self, choice):
        if isinstance(choice, Digits):
            self.log.info("竞拍输入 %s，等待完整数值与万位显示一致", choice.amount)
            # 首位和末尾的「0000」都可能漏输。各键按足 210 ms，仍须回读金额。
            for x, y in choice.points:
                self.press(x, y, .21)
                time.sleep(.12)
            time.sleep(.4)
            return
        name, x, y = choice
        self.hits = self.hits + 1 if self.last == name else 1
        self.last = name
        # 两局各五轮，首局一次补按不能耗掉第二局的次数。导航仍按全程累计。
        key = (self.games if self.match and self.match.started else None, name)
        self.visits[key] += 1
        if self.hits > 3 or self.visits[key] > 10:
            raise NavigationError(f"操作后页面未变化，停止{name}")
        # 正常首选按钮。按钮无响应或从已有结算页续跑时，允许一次快捷键。
        if name == "开始匹配":
            self.start_match()
        elif (name == "离开结算" and self.match and self.match.result
                and self.hits == (2 if self.games else 1)
                and (self.ctrl.info or {}).get("type") == "win32"
                and self.ctrl.info.get("keyboard_method")):
            self.exit_by_space()
        else:
            self.log.info("竞拍操作 %s (%s,%s)", name, x, y)
            self.press(x, y, .21)
        time.sleep(1.2 if name in ("离开结算", "领取每日奖励", "离开竞拍大厅", "进入一槌定暴富", "关闭搭档介绍") else .55)

    def on_bridge(self, s, frame):
        if (covered(s.lines) or not s.hit("^活动$", 112, 165, 205, 215)
                or not s.hit("^出击$", 1080, 295, 1235, 395)):
            return False
        home = self.context.run_recognition("一槌定暴富-舰桥", frame)
        return bool(home and home.hit)

    def step(self, s, frame):
        # 进入返程后单向收尾。夹入大厅、提示框或过渡帧都必须重新确认舰桥。
        returning = self.done or self.return_only
        bridge = self.on_bridge(s, frame)
        self.home = self.home + 1 if returning and bridge else 0
        if bridge:
            if not returning:
                if self.match:
                    return None
                self.progress = None
            return route(s.lines, True, returning)
        if (_lobby_controls(s) and _dimmed(frame) and _partner_intro(s)
                and not covered(s.lines) and not s.hit("^领取奖励$")):
            # 只点遮罩空白，不能按 Space 或点击背景返回。保留开局前的进度作比较。
            self.progress = None
            return "关闭搭档介绍", 495, 56
        if returning:
            if (s.hit("^活动任务$", 460, 42, 845, 109) and s.hit("每日任务", 75, 110, 335, 182)
                    and s.hit("今日完成[12]次竞拍对局", 350, 120, 799, 620)
                    and not s.hit("^(确定|确认|取消|领取奖励|-?DIALOG)$")):
                return "关闭每日任务", 1233, 74
            if lobby(s, frame):
                return "离开竞拍大厅", 50, 33
            return route(s.lines, False, True)

        if (s.hit("^领取奖励$", 463, 100, 800, 195)
                and s.hit("活动任务", 430, 46, 819, 110)
                and s.hit("^确定$", 487, 484, 792, 595)):
            return "关闭每日奖励", 640, 544
        if self.reward and s.hit("点击空白.*关闭"):
            return "关闭奖励", 629, 662
        if s.hit("^活动任务$", 460, 42, 845, 109) and s.hit("每日任务", 75, 110, 335, 182):
            if not s.hit("今日完成[12]次竞拍对局", 350, 120, 799, 620):
                return "切换每日任务", 212, 149
            claim = s.hit("^(?:点击)?领取(?:奖励)?$", 1000, 130, 1199, 598)
            if claim:
                self.reward = True
                return "领取每日奖励", *claim
            count = progress(s)
            if count is None:
                return None
            # 首档奖励只有两项。三项以上已完成时，不接受 OCR 误读出的低进度。
            claimed = sum(bool(re.fullmatch("已?完成", t)) for t, _, _ in s.region(995, 132, 1199, 612))
            if (count == 2) != (claimed >= 3):
                return None
            if ((self.before is not None and count <= self.before)
                    or (self.progress is not None and count < self.progress)):
                return None
            self.log.info("今日竞拍进度 %s/2", count)
            if count == 2 and not self.games:
                self.log.info("今日竞拍已完成，跳过匹配")
            self.before = None
            self.progress = count
            self.done = count == 2
            return "关闭每日任务", 1233, 74
        enter = lobby(s, frame)
        if enter:
            if self.match:
                if not self.match.started:
                    return None
                self.log.info("各轮估值 %s，尝试提交 %s，已确认 %s", self.match.estimates,
                              self.match.submitted, self.match.verified)
                self.match = None
                self.progress = None
            if self.progress is None:
                if s.hit("^任务$", 160, 592, 285, 710):
                    return "查看每日竞拍进度", 217, 646
                return None
            if not s.hit("^5000$", 1155, 561, 1267, 621):
                if s.hit("^跳蚤市场$", 125, 490, 288, 553):
                    return "选择跳蚤市场", 214, 526
                return None
            if not s.hit("^跳蚤市场$", 125, 490, 288, 553) or self.games >= 2:
                raise NavigationError("场地或局数不符，停止匹配")
            self.games += 1
            self.before = self.progress
            self.match = Auction()
            self.log.info("跳蚤市场，入场费 5000，总资金 %s", s.read(1100, 78, 1279, 124))
            return "开始匹配", *enter
        if s.hit("^竞拍结束$", 420, 20, 850, 100):
            if covered(s.lines):
                if self.match:
                    self.match.result = None
                return None
            if not self.match:
                self.match = Auction()
        if self.match:
            verified = len(self.match.verified)
            result = self.match.decide(s, frame)
            if len(self.match.verified) > verified:
                self.log.info("游戏已显示出价及对应金额 %s", self.match.verified)
            if self.match.result and result:
                self.log.info("最终成交价、藏品价值、买方收益和分红 %s", self.match.result)
            return result
        return route(s.lines, False, False)

    def run(self):
        try:
            return self.drive(900)
        except NavigationError as exc:
            if self.context.tasker.stopping:
                return False
            self.log.warning("竞拍流程中断，尝试从已识别的页面返回舰桥。%s", exc)
            self.return_only = True
            self.home = self.still = 0
            self.drive(20)
            return False

    def drive(self, timeout):
        deadline = time.monotonic() + timeout
        while not self.context.tasker.stopping and time.monotonic() < deadline:
            frame, screen = self.observe()
            choice = self.step(screen, frame)
            if self.home >= 2:
                self.log.info("已连续两帧确认舰桥")
                return self.done and not self.return_only
            if choice:
                self.move(choice)
                self.still = 0
            else:
                self.still += 1
                if self.still > (90 if self.match and not self.return_only else 12):
                    raise NavigationError("未确认下一步，停止操作")
                time.sleep(.25)
        if not self.context.tasker.stopping:
            raise NavigationError("导航超时，未确认返回舰桥")
        return False


class AuctionDaily(CustomAction):
    # 国服活动页的最后一分钟为 2027-01-28 03:59，按服务器时区判断。
    CLOSE = datetime(2027, 1, 28, 4, tzinfo=timezone(timedelta(hours=8)))

    def run(self, context, argv):
        with Logger("一槌定暴富", context) as log:
            if datetime.now(self.CLOSE.tzinfo) >= self.CLOSE:
                log.info("本期一槌定暴富已结束，跳过竞拍")
                return True
            try:
                return Daily(context, log).run()
            except Exception:
                log.exception("竞拍未完成")
                return False
