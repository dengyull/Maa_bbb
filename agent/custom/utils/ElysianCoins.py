"""深层序列页的本周掉落。Maa OCR 的框坐标相对完整的 1280×720 画面。"""
import re

from .ElysianFocus import retry_foreground_click, win32_hwnd


# 两种布局中标签分别从 x≈842 和 x≈1060 开始，顶栏余额在这条区域上方。
_DROPS_ROI = (815, 59, 445, 51)
_CHARS = str.maketrans("週：／０１２３４５６７８９", "周:/0123456789")
_DROPS = re.compile(r"本周掉落:?(0|[1-9][0-9]{0,4})/([1-9][0-9]{3,4})")
_LIMIT_ROI = (323, 86, 564, 492)
_LIMIT_CHARS = str.maketrans("獲鏽銹蝕過戰鬥數時間週：／０１２３４５６７８９", "获锈锈蚀过战斗数时间周:/0123456789")
_AMOUNT = re.compile(r"已通过战斗获取的数量:?(0|[1-9]\d{0,4})/([1-9]\d{3,4})(【MAX】|\[MAX\]|MAX)?")


def weekly_drops(rows) -> tuple[int, int] | None:
    """只认完整标签及同一行的已掉落数/上限。缺字或数字冲突时不估算余量。"""
    left, top, width, height = _DROPS_ROI
    parts = []
    for row in rows:
        x, y, w, h = row["box"]
        if not (left <= x < x + w <= left + width and top <= y < y + h <= top + height):
            continue
        text = re.sub(r"\s+", "", row["text"].translate(_CHARS))
        if text:
            parts.append((x, x + w, y + h / 2, text))

    labels = [cy for _, _, cy, text in parts if text.startswith("本")]
    if len(labels) != 1:
        return None
    line = []
    previous_right = None
    for x, right, cy, text in sorted(parts):
        if abs(cy - labels[0]) > 8:
            if "/" in text or "掉落" in text:
                return None
            continue
        # 实测标签和比值框会重叠 1 像素。大幅重叠或远隔的数字不能拼接。
        if previous_right is not None and not -6 <= x - previous_right <= 22:
            return None
        line.append(text)
        previous_right = right

    # 1000 为常规上限，活动上限可能更高。拒绝 9/9、000/1000 等残缺读数。
    match = _DROPS.fullmatch("".join(line))
    if not match:
        return None
    current, limit = map(int, match.groups())
    return (current, limit) if current <= limit else None


def _line(rows, y):
    parts = sorted((r["box"][0], r["text"]) for r in rows
                   if abs(r["box"][1] + r["box"][3] / 2 - y) <= 10)
    return re.sub(r"\s+", "", "".join(text for _, text in parts).translate(_LIMIT_CHARS))


def limit_drops(rows) -> tuple[int, int] | None:
    """只取道具获取上限中锈蚀之徽一项，防止把相邻的抉择之石算作周掉落。"""
    if _line(rows, 112) != "道具获取上限":
        return None
    labels = []
    for row in rows:
        x, y, _, h = row["box"]
        if (345 <= x <= 385 and 140 <= y <= 490
                and re.sub(r"\s+", "", row["text"].translate(_LIMIT_CHARS)) == "锈蚀之徽"):
            labels.append(y + h / 2)
    if len(labels) != 1:
        return None
    center = labels[0]
    match = _AMOUNT.fullmatch(_line(rows, center + 32))
    if not match or not re.fullmatch(r"获取上限重置时间:?每周一0?4:00", _line(rows, center + 58)):
        return None
    current, limit = map(int, match.group(1, 2))
    if current > limit or (match[3] and current != limit):
        return None
    return current, limit


