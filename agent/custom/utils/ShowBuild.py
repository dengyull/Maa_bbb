"""「特别演出大作战」单局选牌和专属戏注策略。只接收已识别的信息，不执行操作。"""

import re
import unicodedata

# 按角色而非卡面职业后缀查羁绊。一个角色有多张棋子时优先匹配完整别名。
# 9.2 羁绊名册参考 https://t.me/Seele_Leaks/38406 ，名称以游戏界面为准。
_COURT = "黄金庭院"
_MEN = "黄金庭院-男生宿舍"
_WOMEN = "黄金庭院-女生部落"
_HYPERION = "休伯利安11号"
_GROUPS = {
    "星际行动": "科拉莉 赫丽娅 寻梦者 希娜狄雅 魔赫 龙科",
    "洛星异闻": "晨雪 娜赫拉 游云 神寻梦者 神希娜",
    "七术": "白及 利托斯特 瑟拉珮姆 阿婕塔 灯 瑟莉姆 松雀",
    "星月奇缘": "观星 月下",
    _WOMEN: "帕朵 格蕾修 伊甸 樱 维尔薇 符华 梅比乌斯 阿波尼亚 爱莉希雅",
    _MEN: "千劫 科斯魔 苏 凯文",
    _HYPERION: "比安卡 李素裳 丽塔 德丽莎 希儿",
    "后崩坏书": "卡萝尔 缇米朵 后崩芽衣 大鸭鸭",
    "天命之光": "塞西莉亚 卡莲 崩符 主教德丽莎 天元 姬子 剑士李素裳 月魂 奥托",
    "盐雪圣城": "苏莎娜 死生希儿 羽兔 时雨绮罗 识之律者 薇塔",
    "御三家": "真理 始源 终焉",
    "星球神": "神希娜 薇塔 终焉",
    "工作狂热": "利托斯特 灯 观星 梅比乌斯 凯文 丽塔 塞西莉亚 主教德丽莎",
    "摸鱼大师": "科拉莉 娜赫拉 帕朵 德丽莎",
    "术士": "白及 松雀 阿波尼亚 苏",
    "剑士": "寻梦者 樱 李素裳 缇米朵 后崩芽衣 天元 剑士李素裳 始源",
    "护卫": "龙科 游云 利托斯特 阿婕塔 科斯魔 比安卡 月魂 奥托",
    "狂战": "魔赫 瑟莉姆 月下 符华 千劫 卡萝尔 崩符 姬子 苏莎娜 羽兔",
    "辅助": "希娜狄雅 晨雪 瑟拉珮姆 格蕾修 爱莉希雅 希儿 死生希儿",
    "枪手": "赫丽娅 伊甸 维尔薇 大鸭鸭 卡莲 时雨绮罗 真理",
    "律者": "神寻梦者 死生希儿 识之律者 真理 始源 终焉",
}
_CARDS = {}
for _group, _names in _GROUPS.items():
    for _name in _names.split():
        _CARDS.setdefault(_name, set()).add(_group)
        if _group in (_WOMEN, _MEN):
            _CARDS[_name].add(_COURT)

_ALIASES = {
    "黄金庭院男生宿": _MEN,
    "黄金庭院女生部": _WOMEN,
    "男生宿舍": _MEN,
    "女生部落": _WOMEN,
    "休伯利安": _HYPERION,
    "摸鱼者": "摸鱼大师",
    "工作狂": "工作狂热",
    **{g: g for g in _GROUPS if g not in (_WOMEN, _MEN)},
    _COURT: _COURT,
}
_NICKNAMES = {
    "华学生": "符华",
    "干劫": "千劫",
    "白鹿游云": "游云",
    "逆命魔龙": "龙科",
    "虚空万藏": "奥托",
    "芽衣队长": "后崩芽衣",
    "布洛妮娅银翼": "大鸭鸭",
    "希儿愈生": "死生希儿",
    "帕朵菲莉丝": "帕朵",
    "无量塔姬子": "姬子",
    "八重樱": "樱",
    "赫利娅": "赫丽娅",
    "苏珊娜": "苏莎娜",
    "识律": "识之律者",
    "希娜": "希娜狄雅",
    "幽兰黛尔": "比安卡",
    "阿捷塔": "阿婕塔",
    "瑟拉皮姆": "瑟拉珮姆",
    "瑟拉佩姆": "瑟拉珮姆",
    "缇米": "缇米朵",
    "符华渡尘": "崩符",
    "丽塔月魂": "月魂",
    "德丽莎主教": "主教德丽莎",
    "希儿死生": "死生希儿",
    "比安卡天元": "天元",
    "幽兰黛尔天元": "天元",
    "芽衣后崩": "后崩芽衣",
    "布洛妮娅后崩": "大鸭鸭",
    "琪亚娜": "终焉",
    "布洛妮娅": "真理",
    "芽衣": "始源",
}
_NAMES = sorted({**{n: n for n in _CARDS}, **_NICKNAMES}.items(), key=lambda pair: -len(pair[0]))
_COLORS = ("", "灰色", "绿色", "蓝色", "紫色", "金色")


