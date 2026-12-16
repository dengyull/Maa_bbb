"""特别演出大作战，输入为 1280×720 的 BGR 截图。仅识别棋盘，不操作游戏。"""

import numpy as np

_ROWS = (258, 444)
SHOP_X = (376, 564, 752, 940, 1128)


def _valid(frame):
    return getattr(frame, "shape", ()) == (720, 1280, 3)


def _lit(frame, x, y, radius, *, allow_red=False):
    b, g, r = (
        frame[y - radius : y + radius + 1, x - radius : x + radius + 1].astype(np.int16).transpose(2, 0, 1)
    )
    green = (g > 170) & (g - r > 110) & (g - b > 27)
    red = (r > 205) & (r - b > 85) & (r - g > 85)
    return bool(green.mean() > 0.48 or (allow_red and red.mean() > 0.48))


def _kind(frame, x, y, width):
    # 上下两灯标示适用排。站反时亮灯从绿变红，仍要识别它应去的排。
    scale = width / 102
    lamp_x = x + round(34 * scale)
    radius = round(3 * scale)
    front = _lit(frame, lamp_x, y + round(6 * scale), radius, allow_red=y in _ROWS)
    back = _lit(frame, lamp_x, y + round(19 * scale), radius, allow_red=y in _ROWS)
    return ("empty", "front", "back", "both")[int(front) + 2 * int(back)]


