"""从同一帧的文字中心定位舰桥活动列表和「一槌定暴富！」入口。"""
import re


_TITLE = r"一?[槌锤錘]定暴富[!！]?"


def covered(rows):
    return any(text in {"DIALOG", "-DIALOG", "提示", "确定", "确认", "取消", "获得奖励", "活动任务"}
               for text, _, _ in rows)


def route(rows, bridge, returning):
    """返回 (操作, x, y)。弹窗、遮挡和无法唯一确认的按钮均不点击。"""
    if covered(rows):
        return None

    def point(pattern, left, top, right, bottom):
        hits = [(x, y) for text, x, y in rows
                if left <= x <= right and top <= y <= bottom and re.fullmatch(pattern, text)]
        return hits[0] if len(hits) == 1 else None

    menu = point("主[菜選][单單]", 165, 10, 305, 60)
    if bridge:
        # 舰桥轮播也会出现同名活动，只按左栏「活动」这一行的图标。
        activity = point("活[动動]", 112, 165, 205, 215)
        if not returning and not menu and activity:
            return "打开活动", 96, activity[1]
        return None

    # 从竞拍大厅退出还可能回到出击下的横排活动卡片。
    if (not menu and point("Home", 166, 57, 245, 88)
            and point("活动", 814, 80, 995, 129) and point("挑战", 645, 80, 803, 129)):
        card = point(_TITLE, 65, 331, 1180, 663)
        if returning:
            return "返回舰桥", 203, 40
        if card:
            return "进入一槌定暴富", *card
    tab = point(_TITLE, 55, 86, 225, 698)
    if not menu or not tab:
        return None
    if returning:
        return "返回舰桥", *menu
    # 左栏始终显示标题，其他活动也在同一位置显示「前往活动」。
    if not point(_TITLE, 305, 92, 640, 176):
        return "选择一槌定暴富", *tab
    go = point("前往活[动動]", 1020, 243, 1250, 333)
    if go:
        return "进入一槌定暴富", *go
    return None
