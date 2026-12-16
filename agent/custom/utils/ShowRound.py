"""特别演出大作战。所有位置均为控制器的 1280×720 逻辑坐标。"""

import re
from unicodedata import normalize

import numpy as np

from .ShowBoard import SHOP_X


class Screen:
    def __init__(self, rows):
        self.rows = rows
        self.lines = []
        for row in rows:
            x, y, w, h = row["box"]
            text = "".join(normalize("NFKC", row["text"]).split())
            if text:
                self.lines.append((text, int(x + w / 2), int(y + h / 2)))
        self.lines.sort(key=lambda a: (a[2] // 7, a[1]))
        self.text = " ".join(a for a, _, _ in self.lines)

    def region(self, left, top, right, bottom):
        return [(s, x, y) for s, x, y in self.lines if left <= x <= right and top <= y <= bottom]

    def read(self, *rect):
        return "".join(t for t, _, _ in self.region(*rect))

    def hit(self, pattern, *rect):
        for s, x, y in self.region(*rect) if rect else self.lines:
            if re.search(pattern, s):
                return x, y
        return None

    @property
    def runes(self):
        return [self.read(x - 147, 323, x + 147, 530) for x in (325, 640, 955)]

    @property
    def traits(self):
        return [
            s
            for s, x, y in self.region(45, 162, 218, 410)
            if re.search("[一-龥]", s) and not re.search("专属|返回|说明", s)
        ]

    @property
    def roster(self):
        return [self.read(x - 77, 279, x + 77, 309) for x in SHOP_X]

    @property
    def population(self):
        m = re.search(r"(\d{1,2})/(\d{1,2})", self.read(265, 102, 465, 146))
        if m and 1 <= int(m[2]) <= 12 and int(m[1]) <= int(m[2]):
            return int(m[1]), int(m[2])
        return None

    @property
    def gold(self):
        t = self.read(1063, 649, 1147, 681)
        m = re.search(r"(?<!\d)(\d{1,3})$", t)
        return int(m[1]) if m and int(m[1]) < 300 else None

    @property
    def level(self):
        m = re.search(r"等级(\d+)", self.read(22, 563, 138, 604))
        return int(m[1]) if m and int(m[1]) <= 12 else 0

    @property
    def stage(self):
        if self.hit("选择专属戏注|剩余刷新次数", 410, 24, 830, 142):
            return "runes"
        if self.hit("当前天气", 440, 95, 813, 234):
            return "weather"
        if self.hit("获得道具|百宝戏箱", 420, 100, 858, 282):
            return "loot"
        if self.hit("使用道具", 440, 90, 838, 203):
            return "item"
        if self.hit("选择棋子|应用道具效果", 245, 64, 1010, 135) or self.hit("取消选择", 1050, 94, 1270, 162):
            return "target"
        if self.hit("当前阶段|相关羁绊", 20, 42, 805, 205):
            return "details"
        if self.hit("^(对局胜利|对战失败|活力值结算|胜利累计|对局失败)$", 455, 85, 845, 460):
            return "result"
        if self.hit("轮次|/20", 438, 82, 804, 148) or self.hit("(?i)^[x×][1234]$", 1190, 54, 1260, 98):
            return "fight"
        if self.hit("购买经验|等级[0-9]|下回合", 12, 550, 240, 692) and (
            self.population or self.hit("棋子数|角色名录|推荐阵容")
        ):
            if self.hit("刷新", 1000, 444, 1210, 503) or len(self.region(404, 461, 924, 488)) >= 4:
                return "shop"
            if self.hit("开始战斗", 1050, 420, 1278, 536) and self.hit("[前后]排区|道具|棋子数"):
                return "board"
        return None


def free_refresh(frame):
    # 仅免费刷新时，在刷新按钮上方显示墨绿底提示和绿色次数。
    b, g, r = frame[405:437, 1035:1175].astype(np.int16).transpose(2, 0, 1)
    return ((g > r + 30) & (g > b - 5) & (g > 140)).sum() >= 16


def item_slots(frame):
    # 道具使用后其余物品自动向前填空。
    return [
        (x, y)
        for y in (198, 263, 328)
        for x in (1097, 1162, 1227)
        if (frame[y - 24 : y + 24, x - 24 : x + 24, 1] > 119).mean() > 0.13
    ]


def value(frame, slot):
    """估算稀有度，加上升 A/S 的橙色图标加权。空格不参与。"""
    x, y, role = slot
    if role == "empty":
        return 0.0
    b, g, r = frame[y - 47 : y + 14, x - 42 : x + 42].astype(np.int16).transpose(2, 0, 1)
    bright = (b > 139) & (r > 147) & (g < b - 39) & (g < r - 17)
    quality = 1
    for cost, mask in (
        (2, (g > r + 47) & (g > 174)),
        (3, (b > 186) & (b > r + 60) & (b > g + 12)),
        (4, bright),
        (5, (r > 212) & (g > 151) & (r > b + 78)),
    ):
        if mask.mean() > 0.14:
            quality = cost
    # B 卡合成一半时外环也为金色，评级只看徽章中心。
    rank = frame[y - 56 : y - 40, x - 41 : x - 25]
    return quality + (
        2 if ((rank[:, :, 2] > 210) & (rank[:, :, 1] > 125) & (rank[:, :, 0] < 62)).mean() > 0.18 else 0
    )


def row(slot):
    return "front" if slot[1] < 345 else "back"


def open_positions(slots, bench, population):
    """返回实际还缺几名出战棋子和能补位的排。商店打开后只用最近一次完整棋盘。"""
    if not slots or not population:
        return None
    n, cap = population
    active = [c for c in slots if c[2] != "empty"]
    if not 0 <= n == len(active) < cap <= len(slots):
        return None
    if any(c[2] not in ("both", row(c)) for c in active):
        return None
    # 专属排棋子先就位，通用棋子可以在两排之间挪动。
    roles = [c[2] for c in active + list(bench)]
    space = {
        side: max(0, sum(row(c) == side for c in slots) - roles.count(side)) for side in ("front", "back")
    }
    free = max(0, sum(space.values()) - roles.count("both"))
    missing = max(0, cap - (len(slots) - free))
    return missing, {side for side in space if space[side] and missing}


def place(slots, bench, population, score, *, replace=True, blocked=()):
    """修正红灯，再填充人口，最后换上更强的候补。每帧只执行一次拖动。"""

    def available(src, dst):
        return (src[:2], dst[:2]) not in blocked

    active = [c for c in slots if c[2] != "empty"]
    free = [c for c in slots if c[2] == "empty"]
    waiting = sorted((c for c in bench if c[2] != "empty"), key=score, reverse=True)
    for src in active:
        if src[2] in ("both", row(src)):
            continue
        for dst in free + active:
            if row(dst) == src[2] and dst[2] in ("empty", "both", row(src)) and available(src, dst):
                return src, dst
        for src2 in waiting:
            if src2[2] in ("both", row(src)) and available(src2, src):
                return src2, src
    if population and population[0] < population[1]:
        for src in waiting:
            choices = [c for c in free if src[2] in (row(c), "both") and available(src, c)]
            if choices:
                return src, max(choices, key=lambda t: sum(row(f) == row(t) for f in free))
        # 通用棋子可以挪到另一排，腾出对应的位置。
        for src in waiting:
            for move in active:
                if row(move) == src[2] and move[2] == "both" and available(src, move):
                    for dst in free:
                        if row(dst) != row(move) and available(move, dst):
                            return move, dst
    if replace and active:
        full = population and population[0] == population[1] == len(active)
        for src in waiting:
            usable = [c for c in active if src[2] in (row(c), "both") and available(src, c)]
            weakest = min(usable, key=score, default=None)
            if weakest and score(src) >= score(weakest) + 2:
                return src, weakest
            # 满编时不能直接拖入空格。先把另一排的弱通用棋挪到候补能站的排，
            # 下一帧它就能直接被换下。要求同样的分差，避免只挪位却无法升级。
            if full and src[2] in ("front", "back"):
                dst = next((c for c in free if row(c) == src[2] and available(src, c)), None)
                if dst:
                    flexible = min(
                        (c for c in active if c[2] == "both" and row(c) != src[2] and available(c, dst)),
                        key=score,
                        default=None,
                    )
                    if flexible and score(src) >= score(flexible) + 2:
                        return flexible, dst
    return None


def target(order, slots, bench, score, assigned):
    """保留能上阵的高阶棋子，优先把技能分给尚未装配的角色。"""
    live = [s for s in slots if s[2] != "empty"]
    if order == "bench":
        live = [s for s in bench if s[2] != "empty"] or live
    elif order in ("front", "back"):
        live = [s for s in live if row(s) == order] or live

    def priority(s):
        return score(s) + (1.8 if order == row(s) else 0) - 3 * assigned.get(s[:2], 0)

    return max(live, key=priority, default=None)