def _badge(ui):
    # 深层页底部的开始按钮在遮罩下也可能被 OCR 识别，同时检查亮度。
    rows = ui.read(check_effects=True)
    frame = ui.frame
    if not any(1060 <= r["box"][0] <= 1140 and 535 <= r["box"][1] <= 570
               and re.fullmatch(r"[开開]始[战戰][斗鬥]", r["text"].strip()) for r in rows):
        return None
    if not any(610 <= r["box"][0] <= 740 and 535 <= r["box"][1] <= 570
               and re.search(r"[积積]分", r["text"]) for r in rows):
        return None
    if (frame[545:591, 1045:1230, 2] > 185).mean() < .45:
        return None
    # 两种顶栏布局。仅点银色徽章，避开右侧红色「已满」道具。
    for x in (857, 1075):
        icon = frame[13:53, x-20:x+20]
        if (icon.min(axis=2) > 145).mean() > .16:
            return x
    return None


def _close_icon(frame):
    return (getattr(frame, "shape", None) == (720, 1280, 3)
            and (frame[94:124, 1031:1061, 2] > 188).mean() >= .16)


def _inspect_limit(ui):
    x = _badge(ui)
    desktop = bool(win32_hwnd(getattr(ui, "context", None)))
    if x is not None:
        ui.log("顶栏周掉落未稳定显示，打开道具获取上限核对锈蚀之徽")
        ui.tap(x, 34)
    elif not _close_icon(ui.frame):
        return None
    # 从上次中断的详情页恢复时，必须重新读出同一条锈蚀之徽记录。
    previous = result = None
    for attempt in range(4):
        rows = ui.read(list(_LIMIT_ROI))
        current = limit_drops(rows)
        if current is not None and current == previous:
            result = current
            break
        if (desktop and x is not None and attempt == 0 and _line(rows, 112) != "道具获取上限"
                and not _close_icon(ui.frame) and _badge(ui) == x and _badge(ui) == x
                and retry_foreground_click(ui.context, (x, 34))):
            ui.wait(.6)
        previous = current
    # 未确认窗口及右上角金色叉号时不点击，更不能在弹窗下继续开战。
    if (_line(rows, 112) != "道具获取上限" or not _close_icon(ui.frame)
            or (x is None and not result)):
        raise RuntimeError("未确认道具获取上限窗口和关闭按钮")
    ui.tap(1046, 109)
    returned = _badge(ui)
    if returned is None and desktop and result and _close_icon(ui.frame):
        for _ in range(2):
            ui.wait(.2)
            if limit_drops(ui.read(list(_LIMIT_ROI))) != result or not _close_icon(ui.frame):
                break
        else:
            if retry_foreground_click(ui.context, (1046, 109)):
                ui.log("道具获取上限仍未关闭，已复核锈蚀之徽和关闭按钮并前台补按一次")
                ui.wait(.6)
        returned = _badge(ui)
    if returned is None or (x is not None and returned != x):
        raise RuntimeError("关闭道具获取上限后未能确认深层序列")
    return result


def verify_weekly_score(ui, expected):
    """长间隔补跑时，必须在深层页左下角连续两帧读到本周成绩。"""
    matches = 0
    for _ in range(4):
        rows = ui.read([7, 641, 115, 75], check_effects=True)
        items = [(r["text"].strip().translate(_CHARS), r["box"][1]) for r in rows]
        scores = [int(t) for t, y in items if y < 680 and re.fullmatch("[0-9]{1,5}", t)]
        if (any(t == "本周最高分" and y >= 680 for t, y in items)
                and len(scores) == 1 and scores[0] >= expected > 0):
            matches += 1
            if matches == 2:
                ui.log(f"已复核本周最高分，确认已取得 {expected} 分")
                return
        else:
            matches = 0
    raise RuntimeError("本周最高分与已领奖记录不符或未能确认，停止补刷")


def read_weekly_drops(ui) -> tuple[int, int] | None:
    """顶栏提示几秒后消失。先尝试直接读取，缺失时查道具详情，两条路径都须连续一致。"""
    previous = None
    for _ in range(4):
        rows = ui.read(list(_DROPS_ROI), check_effects=True)
        if _close_icon(ui.frame) and (ui.frame[545:591, 1045:1230, 2] > 185).mean() < .45:
            break
        current = weekly_drops(rows)
        if current is not None and current == previous:
            return current
        previous = current
    return _inspect_limit(ui)
