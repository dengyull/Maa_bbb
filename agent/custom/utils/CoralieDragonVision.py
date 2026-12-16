"""逆命魔龙·降临！纯键盘 HUD，使用 Maa 的 1280×720 BGR 截图。"""
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class DragonHud:
    flames: int | None
    ultimate: bool
    hold: bool
    weapon: bool


def _flames(image, hold):
    # 空槽的上沿也是红色，先用两端上沿定位，再只读三段剑身内部。
    for x in (552, 658):
        blue, green, red = image[638:641, x-19:x+19].mean(axis=(0, 1))
        if red - green < 65 or red - blue < 50:
            return None
    # 剑身之间应有深色缺口。长按期间金色火光会盖住缺口。
    if not hold and any(image[646:652, x-3:x+3, 2].mean() > 170 for x in (578, 631)):
        return None
    count = 0
    for index, x in enumerate((552, 605, 658)):
        blue, green, red = image[645:652, x-14:x+14].mean(axis=(0, 1))
        if 110 < green < 160 and abs(green - blue) < 18 and abs(red - green) < 35:
            continue
        lit = red > 185 and red - green > 95 and blue < 100
        # 喷吐时剑身会依次发金光并变灰。退场的整条白光不能计作回满。
        glowing = hold and red > 230 and red - blue > 50 and green - blue > 14
        if index != count or not (lit or glowing):
            return None
        count += 1
    return count


def _hold_prompt(image):
    # 喷吐时放大的必杀键移到右下角。白底蓝字“长按！”和大图标应同时出现。
    blue, green, red = image[559:581, 1153:1199].astype(np.int16).transpose(2, 0, 1)
    cyan = (blue > 185) & (blue - red > 22) & (green - red > 12)
    return (np.count_nonzero(cyan) > 150
            and np.count_nonzero(np.minimum(green, red) >= 215) > 430
            and np.count_nonzero(image[586:636, 1124:1174].min(axis=2) >= 215) > 360)


def _ultimate_ready(image):
    # 灰色冷却图标外也有橙色进度弧，需同时看到白色外圈和中心发亮的龙首。
    button = image[518:591, 1170:1243]
    y, x = np.ogrid[-36:37, -36:37]
    radius = np.hypot(x, y)
    blue, green, red = button[(radius >= 30) & (radius <= 35)].astype(np.int16).T
    orange = (red > 205) & (red - blue > 32) & (green > blue)
    return (np.count_nonzero(orange) > 180
            and np.count_nonzero(np.minimum(blue, red) > 210) > 160
            and np.count_nonzero(button[26:48, 26:48].min(axis=2) >= 215) > 85)


def _weapon_ready(image):
    # U 的普通斜斩和龙爪盛放都有左侧及下方白色爪痕。战后刷新箭头没有左侧爪痕。
    white = image[558:606, 1094:1142].min(axis=2) >= 215
    return (np.count_nonzero(white[22:36, :6]) >= 16
            and np.count_nonzero(white[25:35, 19:38]) >= 35
            and np.count_nonzero(white[35:45, 27:36]) >= 20
            and np.count_nonzero(white[8:20, 30:45]) < 20)


def read_dragon_hud(image) -> DragonHud:
    if not isinstance(image, np.ndarray) or image.shape != (720, 1280, 3):
        return DragonHud(None, False, False, False)
    hold = bool(_hold_prompt(image))
    flames = _flames(image, hold)
    if hold:
        return DragonHud(flames, False, True, False)
    return DragonHud(flames, flames == 3 and bool(_ultimate_ready(image)), False, bool(_weapon_ready(image)))
