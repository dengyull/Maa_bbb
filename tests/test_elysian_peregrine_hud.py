"""以一客逍游第 8、10、11、12 层的按钮位置、颜色和能量读数构造测试。"""
import unittest

import numpy as np

from agent.custom.utils.ElysianPeregrineHud import PeregrineHud, peregrine_hud


def display(hp=439, sp=480):
    image = np.zeros((720, 1280, 3), dtype=np.uint8)
    image[595:600, 1200:1216] = 65
    image[595:600, 1207:1209] = 166
    image[643:658, 365:449:2] = 240
    image[695:708, 804:846:2] = 165
    image[663:676, 366:846] = 145
    image[663:676, 366:366+hp] = (255, 206, 72) if hp > 150 else (111, 129, 245)
    for x in (524, 685):
        image[663:676, x:x+3] = 145
    image[686:693, 366:366+sp] = (53, 152, 238)
    image[561:605, 1098:1142] = 80  # 武器冷却扇区
    image[660:684, 1098:1116] = 240  # K
    image[639:663, 1194:1216] = 240  # J
    return image


def ultimate(image, *, gray=False, golden_rim=False):
    y, x = np.ogrid[-36:37, -36:37]
    button = image[518:591, 1170:1243]
    color = (121, 180, 242)
    if not gray:
        button[(x*x + y*y <= 35**2) & (x*x + y*y >= 30**2)] = color if golden_rim else 245
        button[x*x + y*y < 24**2] = color
    button[26:46, 26:46] = 245


def sword_slots(stacks):
    image = display()
    image[636:646, 530:685] = (98, 100, 68)
    image[640:643, (566, 604, 642)] = (70, 119, 146)
    for x in (548, 586, 625, 665)[:stacks]:
        image[638:645, x-10:x+10] = (113, 193, 156)
        if stacks == 4:
            image[(636, 645), x-10:x+10] = (147, 218, 223)
    return image


class PeregrineHudTests(unittest.TestCase):
    def test_sword_slots_empty_partial_and_full(self):
        for count in range(5):
            with self.subTest(count=count):
                self.assertEqual(peregrine_hud(sword_slots(count)).sword_stacks, count)
        image = sword_slots(4)
        image[638:645, 655:675] = (101, 180, 152)  # 残血时右端有红色暗角
        self.assertEqual(peregrine_hud(image).sword_stacks, 4)

    def test_sword_gain_text_and_background_showing_through_empty_slots(self):
        image = sword_slots(2)
        image[638:645, 576:591] = (169, 234, 233)
        image[638:645, 615:635] = (155, 167, 57)
        image[638:645, 655:675] = (8, 155, 166)
        self.assertEqual(peregrine_hud(image).sword_stacks, 2)
        image[638:645, 625:635] = (113, 193, 156)
        self.assertIsNone(peregrine_hud(image).sword_stacks)

    def test_sword_branch_requires_all_four_gold_borders_and_contiguous_fill(self):
        glow = sword_slots(0)
        glow[636:646, 530:685] = (113, 193, 156)
        missing_edge = sword_slots(4)
        missing_edge[645, 615:635] = (113, 193, 156)
        gap = sword_slots(3)
        gap[638:645, 576:596] = 120
        for image in (glow, missing_edge, gap, display()):
            self.assertIsNone(peregrine_hud(image).sword_stacks)

    def test_bright_weapon_without_ultimate_at_floor_entry(self):
        image = display(480, 240)
        image[566:600, 1114:1127] = 235
        self.assertEqual(peregrine_hud(image), PeregrineHud(1., .5, False, True, True, attack=True))

    def test_gray_weapon_still_allows_bright_ultimate(self):
        for gold in (False, True):
            image = display(72, 480)
            ultimate(image, golden_rim=gold)
            self.assertEqual(peregrine_hud(image), PeregrineHud(.15, 1., True, True, False, attack=True))
            image[628:676, 1179:1227] = 120
            hud = peregrine_hud(image)
            self.assertFalse(hud.attack)
            self.assertFalse(hud.ultimate)

    def test_white_pattern_without_gold_is_not_a_ready_ultimate(self):
        image = display(336, 360)
        ultimate(image, gray=True)
        self.assertFalse(peregrine_hud(image).ultimate)
        image[518:591, 1170:1243] = 255
        self.assertFalse(peregrine_hud(image).ultimate)

    def test_gold_prompt_cooldown_arc_and_plain_dodge_are_distinct(self):
        image = display()
        button = image[636:709, 1071:1144]
        y, x = np.ogrid[-36:37, -36:37]
        distance = x*x + y*y
        edge = (distance >= 32**2) & (distance < 35**2)
        button[edge] = (181, 211, 231)
        self.assertFalse(peregrine_hud(image).dodge_ready)
        button[(distance > 25**2) & (distance < 30**2)] = (102, 93, 55)
        self.assertTrue(peregrine_hud(image).dodge_ready)
        button[edge & (x > 20)] = (255, 255, 125)
        hud = peregrine_hud(image)
        self.assertTrue(hud.dodge)
        self.assertFalse(hud.dodge_ready)
        button[distance < 24**2] = 100
        self.assertFalse(peregrine_hud(image).dodge)

    def test_bamboo_effect_energy_text_and_bright_floor_do_not_move_bar_ends(self):
        image = display(349, 480)
        image[666:674, 540:551] = (149, 192, 149)
        image[666:674, 576:587] = (188, 176, 102)
        image[666:674, 715:804] = (245, 247, 113)  # 青色光束透过空槽
        image[686:693, 545] = 145
        image[686:693, 588:592] = 145
        image[686:693, 610:622] = 145
        hud = peregrine_hud(image)
        self.assertAlmostEqual(hud.hp, 3323 / 4575, delta=.003)
        self.assertEqual(hud.sp, 1.)
        # 遮挡区内已到条尾时，不能补齐到另一侧。
        image = display(189, 232)
        self.assertEqual(peregrine_hud(image).hp, 189 / 480)
        self.assertEqual(peregrine_hud(image).sp, 232 / 480)

    def test_zero_health_post_battle_and_invalid_frames_are_unknown(self):
        dead = display(0)
        ultimate(dead)
        after = display()
        after[593:604, 1200:1216] = 90  # 战后仍有血条，但没有 I 键帽
        for image in (dead, after, None, dead[:640], dead[:, :, 0],
                      display().astype(float), np.zeros_like(dead), np.full_like(dead, 255)):
            self.assertIsNone(peregrine_hud(image))
