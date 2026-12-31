"""一客逍游的纯键盘战斗界面，输入为 1280×720 BGR 截图。"""
from dataclasses import dataclass

import numpy as np

from .ElysianHeliaHud import bar_length, keyboard_bar_masks


@dataclass(frozen=True)
class PeregrineHud:
    hp: float
    sp: float
    ultimate: bool
    dodge: bool
    weapon: bool
    dodge_ready: bool = False
    attack: bool = False
    sword_stacks: int | None = None


_Y, _X = np.ogrid[-36:37, -36:37]
_R2 = _X * _X + _Y * _Y
_CENTER = _R2 < 24**2
_RIM = (_R2 >= 30**2) & (_R2 <= 35**2)
_K_INNER = (_R2 > 25**2) & (_R2 < 30**2)
_K_EDGE = (_R2 >= 32**2) & (_R2 < 35**2)


def _restore_overlay(mask, left, right):
    # 只有遮挡区两侧连续点亮、区内仍读到部分填充时才跨过飘字和竹叶。
    filled = np.count_nonzero(mask, axis=0) >= 2
    if (filled[left-6:left].all() and filled[right:right+6].all()
            and np.count_nonzero(filled[left:right]) >= (right - left) // 3):
        mask[:, left:right] = True
    mask[:, 1:-1] |= filled[:-2] & filled[2:]


def _ultimate(image):
    # 第 11 层出现过有白色纹样但整圈失去金色的 I。亮环会在白色和金色间变化。
    button = image[518:591, 1170:1243].astype(np.int16)
    b, g, r = button.transpose(2, 0, 1)
    white = button.min(axis=2) > 210
    gold = (r > 198) & (r - b > 32) & (g > b)
    return bool(np.count_nonzero(white & _CENTER) > 200
                and np.count_nonzero(gold & _CENTER) > 600
                and np.count_nonzero((white | gold) & _RIM) > 450)


def _gold_dodge(image):
    # K 的图案亮起仅表示能闪避。额外的提示要求外缘金色、内侧偏蓝，
    # 排除蓝色冷却弧和整片亮黄色的场景特效。
    b, g, r = image[636:709, 1071:1144].astype(np.int16).transpose(2, 0, 1)
    warm = (r > 205) & (g > 180) & (r - b > 10)
    cooldown = (b > 208) & (g > 198) & (b - r > 60)
    return bool(np.count_nonzero(warm & _K_EDGE) > 350
                and np.count_nonzero((b - r >= 18) & _K_INNER) > 350
                and np.count_nonzero(cooldown & _RIM) < 45)


def _lit(image, x, y):
    # 冷却扇区会改变灰底亮度，只读中心白色纹样。大面积白光不能算作可用。
    white = image[y:y+48, x:x+48].min(axis=2) > 195
    return bool(155 < np.count_nonzero(white) < 850)


def _sword_stacks(image):
    # 四节竹槽的内部各取 7×20。空槽半透明，青色地面、黄色爆炸都可能从下方透出。
    slots = np.stack([image[636:646, x-10:x+10] for x in (548, 586, 625, 665)])
    b, g, r = slots.astype(np.int16).transpose(3, 0, 1, 2)
    green = (g > 155) & (g - r > 7) & (r - b > 18) & (g - b > 50)
    counts = np.count_nonzero(green[:, 2:9], axis=(1, 2))
    if np.all(counts >= 105):
        # 满剑势时每格上下两边都发金光。整片绿光或仅有三格金边不能触发分支。
        gold = (g > 180) & (r > 190) & (r - b > 43) & (g - b > 36)
        edges = np.count_nonzero(gold[:, (0, 9)], axis=2)
        if np.all(edges >= 12) and np.all(r[:, 2:9].mean(axis=(1, 2)) < 180):
            return 4
        return None

    # 未满时至少应看见一处竹节。没有槽位的界面不能报成零层。
    blue, green, red = image[640:643, (566, 604, 642)].astype(np.int16).transpose(2, 0, 1)
    joint = ((blue > 32) & (blue < 113) & (green > 71) & (green < 155)
             & (red - blue >= 22) & (green - blue > 22))
    if not np.any(np.count_nonzero(joint, axis=0) >= 2):
        return None
    # 入槽时的白色字样会遮住大半填充，只用于判断部分积攒。槽位必须从左连续。
    flash = (r > 195) & (g > 200) & (g - b > 18)
    lit = (counts >= 105) | ((counts >= 25) & (np.count_nonzero(flash[:, 2:9], axis=(1, 2)) >= 80))
    n = int(np.count_nonzero(lit))
    if n == 4 or not lit[:n].all() or np.any(counts[n:] > 6):
        return None
    return n


def peregrine_hud(image) -> PeregrineHud | None:
    bars = keyboard_bar_masks(image)
    if bars is None:
        return None
    health, energy = bars
    # 战场青色光束可透过空槽，后半段的蓝色实条应当比绿色更亮。
    tail = image[667:672:2, 598:846]
    health[:, 232:] &= (tail[:, :, 0] > tail[:, :, 1]) | (tail[:, :, 2] > 210)
    _restore_overlay(health, 155, 225)
    hp = bar_length(health, segmented=True)
    if hp < 3:
        return None
    _restore_overlay(energy, 220, 260)
    sp = bar_length(energy)
    weapon = _lit(image, 1096, 559)
    dodge = _lit(image, 1084, 648)
    attack = _lit(image, 1179, 628)
    # U 冷却时仍可用 I。J、U 同时锁定期间不尝试接必杀。
    ultimate = sp > 0 and (weapon or attack) and _ultimate(image)
    return PeregrineHud(hp / 480, sp / 480, ultimate, dodge, weapon,
                        dodge_ready=dodge and _gold_dodge(image), attack=attack,
                        sword_stacks=_sword_stacks(image))
