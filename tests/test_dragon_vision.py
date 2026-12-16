"""用实测位置、颜色和简化图形回放魔龙纯键盘 HUD。"""
import unittest

import numpy as np

from agent.custom.utils.CoralieDragonVision import DragonHud, read_dragon_hud


def display(flames):
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    frame[638:641, 532:678] = (66, 55, 183)
    for index, x in enumerate((552, 605, 658)):
        frame[644:653, x-19:x+19] = (46, 67, 220) if index < flames else (138, 138, 138)
    return frame


def orange_ring(frame):
    y, x = np.ogrid[-36:37, -36:37]
    radius = np.hypot(x, y)
    button = frame[518:591, 1170:1243]
    button[(radius >= 30) & (radius < 33)] = (112, 178, 242)
    button[(radius >= 33) & (radius < 35)] = 245


class DragonVisionTests(unittest.TestCase):
    def test_ultimate_requires_all_three_blades_and_a_bright_icon(self):
        for count in range(4):
            with self.subTest(count=count):
                image = display(count)
                orange_ring(image)
                self.assertEqual(read_dragon_hud(image), DragonHud(count, False, False, False))
                image[549:561, 1201:1213] = 240
                self.assertEqual(read_dragon_hud(image), DragonHud(count, count == 3, False, False))

    def test_hold_continues_as_each_flame_burns_out(self):
        for remaining in (3, 2, 1, 0):
            image = display(remaining)
            if remaining:
                image[645:652, 538:566] = (138, 180, 254)
            image[559:581, 1153:1199] = 250
            image[562:578, 1158:1194:2] = (245, 190, 42)
            self.assertFalse(read_dragon_hud(image).hold)
            image[600:620, 1137:1161] = 245
            self.assertEqual(read_dragon_hud(image), DragonHud(remaining, False, True, False))

    def test_weapon_slashes_and_claw_are_distinct_from_refresh_and_cooldown(self):
        for tip in (1094, 1096):
            image = display(1)
            image[580:592, tip:tip+3] = 245
            image[585:591, 1115:1128] = 245
            image[594:601, 1122:1127] = 245
            self.assertTrue(read_dragon_hud(image).weapon)
            image[566:572, 1128:1138] = 245
            self.assertFalse(read_dragon_hud(image).weapon)
            image[550:610, 1090:1150] //= 2
            self.assertFalse(read_dragon_hud(image).weapon)

    def test_covered_or_inconsistent_slots_are_unknown(self):
        gap = display(3)
        gap[644:653, 586:624] = 138
        flash = display(3)
        flash[644:653, 532:678] = (179, 215, 254)
        for frame in (None, display(1)[:640], gap, flash, np.zeros_like(gap),
                      np.full_like(gap, 255), np.full_like(gap, (46, 67, 220))):
            self.assertEqual(read_dragon_hud(frame), DragonHud(None, False, False, False))
