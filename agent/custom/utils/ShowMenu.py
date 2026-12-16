"""「特别演出大作战」桌面端菜单。仅根据当前 1280×720 画面的 OCR 决策。"""

import re
from unicodedata import normalize

_TITLE = "特别演出大作战"
_COUNTER = re.compile(r"(?:今日上限:?)?([0-9]{1,3})/200")
_SCORE = re.compile(r"[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+")


def _text_boxes(rows):
    for item in rows:
        text = normalize("NFKC", item.get("text") or "").replace("別", "别")
        box = item.get("box")
        if not text or not box or len(box) != 4:
            continue
        x, y, w, h = box
        if w > 0 and h > 0:
            yield "".join(text.split()), (int(x + w / 2), int(y + h / 2)), (x, x + w)


def _labels(rows):
    for text, center, _ in _text_boxes(rows):
        yield text, center


def _area(labels, left, top, right, bottom):
    return [(text, (x, y)) for text, (x, y) in labels if left <= x <= right and top <= y <= bottom]


def _button(labels, title):
    points = [point for text, point in labels if text == title]
    return points[0] if len(points) == 1 else None


def _count(labels):
    # 活动页另有任务奖励 ×200、剧务处 4/6、演出安排 19/19，均不表示今日上限。
    counts = {int(match[1]) for text, _ in labels if (match := _COUNTER.fullmatch(text))}
    if len(counts) == 1:
        value = counts.pop()
        if value <= 200:
            return value
    return None


def _covered(labels):
    return any(
        text in {"DIALOG", "提示", "确定", "取消", "确认"}
        or text.startswith(("段位积分获取", "段位与积分对应关系", "胜利判定说明", "额外挑战说明"))
        for text, _ in labels
    )


def _duel_footer(labels):
    # 「幕布之后 → 高难竞演」与夺幕同台共用相同的底栏和今日上限。
    if any(text in {"常规彩排", "高难竞演", "难度"} or "随机天气数量" in text for text, _ in labels):
        return False
    return _button(_area(labels, 745, 625, 990, 710), "对战记录") is not None


def current_score(rows) -> int | None:
    """读取夺幕同台大厅的当前积分。缺少标签或读数冲突时返回 None，零分有效。"""
    boxes = list(_text_boxes(rows))
    labels = [(text, center) for text, center, _ in boxes]
    if (
        _covered(labels)
        or not _duel_footer(labels)
        or not _button(_area(labels, 550, 155, 730, 227), "夺幕同台")
    ):
        return None

    # 从左到右依次为段位徽章、当前积分、最高积分。OCR 可能把两项合在一行。
    line = [(text, x, y, span) for text, (x, y), span in boxes if 565 <= y <= 602]
    anchors = [y for text, x, y, _ in line if 145 <= x <= 380 and text.startswith("当前积分")]
    if not anchors:
        return None
    scores = set()
    spans = []
    for text, x, y, span in line:
        text, joined, _ = text.partition("最高积分")
        if 145 <= x <= 380 and text.startswith("当前积分"):
            text = text.removeprefix("当前积分")
        elif not any(abs(y - ay) <= 12 for ay in anchors):
            continue
        elif joined and text:
            # 「当前积分」单独成框时，「数值最高积分…」的框中心偏右，按数值左边缘定位。
            # 光点也可能单独粘在右侧「最高积分」前，不能因此丢弃左侧清晰的当前值。
            if span[0] > 265 and text in (".", "·", "。"):
                continue
            if not 220 <= span[0] <= 265:
                return None
        elif not 228 <= x <= 335:
            continue
        value = text.lstrip(":.·。")
        # 大厅背景的光点有时会被读成两栏之间的点。只容许紧邻最高积分标签的单个分隔点。
        if joined and value.endswith((".", "·", "。")):
            value = value[:-1]
        if not value:
            continue
        if not _SCORE.fullmatch(value):
            return None
        scores.add(int(value.replace(",", "")))
        spans.append(span)
    if len(scores) != 1:
        return None
    # 同值多框只有在位置也重合时才算重复识别，不能把左右两个「44」当成一个「44」。
    overlap = min(right for _, right in spans) - max(left for left, _ in spans)
    if overlap * 2 < min(right - left for left, right in spans):
        return None
    return scores.pop()


