"""一槌定暴富的情报、估价、竞价键盘及结算识别。所有坐标为 1280×720。"""
import re
import time
from dataclasses import dataclass
from decimal import Decimal

import numpy as np

from .AuctionEntry import covered
from .AuctionKeypad import LIMIT, keypad, keys


@dataclass(frozen=True)
class Digits:
    amount: int
    points: list[tuple[int, int]]


@dataclass
class _PendingBid:
    turn: int
    amount: int
    clock: int
    deadline: float
    last_clock: int | None = None


def _active_submit(s, frame):
    # 右下角是背景的“出价”。只核对数字键盘下沿亮起的橙色按钮和我方状态。
    if (frame is None or not s.hit("^出价中$", 256, 76, 404, 141)
            or s.hit("^已出价$", 256, 76, 404, 141)):
        return False
    b, g, r = frame[624:661, 470:808].astype(np.int16).transpose(2, 0, 1)
    orange = (r >= 215) & (g >= 120) & (g <= 190) & (b < 130) & (r-g > 50)
    return orange.mean() > .6


def value_range(s):
    # 只读藏品栏。对手历史价格、自己的资金和情报中的均价都不计入已揭露价值。
    # 金币图标可能被 OCR 并进左侧标题，形成“揭露藏品价值6”。不要把它拼到金额里。
    rows = s.region(825, 76, 1266, 122)
    if len(rows) == 2 and rows[0][1] < 1000 and re.fullmatch(r".*价值\d?", rows[0][0]):
        rows = rows[1:]
    if len(rows) != 1:
        return None
    number = r"(?:\d{4,9}|\d{1,3}(?:,\d{3}){1,2})"
    m = re.fullmatch(rf"(?:.*价值)?({number})(?:[-~—–至]({number}))?", rows[0][0])
    if m:
        low, high = (int(t.replace(",", "")) for t in (m[1], m[2] or m[1]))
        if 5000 <= low <= high:
            return low, high
    return None