def _clean(text):
    return re.sub(r"[^\u4e00-\u9fff0-9A-Za-z]", "", unicodedata.normalize("NFKC", text or ""))


def _traits(text):
    """OCR 常将两条宿舍羁绊截断到「男生宿」「女生部」。"""
    text = _clean(text)
    found = set()
    for label, group in _ALIASES.items():
        if label in text:
            found.add(group)
    if found & {_MEN, _WOMEN}:
        found.discard(_COURT)
    return found


def _card_traits(name, cost):
    # 同名棋子若后缀被 OCR 漏掉，按商店稀有度及推荐阵容里的颜色区分。
    if name.startswith("李素裳") and cost == 4:
        return _CARDS["剑士李素裳"]
    if name.startswith(("比安卡", "幽兰黛尔")) and cost == 3:
        return _CARDS["天元"]
    if name == "符华" and cost == 2:
        return _CARDS["崩符"]
    for alias, key in _NAMES:
        if name.startswith(alias):
            return _CARDS[key]
    return set()


def _rarities(text):
    return {cost for cost, color in enumerate(_COLORS) if cost and color in text}


CORE = ("千劫", "干劫", "科斯魔", "格蕾修", "帕朵", "樱", "伊甸")
COURT_TARGET = {"男生宿舍": 2, "女生部落": 3}
_LIQUIDATE = re.compile(r"洗洗睡|出售.{0,20}(?:备演区|候补区|所有棋子)|(?:卖出|清空|移除)所有棋子")
_SHUFFLE = re.compile(r"大洗牌|所有棋子立即随机变化")