def event_hub(screen, frame=None):
    """舰桥活动列表。每日 6 胜、总计 12 次、对战券上限是三个不同计数。"""
    if not screen.hit("主菜单", 150, 8, 320, 64) or screen.hit("^(DIALOG|确定|取消|确认|提示|获得奖励)$"):
        return None
    menu = screen.region(60, 87, 224, 704)
    title = None
    for text, x, y in menu:
        if text.replace("別", "别") == _TITLE:
            title = x, y
        if text.replace("別", "别") == "特别演出" and any(
            line == "大作战" and abs(xx - x) < 60 and 5 < yy - y < 53 for line, xx, yy in menu
        ):
            title = x, y
    if not title:
        return None
    selected = screen.hit("好戏开场", 55, 90, 225, 705)
    if not selected:
        return "select", title
    daily = screen.hit("^每日胜场$", 285, 92, 759, 647)
    if not daily:
        # 领奖后该行会移到「压轴好戏」后面。仅进本活动查额度，不能点其他任务的前往。
        entry = screen.hit("^前往活动$", 1022, 194, 1254, 329)
        if entry and screen.hit("演起来了|久经舞台|场场爆满|幕布之后|夺幕同台|已领取", 281, 336, 1268, 710):
            return "quota", entry
        return "inspect", None
    y = daily[1]
    band = screen.read(281, y - 16, 1006, y + 112)
    if "夺幕同台" not in band and "高难竞演" not in band:
        return "inspect", None
    claimed = screen.hit("^已(领取|完成)$", 1030, y, 1268, y + 114)
    reward = screen.hit("^(领取|领[取奖]奖励|可领取)$", 1030, y, 1268, y + 114)
    counter = screen.read(407, y + 61, 684, y + 111)
    progress = re.fullmatch(r"([0-6])/6", counter)
    total = screen.read(600, y - 15, 854, y + 18).strip("·.")
    if claimed or (re.fullmatch(r"(?:总计完成次数:?)?12/12", total) and not reward):
        return "claimed", None
    if reward and (not counter or counter == "6/6"):
        return "reward", reward
    go = screen.hit("^前往$", 1030, y, 1268, y + 114)
    # 进度字在青色填充条上，有时整块漏识。仅当全名、目标与行内「前往」都匹配，
    # 且填充长度符合 1–5 胜时补判。不能用来点击领取或推断已完成。
    if go and not counter and frame is not None and "6场次胜利" in band:
        bar = frame[y + 79 : y + 102, 299:909]
        b, g, r = bar.transpose(2, 0, 1)
        filled = ((b > 175) & (g > 124) & (r < 95)).any(axis=0)
        if filled[:45].sum() > 35 and 74 <= filled.sum() <= 530 and not filled[-48:].any():
            return "go", go
    if go and progress and progress[1] != "6":
        return "go", go
    return "inspect", None


def decide_menu(rows, *, tab_tried=False, require_wins=False):
    """返回 (tab/event/duel/start/continue, 点击位置)、('done', None) 或 None。"""
    labels = list(_labels(rows))
    if _covered(labels):
        return None

    duel = _button(_area(labels, 390, 413, 555, 460), "夺幕同台")
    if (duel and _button(labels, _TITLE)) or any(
        text in {"演出安排", "幕布之后", "剧务处", "表演指南"} for text, _ in labels
    ):
        if not duel:
            return None
        if not require_wins and _count(_area(labels, 370, 376, 515, 412)) == 200:
            return "done", None
        return "duel", duel

    # 推荐轮播中也有同名大图，优先切到固定的「活动」列表，再按名称点卡片。
    tabs = _area(labels, 285, 75, 995, 133)
    tab = _button(tabs, "活动")
    title = _button(_area(labels, 0, 150, 1280, 700), _TITLE)
    in_sortie = any(text in {"推荐", "出击", "挑战"} for text, _ in tabs)
    if tab and not tab_tried and (in_sortie or title):
        return "tab", tab
    if title and (tab_tried or in_sortie):
        return "event", title

    if not _duel_footer(labels):
        return None
    quota = _area(labels, 1020, 555, 1280, 616)
    count = _count(quota)
    # 舞台加载时按钮先出现，必须等当天上限数字和文字都显示再确认开战。
    if count is None or not any(text.startswith("今日上限") for text, _ in quota):
        return None
    if count == 200 and not require_wins:
        return "done", None
    buttons = [
        (text, point)
        for text, point in _area(labels, 1000, 625, 1280, 710)
        if text in {"开始对战", "继续对战"}
    ]
    if len(buttons) == 1:
        title, point = buttons[0]
        return ("start" if title == "开始对战" else "continue"), point
    return None