def _columns(frame):
    """沿两排共同的竖边找出列间的窄亮缝。每列宽度由实测边界求出。"""
    # 同时检查红、绿分量，否则高亮绿卡的边缘可能被误认为底色。
    strips = np.vstack([frame[y - 43 : y + 43, 268:1012, 1:].min(axis=2) for y in _ROWS])
    edges = np.flatnonzero((strips < 225).mean(axis=0) > 0.69)
    if not edges.size:
        return []

    # 空格只有两条细边，中间是宽亮区。卡面内部的花纹则在两排投影上较暗。
    gaps = [
        (a, b) for a, b in zip(edges, edges[1:]) if 8 <= b - a <= 36 and strips[:, a + 2 : b - 1].mean() > 230
    ]
    starts = [edges[0]] + [b for _, b in gaps]
    stops = [a for a, _ in gaps] + [edges[-1]]
    widths = np.subtract(stops, starts) + 1
    if not gaps or widths.min() < 48 or widths.max() > 110 or np.ptp(widths) > 7:
        return []
    centers = [268 + int(a + b + 2) // 2 for a, b in zip(starts, stops)]
    if abs(centers[0] + centers[-1] - 1280) > 4 or np.ptp(np.diff(centers)) > 5:
        return []
    return [(x, int(w)) for x, w in zip(centers, widths)]


def board_slots(frame) -> list[tuple[int, int, str]]:
    """先前排再后排，各按从左到右返回（中心 x, 中心 y, 适用排）。识别不全返回 []。"""
    if not _valid(frame):
        return []
    columns = _columns(frame)
    slots = []
    for y in _ROWS:
        for x, width in columns:
            kind = _kind(frame, x, y, width)
            if kind == "empty":
                # 空格为浅色底。遮挡、过渡或灯未识别时，不把可能有棋子的格子当作落点。
                radius = width // 3
                if frame[y - radius : y + radius, x - radius : x + radius, 1:].min(axis=2).mean() < 215:
                    return []
            slots.append((x, y, kind))
    return slots


def bench_slots(frame) -> list[tuple[int, int, str]]:
    """底部六个候补格，商店打开时也可见。"""
    if not _valid(frame):
        return []
    return [(x, 633, _kind(frame, x, 633, 102)) for x in range(330, 951, 124)]


def enabled_slots(frame, candidates):
    """道具选择浮层会压暗不可选棋子。只认原有棋子位置上仍然高亮的指示灯。"""
    return [
        c
        for c in candidates
        if c[2] != "empty" and any(_lit(frame, c[0] + 34, c[1] + dy, 2) for dy in (6, 19))
    ]


# 黄金庭院的第一枚羁绊徽章。用 36 个块的平均亮度识别，空格和其他羁绊不加分。
_COURT_LUMA = np.array(
    [
        [123, 37, 38, 50, 136, 72],
        [122, 37, 73, 42, 176, 93],
        [77, 99, 201, 70, 126, 99],
        [94, 32, 87, 42, 158, 122],
        [130, 38, 36, 61, 176, 109],
        [96, 37, 36, 40, 168, 228],
    ]
)


_DORM_LUMA = np.array(
    [
        [
            86,
            132,
            38,
            38,
            74,
            142,
            159,
            83,
            151,
            62,
            51,
            161,
            153,
            39,
            89,
            117,
            224,
            166,
            164,
            60,
            192,
            183,
            69,
            145,
            112,
            142,
            81,
            36,
            36,
            188,
            172,
            45,
            39,
            38,
            43,
            209,
        ],
        [
            118,
            98,
            37,
            39,
            100,
            117,
            150,
            118,
            43,
            42,
            104,
            154,
            142,
            253,
            165,
            160,
            253,
            145,
            168,
            88,
            140,
            149,
            99,
            164,
            213,
            116,
            186,
            175,
            121,
            217,
            238,
            72,
            84,
            82,
            74,
            237,
        ],
    ]
).reshape(2, 6, 6)


def is_court(frame, slot):
    x, y, kind = slot
    if kind == "empty" or not _valid(frame):
        return False
    badge = frame[y + 37 : y + 55, x - 39 : x - 21]
    if badge.shape != (18, 18, 3):
        return False
    cells = badge.reshape(6, 3, 6, 3, 3).mean(axis=(1, 3, 4))
    return bool(np.abs(cells - _COURT_LUMA).mean() < 20)


def court_branch(frame, slot):
    """先验证庭院标记，再读第二个徽章。无法分辨分支时仍保留庭院加分。"""
    if not is_court(frame, slot):
        return ""
    x, y, _ = slot
    cells = frame[y + 37 : y + 55, x - 9 : x + 9].reshape(6, 3, 6, 3, 3).mean(axis=(1, 3, 4))
    scores = np.abs(_DORM_LUMA - cells).mean(axis=(1, 2))
    if scores.min() < 20:
        return ("男生宿舍", "女生部落")[int(scores.argmin())]
    return "黄金庭院"


def _shop_role(frame, x):
    # 底部深色羁绊栏和右侧至少一盏绿灯同时存在，避免把空卡背或棋盘当作商品。
    if (frame[315:350, x - 58 : x + 58, 1] < 152).mean() <= 0.38:
        return None
    front = _lit(frame, x + 54, 266, 2)
    back = _lit(frame, x + 54, 277, 2)
    return (None, "front", "back", "both")[int(front) + 2 * int(back)]


def shop_roles(frame) -> list[str | None]:
    """商店从左到右五个位置的适用排。售罄或未读出位置灯时保留空位。"""
    if not _valid(frame):
        return [None] * len(SHOP_X)
    return [_shop_role(frame, x) for x in SHOP_X]


def _up_arrow(frame, x):
    # 升阶箭头在卡外上下浮动，避开卡内左上角的评级徽章。
    b, g, r = frame[152:201, x - 86 : x - 64].transpose(2, 0, 1)
    orange = (r > 218) & (g > 115) & (g < 203) & (b < 78)
    return bool(np.count_nonzero(orange) > 32)


def shop_cards(frame) -> list[tuple[bool, bool]]:
    """从左到右五件商品的（是否有货，是否标有升阶箭头）。"""
    if not _valid(frame):
        return []
    return [(True, _up_arrow(frame, x)) if _shop_role(frame, x) else (False, False) for x in SHOP_X]


def _cost(frame, x):
    if not _shop_role(frame, x):
        return 0
    # 取左边框中段，避开头像、徽章和两盏位置灯。
    b, g, r = np.median(frame[214:283, x - 67 : x - 61], axis=(0, 1))
    if max(b, g, r) - min(b, g, r) < 32:
        return 1  # 灰
    if g > b and g > r:
        return 2  # 绿
    if b > r and g > r:
        return 3  # 蓝
    if b > g:
        return 4  # 紫
    return 5  # 金


def card_costs(frame) -> list[int]:
    """商店五个位置的基础卡价，空位为 0。"""
    if not _valid(frame):
        return []
    return [_cost(frame, x) for x in SHOP_X]