def bid(values, turn):
    """未揭露格按零计算，越接近最终轮越靠近下限，绝不跟着对方抬价。"""
    if not values or not 1 <= turn <= 5:
        return None
    low, high = values
    if low < 5000 or high < low:
        return None
    value = min(LIMIT, low * (92, 94, 96, 98, 99)[turn - 1] // 100)
    # 键盘有精确数值和“万”两种显示。整千便于回读，低于一万时留待更多情报。
    return value // 1000 * 1000 if value >= 10000 else None


def intelligence(s):
    """有三个独立情报卡和自己的选择提示才选，避开公共情报展示动画。"""
    if not s.hit("情报选择", 264, 78, 401, 136) or not s.hit("^确定$", 522, 610, 752, 691):
        return None
    cards = [s.read(x-192, 449, x+192, 563) for x in (220, 640, 1060)]
    if sum("藏品" in t or "鉴定" in t or "辨识" in t for t in cards) < 2:
        return None

    def score(t):
        # 优先直接扩充估值范围的线索，单件精确鉴定次之。
        if "轮廓" in t and "品质" in t:
            return 90
        if "完整揭示" in t or "独立鉴定" in t:
            return 80
        if "揭示" in t and ("红色" in t or "金色" in t):
            return 75
        if "品质" in t or "辨色" in t:
            return 60
        return 40 if "轮廓" in t else 10 if "均价" in t else 0

    return max(range(3), key=lambda i: score(cards[i]))


def selected(frame, index):
    x = (220, 640, 1060)[index]
    # 金框在卡片上下沿，卡片文字和物品颜色不参与判断。
    area = frame[428:442, x-170:x+170]
    b, g, r = area.transpose(2, 0, 1)
    return np.count_nonzero((r > 211) & (g > 126) & (g < 213) & (b < 137)) > 500


def seconds(s):
    clock = s.read(554, 10, 719, 54)
    if re.fullmatch(r"0[01]:[0-5]\d", clock):
        return int(clock[:2]) * 60 + int(clock[3:])
    return 0


def _zero_dividend(frame):
    """分红栏的单个红色 0 有时被识别为 I。检查整栏只有一枚中空数字。"""
    if frame is None:
        return False
    b, g, r = frame[611:659, 530:795].astype(np.int16).transpose(2, 0, 1)
    mask = (r > 200) & (r - g > 60) & (r - b > 60)
    y, x = np.where(mask)
    if not len(x):
        return False
    left, top = x.min(), y.min()
    w, h = x.max() + 1 - left, y.max() + 1 - top
    if not (30 <= left <= 41 and 3 <= top <= 12 and 15 <= w <= 22 and 26 <= h <= 35):
        return False
    digit = mask[top:top+h, left:left+w]
    mid = digit[h//3:2*h//3]
    # 上下封口、两侧实心且中间贯通。拒绝空白、竖线、8 和未翻完的奖励数字。
    return (digit[:5, w//3:2*w//3].mean() > .65
            and digit[-5:, w//3:2*w//3].mean() > .65
            and mid[:, 1:w//3].mean() > .8 and mid[:, -w//3:-1].mean() > .8
            and mid[:, w//2-1:w//2+1].mean() < .15)


class Auction:
    def __init__(self):
        self.started = self.skipped = False
        self.result = None
        self.turn = self.target = self.edits = 0
        self.pending = None
        self.submitted = {}
        self.verified = {}
        self.estimates = {}

    def decide(self, s, frame):
        if s.hit("^竞拍结束$", 420, 20, 850, 100):
            self.pending = None
            self.started = True
            return self.settle(s, frame)
        if not s.hit("^竞拍时刻$", 60, 5, 272, 62):
            self.pending = None
            return None
        self.started = True
        pad = keypad(s)
        if pad is not None:
            if covered(s.lines):
                self.pending = None
                return None
            if self.pending:
                return self.retry_submit(s, frame, pad[0])
            return self.edit(s, pad, frame)
        # 键盘消失即取消补按资格。仅凭未收到回显不能重新打开或提交。
        self.pending = None
        # 中间下方会显示往轮历史，不能据此重置本轮状态。
        current = re.fullmatch(r"第([1-5])回合", s.read(469, 85, 705, 135))
        if not current:
            return None
        turn = int(current[1])
        if turn in self.submitted and s.hit("^已出价$", 256, 76, 404, 141):
            price = re.fullmatch(r"(\d+(?:\.\d+)?)万", s.read(1055, 612, 1236, 684))
            if price and Decimal(price[1]) * 10000 == self.submitted[turn]:
                self.verified[turn] = self.submitted[turn]
            return None
        if turn < self.turn or seconds(s) < 8:
            return None
        if turn > self.turn:
            self.turn, self.target, self.edits = turn, 0, 0
        choice = intelligence(s)
        if choice is not None:
            if selected(frame, choice):
                return "确认情报", 640, 651
            return "选择情报", (220, 640, 1060)[choice], 504
        if not (s.hit("^出价中$", 256, 76, 404, 141) and s.hit("^出价$", 1055, 612, 1236, 684)
                and s.hit("^个人情报$", 450, 610, 720, 680)):
            return None
        if turn in self.submitted:
            return None
        values = value_range(s)
        target = bid(values, turn)
        if not target:
            self.estimates.pop(turn, None)
            return None
        # 动画中未揭露完全的估值可能跳动，等待同一回合两次结果一致。
        previous = self.estimates.get(turn)
        self.estimates[turn] = values
        if previous == values:
            self.target = target
            return f"第{turn}轮打开出价框，目标{target}", 1145, 643
        return None

    def retry_submit(self, s, frame, amount):
        pending = self.pending
        remaining = seconds(s)
        # 键盘遮住回合号，必须从首按到补按连续确认同一个键盘，倒计时不能重置。
        if (pending.turn != self.turn or self.turn in self.verified
                or amount != pending.amount or amount != self.target
                or time.monotonic() > pending.deadline or remaining < 5
                or remaining > (pending.last_clock or pending.clock)
                or not _active_submit(s, frame)):
            self.pending = None
            return None
        previous = pending.last_clock
        pending.last_clock = remaining
        if previous is None or remaining == previous or pending.clock - remaining < 2:
            return None
        self.pending = None
        return f"第{self.turn}轮键盘未关闭，复核后补按出价{amount}", 640, 643

    def edit(self, s, pad, frame):
        amount, low, high = pad
        if not 10000 <= self.target <= LIMIT or seconds(s) < 4 or self.turn in self.submitted:
            return None
        if amount == self.target and self.edits:
            self.submitted[self.turn] = amount
            if _active_submit(s, frame):
                self.pending = _PendingBid(self.turn, amount, seconds(s), time.monotonic() + 8)
            return f"第{self.turn}轮核对金额后出价{amount}", 640, 643
        if amount < 0 or self.edits >= 3:
            return None
        if amount:
            return "清除不匹配金额", 844, 550
        if not low <= self.target <= min(high, LIMIT):
            return None
        self.edits += 1
        if (self.edits == 1 and self.verified.get(self.turn-1) == self.target
                and s.hit("^上次出价$", 790, 440, 900, 493)):
            return "沿用上次出价", 840, 465
        return Digits(self.target, keys(self.target))

    def settle(self, s, frame=None):
        # 未翻完的藏品不会计入价值，结算动画的收益和退出按钮会提前出现。
        leave = s.hit("^退出$", 1010, 566, 1240, 675)
        summary = s.hit("^结算评价$", 530, 445, 754, 512)
        dividend = s.hit("^分红收益$", 531, 550, 720, 607)
        # 成交横幅会一直等点击。此时右下方按钮只推进展示，不能记作离开结算。
        if (leave and not summary and not dividend and s.hit("^成交价格$", 750, 326, 935, 376)
                and s.hit(r"^[\d,]+$", 750, 376, 935, 427)):
            self.result = None
            return "关闭成交横幅", *leave
        result = tuple(s.read(530, y-24, 795, y+24) for y in (254, 346, 438, 635))
        if (leave and summary and dividend and result[3] in ("", "I", "l", "O", "o", "|")
                and _zero_dividend(frame)):
            result = (*result[:3], "0")
        if leave and summary and dividend and all(re.fullmatch(r"[+\-]?[\d,]+", n) for n in result):
            if self.result == result:
                return "离开结算", *leave
            self.result = result
        else:
            self.result = None
            skip = s.hit("^跳过动画$", 355, 87, 530, 154)
            if skip and not self.skipped:
                self.skipped = True
                return "跳过鉴定动画", *skip
        return None
