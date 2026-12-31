"""位面武器·失序时空的纯键盘战斗界面，输入为 1280×720 BGR 截图。"""
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class HeliaHud:
    hp: float
    sp: float
    ready: bool


# 半径与其他纯键盘角色的 I 按钮相同。每帧只检查圆环和图标内部。
_Y, _X = np.ogrid[-36:37, -36:37]
_R2 = _X * _X + _Y * _Y
_RIM = (_R2 >= 30**2) & (_R2 <= 35**2)
_CENTER = _R2 < 24**2


def bar_length(mask, *, segmented=False):
    # 只读与左端相连的色条。透明空槽里也常常透出橙色爆炸、蓝色特效。
    filled = np.count_nonzero(mask, axis=0) >= 2
    if segmented:
        for gap in (158, 319):
            if filled[gap-1] and filled[gap+3]:
                filled[gap:gap+3] = True
    elif filled[217:224].all() and filled[260:271].all():
        # 能量「+2」会正好盖在条中央。两侧连续点亮时才补齐该处，避免误报半管。
        filled[224:260] = True
    empty = np.flatnonzero(~filled)
    return int(empty[0]) if empty.size else filled.size


def _ready(image):
    # 有些动作期间 I 还亮着，但 U、J 同时变灰，此时不能接必杀。
    if (np.count_nonzero(image[559:606, 1096:1143].min(axis=2) > 210) < 90
            and np.count_nonzero(image[628:675, 1179:1226].min(axis=2) > 210) < 90):
        return False
    button = image[518:591, 1170:1243].astype(np.int16)
    blue, green, red = button.transpose(2, 0, 1)
    white = button.min(axis=2) > 210
    gold = (red > 198) & (red - blue > 32) & (green > blue)
    return (np.count_nonzero(white & _RIM) > 160
            and np.count_nonzero(white & _CENTER) > 110
            and np.count_nonzero(gold & _CENTER) > 550)


def keyboard_bar_masks(image):
    """核对纯键盘键帽与数值区域，返回生命和能量条各三条采样线的颜色掩码。"""
    if (not isinstance(image, np.ndarray) or image.shape != (720, 1280, 3)
            or image.dtype != np.uint8):
        return None
    # I 键帽的竖线须比两侧亮。仅判断暗底会误认黑屏或结算页。
    cap = image[595:600, 1200:1216].mean(axis=(0, 2))
    if cap[6:10].max() < max(cap[1:5].mean(), cap[11:15].mean()) + 40:
        return None
    if (np.count_nonzero(image[643:658, 365:449].min(axis=2) > 180) < 120
            or np.count_nonzero(image[695:708, 804:846].min(axis=2) > 130) < 60):
        return None

    # 生命条常态为蓝色，低血量时整条变红。归零帧仍可能有满能量、亮必杀。
    b, g, r = image[667:672:2, 366:846].astype(np.int16).transpose(2, 0, 1)
    low = (r > 210) & (r - g > 76) & (r - b > 96) & (g >= b - 15)
    normal = (b > 210) & (g > 138) & (b - r > 100) & (g - r > 65)
    # Win32 实测左边框会把第一列混亮（满血可为 BGR 255,235,157）。
    # 仅当边缘仍偏同色且紧邻三列均为实条时补这一列，不跨越空槽或放宽其余位置。
    blue, green, red = b[:, 0], g[:, 0], r[:, 0]
    for mask, edge in (
        (low, (red > 210) & (red - green > 58) & (red - blue > 72) & (green >= blue - 15)),
        (normal, (blue > 210) & (green > 138) & (blue - red > 82) & (green - red > 54)),
    ):
        if (np.count_nonzero(mask[:, 1:4], axis=0) >= 2).all():
            mask[:, 0] |= edge
    health = low if np.count_nonzero(low[:, 0]) >= 2 else normal
    # 强光下橙色能量条会变黄，红蓝差仍明显。
    b, g, r = image[688:691, 366:846].astype(np.int16).transpose(2, 0, 1)
    energy = (r > 210) & (r - b > 125) & (g - b > 48)
    return health, energy


def helia_hud(image) -> HeliaHud | None:
    """读取生命、能量占比和可操作的必杀图标。死亡或未确认界面时返回 None。"""
    bars = keyboard_bar_masks(image)
    if bars is None:
        return None
    health = bar_length(bars[0], segmented=True)
    if health < 3:
        return None
    energy = bar_length(bars[1])
    return HeliaHud(health / 480, energy / 480, energy > 0 and bool(_ready(image)))
