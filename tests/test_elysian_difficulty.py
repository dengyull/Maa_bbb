"""深层序列难度菜单回放，按实际 OCR 框区分底栏、列表和被裁掉的末行。"""
import unittest
from unittest.mock import Mock, call, patch

import numpy as np

from agent.custom.utils.ElysianDifficulty import DIFFICULTIES, select_difficulty


def footer(value="1.75"):
    return [{"text": f"{DIFFICULTIES[value]}：积分x{value}", "box": [625, 554, 188, 27]},
            {"text": "终尽", "box": [1140, 670, 56, 30]}]


def menu(first, current="1.75"):
    rows = footer(current)
    for i, value in enumerate(tuple(DIFFICULTIES)[first:first+5]):
        box = [610, 266 + i*62, 176, 27] if i < 4 else [612, 514, 176, 18]
        rows.append({"text": f"{DIFFICULTIES[value]}：积分×{value}", "box": box})
    return rows


def playback(*frames):
    ui = Mock(frame=None)
    ui.read.side_effect = frames
    return ui


class DifficultyTests(unittest.TestCase):
    def desktop(self, *frames):
        ui = playback(*frames)
        ui.context.tasker.controller.info = {"type": "win32", "hwnd": 123}
        ui.frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        ui.frame[250:530, 595:845] = 245
        sequence = iter(frames)

        def read(*args, **kwargs):
            rows = next(sequence)
            if len(rows) == 2:
                ui.frame[:] = 40
            return rows

        ui.read.side_effect = read
        return ui

    @patch("agent.custom.utils.ElysianDifficulty.retry_foreground_click", return_value=True)
    def test_highlight_without_selection_requires_second_check_and_closed_footer(self, click):
        page = menu(0, "2.75")
        ui = self.desktop(page, page, page, footer())
        self.assertEqual(select_difficulty(ui, "1.75"), "1.75")
        ui.tap.assert_called_once_with(694, 403)
        click.assert_called_once_with(ui.context, (694, 403))
        click.reset_mock()
        ui = self.desktop(page, page, page, page)
        with self.assertRaisesRegex(RuntimeError, "核对失败"):
            select_difficulty(ui, "1.75")
        click.assert_called_once()

    @patch("agent.custom.utils.ElysianDifficulty.retry_foreground_click")
    def test_no_retry_after_late_selection_menu_movement_or_overlay(self, click):
        page = menu(0, "2.75")
        self.assertEqual(select_difficulty(self.desktop(page, page, footer()), "1.75"), "1.75")
        for after in (menu(1, "2.75"), menu(0, "1.5"), footer("2.75")):
            with self.assertRaisesRegex(RuntimeError, "核对失败"):
                select_difficulty(self.desktop(page, page, after), "1.75")
        ui = self.desktop(page, page)
        ui.frame[:] = 40
        with self.assertRaisesRegex(RuntimeError, "核对失败"):
            select_difficulty(ui, "1.75")
        click.assert_not_called()

    @patch("agent.custom.utils.ElysianDifficulty.retry_foreground_click", return_value=True)
    def test_menu_open_retry_stays_on_footer(self, click):
        start = footer("2.75")
        ui = self.desktop(start, start, start, menu(0, "2.75"), footer())
        ui.frame[:] = 40
        self.assertEqual(select_difficulty(ui, "1.75"), "1.75")
        click.assert_called_once_with(ui.context, (720, 567))

    def test_traditional_footer_still_requires_matching_multiplier(self):
        for value, name in zip(DIFFICULTIES, ("空無", "死蔭", "劫燒", "淪沒", "戒約", "侵蝕", "終盡")):
            rows = footer(value)
            rows[0]["text"] = f"{name}：積分×{value}"
            ui = playback(rows)
            self.assertEqual(select_difficulty(ui, ""), value)
            ui.tap.assert_not_called()
        rows[0]["text"] = "終盡：積分×2.25"
        with self.assertRaisesRegex(RuntimeError, "未能核对"):
            select_difficulty(playback(rows, rows, rows), "")

    def test_all_seven_settings(self):
        for i, value in enumerate(DIFFICULTIES):
            with self.subTest(value=value):
                initial = "1" if value != "1" else "2"
                first = min(i, 3)
                ui = playback(footer(initial), menu(first, initial), footer(value))
                self.assertEqual(select_difficulty(ui, value), value)
                self.assertEqual(ui.tap.call_args_list, [call(720, 567), call(694, 279 + (i-first)*62)])
                ui.swipe.assert_not_called()

    def test_open_menu_bottom_clipping_requires_scroll(self):
        for first, target in [(0, "2.25"), (2, "2.75")]:
            with self.subTest(target=target):
                ui = playback(menu(first), menu(3), footer(target))
                self.assertEqual(select_difficulty(ui, target), target)
                ui.swipe.assert_called_once_with(694, 499, 275)
                ui.tap.assert_called_once_with(694, 341 if first == 0 else 465)

    def test_scroll_back_to_lower_multiplier(self):
        ui = playback(menu(2), menu(0), footer("1.5"))
        self.assertEqual(select_difficulty(ui, "1.5"), "1.5")
        ui.swipe.assert_called_once_with(694, 275, 499)
        ui.tap.assert_called_once_with(694, 341)

    def test_keep_current_closes_menu_and_verifies_footer(self):
        ui = playback(menu(0), footer())
        self.assertEqual(select_difficulty(ui, ""), "1.75")
        ui.tap.assert_called_once_with(720, 567)
        self.assertEqual(ui.read.call_count, 2)

    def test_arrow_ocr_noise_and_same_difficulty(self):
        opened = menu(0, "2.75")
        opened[0]["text"] = "终尽：积分x2.75へ"
        ui = playback(opened, footer("1.5"))
        self.assertEqual(select_difficulty(ui, "1.5"), "1.5")
        ui.tap.assert_called_once_with(694, 341)
        rows = footer()
        rows[0]["text"] = "劫烧：积分x1.751"
        for requested in ("", "1.75"):
            ui = playback(rows)
            self.assertEqual(select_difficulty(ui, requested), "1.75")
            ui.tap.assert_not_called()

    def test_never_confirm_unreadable_menu_or_mismatched_multiplier(self):
        ui = playback(footer(), footer(), footer())
        ui.frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        ui.frame[250:530, 595:845] = 245
        with self.assertRaises(RuntimeError):
            select_difficulty(ui, "")
        ui.tap.assert_not_called()
        bad = footer()
        bad[0]["text"] = "劫烧：积分x1.5"
        ui = playback(bad, bad, bad)
        with self.assertRaises(RuntimeError):
            select_difficulty(ui, "1.5")
        ui.tap.assert_not_called()

    def test_verify_after_tap(self):
        for after in (footer(), menu(2, "2")):
            ui = playback(menu(2), after)
            with self.assertRaisesRegex(RuntimeError, "核对失败"):
                select_difficulty(ui, "2")
            ui.tap.assert_called_once_with(694, 341)

    def test_unsupported_setting_is_rejected_before_input(self):
        ui = playback()
        with self.assertRaises(RuntimeError):
            select_difficulty(ui, "3")
        ui.read.assert_not_called()
        ui.tap.assert_not_called()