class Build:
    """每局创建一次。实际羁绊优先于买牌意向，购买失败不会虚增羁绊。"""

    def __init__(self, *, daily=False):
        self.daily = daily
        self.style = _COURT if daily else "灵活过渡"
        self.court_count = 0
        self.dorms = {}
        self._recruited = set()
        self.runes: list[str] = []
        self.weather = ""
        self._board: list[str] = []
        self._level = 1
        self._wins = 0
        self._round = 0
        self._bonus_purple = False

    def set_court(self, branches):
        members = [name for name in branches if name]
        self.court_count = len(members)
        self.dorms = {group: members.count(group) for group in COURT_TARGET}
        self._recruited.clear()

    @property
    def forming(self):
        return self.court_count < 5 or any(self.dorms.get(k, n) < n for k, n in COURT_TARGET.items())

    def court_bonus(self, group, active):
        if not (self.daily and group):
            return 0
        have = self.dorms.get(group, 0)
        goal = COURT_TARGET.get(group, 0)
        # 保住刚好够激活的成员，优先让候补区缺少的分支换下超编成员。
        return 8 + (8 if goal and (have < goal or (active and have == goal)) else 0)

    def missing_branches(self, bench):
        """候补也能补缺。成交后到再次读盘前，每个分支只额外招募一次。"""
        waiting = list(bench)
        return {
            branch
            for branch, goal in COURT_TARGET.items()
            if branch in self.dorms
            and branch not in self._recruited
            and self.dorms[branch] + waiting.count(branch) < goal
        }

    @staticmethod
    def card_branch(name, cost):
        groups = _card_traits(_clean(name), cost)
        return next((branch for branch in COURT_TARGET if _COURT + "-" + branch in groups), None)

    def purchased(self, cost, recruit=None):
        """仅在确认成交后记录新成员和限下一次的戏注效果。"""
        if recruit:
            self._recruited.add(recruit)
        if cost == 4:
            self._bonus_purple = False

    def progress(self, wins, round_number):
        """胜场进度和当前回合分别读取，缺失时保留最后可信值。"""
        if 0 <= wins <= 8 and wins <= round_number <= 30:
            self._wins = wins
            self._round = round_number

    def update(self, traits: list[str], weather: str = ""):
        if weather.strip():
            self.weather = _clean(weather)
        board = []
        for row in traits:
            for group in sorted(_traits(row)):
                if group not in board:
                    board.append(group)
        # 商店遮挡、界面切换时可能读不到左侧。每局会重新创建 Build。
        if board:
            self._board = board
        self._update_style()

    def _update_style(self):
        if self.daily:
            self.style = _COURT
            return
        votes = {group: max(1, 8 - i) for i, group in enumerate(self._board)}
        for rune in self.runes:
            for group in _traits(rune):
                votes[group] = votes.get(group, 0) + 5
        # 13 黄金庭院与男女分支在左侧分开显示，合流之后以整个庭院为构筑目标。
        if _COURT in votes and _MEN in votes and _WOMEN in votes:
            votes[_COURT] += 2
        for group in _traits(self.weather):
            votes[group] = votes.get(group, 0) + 3
        if votes:
            self.style = max(votes, key=lambda g: (votes[g], g == self.style, g))

    def choose_card(
        self,
        names: list[str],
        costs: list[int],
        upgrades: list[bool],
        gold: int,
        level: int,
        *,
        fill: bool = True,
        low_cost_bought=False,
    ) -> int | None:
        """返回可负担的一张牌。已有足够棋子时传 fill=False，只追升级或相关牌。"""
        if level > 0:
            self._level = level
        weather = _rarities(self.weather)
        if not weather and "我的主场" in self.weather:
            weather = {3}
        runes = _clean("".join(self.runes))
        permanent = [r for r in self.runes if "下一个" not in r and "随机" not in r]
        favored = _rarities("".join(permanent))
        if "买一送一" in runes and low_cost_bought:
            # 戏注描述本身也会被颜色匹配，当前回合已触发时去掉它再算。
            favored = _rarities("".join(r for r in permanent if "买一送一" not in r))
        elif "买一送一" in runes:
            favored.update((1, 2))
        matches = _traits(runes) | _traits(self.weather)
        ranked = []
        for i, (raw, cost) in enumerate(zip(names, costs)):
            name = _clean(raw)
            if not 0 < cost <= gold or not re.search(r"[\u4e00-\u9fff]", name):
                continue
            if name in ("已售", "售罄", "已售罄", "刷新", "购买经验", "角色名录"):
                continue
            groups = _card_traits(name, cost)
            court = _COURT in groups
            upgrade = i < len(upgrades) and upgrades[i]
            affinity = sum(max(5, 16 - 3 * rank) for rank, group in enumerate(self._board) if group in groups)
            if self.style in groups:
                affinity += 22
            if matches & groups:
                affinity += 24
            if cost in weather:
                affinity += 26
            if cost in favored:
                affinity += 16
            if self._bonus_purple and cost == 4:
                affinity += 68
            if self.daily:
                # 先凑 2 男宿和 3 女生，成型前不能被过渡牌的升阶箭头带偏。
                if court:
                    affinity += 112
                    if not upgrade:
                        affinity += 62 if self.forming else 25
                        for branch, needed in COURT_TARGET.items():
                            if _COURT + "-" + branch in groups and self.dorms.get(branch, 0) < needed:
                                affinity += 85
                    if name.startswith(CORE):
                        affinity += 38
                    if name.startswith(("千劫", "干劫", "科斯魔")) and self.court_count < 5:
                        affinity += 18
                elif not fill and self.forming:
                    continue
                elif not fill and not upgrade and not (cost >= 4 or "护卫" in groups):
                    continue
                elif fill and "护卫" in groups:
                    affinity += 19
            late = self._level >= 6
            if not (fill or upgrade or affinity or (late and cost == 5)):
                continue
            # 开局用便宜棋子填满首发；高等级才提高高费棋子的优先级。
            quality = cost * (9 if late else 3 if self._level >= 5 else -2)
            # 后期一费候补也有上箭头，不能让它挤掉同羁绊的紫卡和金卡。
            promotion = 24 if late and cost < 3 else 80
            if self.daily and not court:
                promotion = 8 if self.court_count < 5 else 20
            ranked.append((promotion * int(upgrade) + affinity + quality, -i))
        return -max(ranked)[1] if ranked else None

    def _rune_score(self, text):
        groups = _traits(text)
        score = 0
        if self.daily:
            if any(label in text for label in ("黄金庭院", "男生宿舍", "女生部落")):
                score += 85
            if self._level <= 4 and ("童年的纸飞机" in text or "买一送一" in text):
                score += 33
            if "齐心协力" in text or "超频组件" in text:
                score += 30
            if "识从天降" in text or "随机S级灰色" in text:
                score += 46 if self._level <= 4 else 8
        if groups:
            if self.style in groups:
                score += 90
            elif groups.intersection(self._board):
                score += 65
            else:
                score -= 38
        if _SHUFFLE.search(text):
            # 已经稳定连胜时，保留原阵容。开局失利才考虑全员换牌。
            return 62 if 4 <= self._round <= 6 and self._wins <= 1 else -50
        if "支援" in text and "下一个紫色" in text:
            score += 58 if self._level >= 4 else 30
        elif "赤鸢外包" in text or "随机A级紫色" in text:
            score += 54 if self._level <= 4 else 27
        elif "童年的纸飞机" in text:
            score += 52 if self._level <= 4 else 18
        elif "压岁钱" in text:
            score += 75 if self._level <= 3 else 38
        elif "成长基金" in text:
            score += 82 if 4 <= self._level < 7 else 30
        elif "买一送一" in text:
            score += 64 if self._level <= 3 else 30
        else:
            if any(x in text for x in ("所有棋子", "全体", "全队", "我方所有")):
                score += 32
            if any(x in text for x in ("攻击力提高", "伤害提高", "额外伤害", "暴击", "冷却缩短")):
                score += 23
            if any(x in text for x in ("生命值提高", "护盾", "减伤", "吸血", "恢复生命")):
                score += 15
            if any(x in text for x in ("金币", "免费刷新", "经验", "升阶", "晋升", "复制")):
                score += 22 if self._level <= 4 else 10
        if _rarities(text) & _rarities(self.weather):
            score += 18
        if "皆大欢喜" in self.weather:
            if "攻击力最高" in text:
                score -= 15
            if any(x in text for x in ("全队", "所有棋子", "全体")):
                score += 12
        return score

    def _rank_runes(self, options):
        ranked = []
        for i, option in enumerate(options):
            text = _clean(option)
            if not re.search(r"[\u4e00-\u9fff]", text):
                continue
            # 清场换金币会连同已升阶的主力一并卖掉。禁选项不参与经济收益评分。
            if _LIQUIDATE.search(text) or (self.daily and _SHUFFLE.search(text)):
                continue
            ranked.append((self._rune_score(text), -i))
        return ranked

    def refresh_rune(self, options: list[str]) -> int | None:
        """每日模式全是低收益选项时，先刷掉清场或不相关的那一张。"""
        ranked = self._rank_runes(options)
        if not options or (ranked and (not self.daily or max(ranked)[0] >= 50)):
            return None
        safe = {-i for score, i in ranked}
        for i in range(len(options)):
            if i not in safe:
                return i
        return -min(ranked)[1]

    def choose_rune(self, options: list[str]) -> int | None:
        """每个选项可传标题或标题连同效果；保留原文，供后续选牌和日志使用。"""
        ranked = self._rank_runes(options)
        if not ranked:
            return None
        index = -max(ranked)[1]
        if options[index] not in self.runes:
            self.runes.append(options[index])
            if "下一个紫色" in _clean(options[index]):
                self._bonus_purple = True
            self._update_style()
        return index

    def target_order(self, item: str) -> str:
        """指定适用范围高于属性推断；攻击和技能道具默认交给主力。"""
        text = re.sub(r"(敌方|对方|敌人)(?:的)?(前排|后排)", "", _clean(item))
        if any(word in text for word in ("候补", "备战席", "备选区", "替补")):
            return "bench"
        if "后排" in text:
            return "back"
        if "前排" in text:
            return "front"
        # 神来之笔按攻击力回复，吃攻击加成，应给主力而非机械地分给护卫。
        if "神来之笔" in text or "攻击力的生命值" in text:
            return "carry"
        if any(
            word in text
            for word in (
                "护卫",
                "护盾",
                "护甲",
                "防御",
                "格挡",
                "减伤",
                "生命上限",
                "生命值上限",
                "承受伤害",
                "受到伤害",
                "复活",
            )
        ):
            return "front"
        if any(word in text for word in ("枪手", "辅助", "治疗", "远程")):
            return "back"
        return "carry"
