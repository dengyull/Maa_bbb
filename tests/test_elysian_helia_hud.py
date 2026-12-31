"""用实测位置、颜色和数字重建白矢的纯键盘 HUD，不需要本机游戏截图。"""
import unittest

import numpy as np

from agent.custom.utils.ElysianHeliaHud import HeliaHud, helia_hud


def display(hp=64, sp=480, *, normal=False, ready=True):
    image = np.zeros((720, 1280, 3), dtype=np.uint8)
    image[595:600, 1200:1216] = 90
    image[595:600, 1207:1209] = 170
    image[643:658, 365:449:2] = 240
    image[695:708, 804:846:2] = 165
    image[663:676, 366:846] = 145
    image[663:676, 366:366+hp] = (255, 206, 72) if normal else (111, 129, 245)
    for x in (524, 685):
        image[663:676, x:x+3] = 145
    image[686:693, 366:846] = (66, 70, 106)
    image[686:693, 366:366+sp] = (53, 152, 238)
    image[571:591, 1100:1115] = 240
    y, x = np.ogrid[-36:37, -36:37]
    button = image[518:591, 1170:1243]
    if ready:
        button[(x*x + y*y <= 35**2) & (x*x + y*y >= 31**2)] = 240
        button[x*x + y*y < 24**2] = (132, 179, 234)
        button[26:46, 30:43] = 245
    else:
        button[x*x + y*y <= 35**2] = 132
    return image


class HeliaHudTests(unittest.TestCase):
    def test_low_health_and_bright_floor(self):
        # 同一层三个时点。残血时场景透过空槽，整段可能看起来像红色血条。
        flash = display(17)
        flash[665:674, 601:686] = (80, 123, 251)
        flash[686:693, 366:846] = (89, 248, 252)
        for image, hp, sp, ready in (
            (display(138, 109, ready=False), 1323, 54, False),
            (display(64), 612, 237, True),
            (flash, 156, 237, True),
        ):
            with self.subTest(hp=hp):
                hud = helia_hud(image)
                self.assertAlmostEqual(hud.hp, hp / 4575, delta=.003)
                self.assertAlmostEqual(hud.sp, sp / 237, delta=.003)
                self.assertIs(hud.ready, ready)

    def test_energy_tick_overlay_does_not_fake_spending(self):
        for energy in (215, 480):
            image = display(sp=energy)
            image[688:691, 592:598] = (140, 230, 245)
            image[688:691, 608:624] = (160, 210, 230)
            self.assertEqual(helia_hud(image).sp, energy / 480)

    def test_normal_health_crosses_both_dividers(self):
        for hp in (158, 238, 319, 345, 480):
            with self.subTest(hp=hp):
                image = display(hp, 159, normal=True, ready=False)
                self.assertEqual(helia_hud(image), HeliaHud(hp / 480, 159 / 480, False))

    def test_win32_blended_first_column_needs_adjacent_health(self):
        for hp, edge, color in (
            (480, (255, 235, 157), (255, 225, 105)),
            (105, (168, 181, 254), (124, 143, 254)),
            (22, (158, 170, 249), (116, 135, 249)),
        ):
            with self.subTest(hp=hp):
                image = display(hp, normal=hp == 480)
                image[663:676, 366] = edge
                image[663:676, 367:370] = color
                self.assertEqual(helia_hud(image).hp, hp / 480)
                image[663:676, 369] = 145
                self.assertIsNone(helia_hud(image))
                image[663:676, 369] = color
                image[663:676, 366] = 145
                self.assertIsNone(helia_hud(image))

    def test_energy_alone_or_light_effects_do_not_enable_ultimate(self):
        locked = display()
        locked[559:606, 1096:1143] = 80
        white = display()
        white[518:591, 1170:1243] = 255
        no_rim = display()
        no_rim[518:591, 1170:1243] = 90
        no_rim[534:574, 1186:1226] = (132, 179, 234)
        no_rim[544:564, 1200:1213] = 245
        for image in (display(ready=False), display(sp=0), locked, white, no_rim):
            self.assertIs(helia_hud(image).ready, False)

    def test_zero_health_and_unconfirmed_hud_are_not_actionable(self):
        dead = display(hp=0)
        dead[666:673, 648:672] = (110, 127, 241)  # 零血帧背后仍可见红色激光。
        no_key = display()
        no_key[593:604, 1200:1216] = 50
        no_digits = display()
        no_digits[643:658, 365:449] = 0
        for image in (dead, no_key, no_digits, None, dead[:640], dead[:, :, 0],
                      display().astype(float), np.zeros_like(dead), np.full_like(dead, 255)):
            self.assertIsNone(helia_hud(image))
