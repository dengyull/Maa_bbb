"""模拟桌面窗口和鼠标，验证活动独立运行时的输入范围。"""

import ctypes
import sys
import unittest
from ctypes import wintypes
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from test_show_runner import runner

from agent.custom.action.SpecialShowDaily import StopShow, _game_window


class DesktopInputTests(unittest.TestCase):
    def setUp(self):
        self.job = runner()
        self.job.context.get_node_data = Mock(return_value={"action": "KeyDown"})
        self.user = Mock()
        self.enterContext(patch.object(ctypes, "windll", SimpleNamespace(user32=self.user), create=True))
        self.enterContext(patch.object(sys, "platform", "win32"))
        self.windows = {("UnityWndClass", "崩坏3"): 42}
        self.user.FindWindowW.side_effect = lambda cls, name: self.windows.get((cls, name))
        self.user.GetForegroundWindow.return_value = 42
        self.user.GetClientRect.side_effect = self.client_rect

    @staticmethod
    def client_rect(hwnd, pointer):
        rect = ctypes.cast(pointer, ctypes.POINTER(wintypes.RECT)).contents
        rect.right, rect.bottom = 1920, 1080
        return True

    def test_requires_one_matching_game_window(self):
        self.assertEqual(_game_window(self.user), 42)
        self.windows["UnityWndClass", "崩坏3 Steam版"] = 43
        self.assertIsNone(_game_window(self.user))
        self.assertFalse(self.job.native_mouse((640, 360), None))
        self.windows.clear()
        self.assertIsNone(_game_window(self.user))
        self.user.mouse_event.assert_not_called()

    def test_skips_non_windows_and_non_desktop_controllers(self):
        with patch.object(sys, "platform", "linux"):
            self.assertFalse(self.job.native_mouse((640, 360), None))
        self.job.context.get_node_data.return_value = None
        self.assertFalse(self.job.native_mouse((640, 360), None))
        self.user.FindWindowW.assert_not_called()

    def test_background_game_does_not_move_cursor_or_receive_clicks(self):
        self.user.GetForegroundWindow.return_value = 43
        self.assertFalse(self.job.native_mouse((640, 360), None))
        self.user.SetCursorPos.assert_not_called()
        self.user.mouse_event.assert_not_called()

    def test_rejects_out_of_bounds_points_before_moving(self):
        for point in ((-1, 0), (0, -1), (1280, 360), (640, 720)):
            with self.subTest(point=point), self.assertRaises(StopShow):
                self.job.native_mouse(point, None)
        self.user.SetCursorPos.assert_not_called()
        self.user.mouse_event.assert_not_called()

    def test_scales_to_client_area_before_converting_to_screen_coordinates(self):
        def to_screen(hwnd, pointer):
            point = ctypes.cast(pointer, ctypes.POINTER(wintypes.POINT)).contents
            point.x += 80
            point.y += 20
            return True

        self.user.ClientToScreen.side_effect = to_screen
        self.assertTrue(self.job.native_mouse((640, 360), None))
        self.user.SetCursorPos.assert_called_once_with(1040, 560)
        self.assertEqual(self.user.mouse_event.call_args_list, [call(2, 0, 0, 0, 0), call(4, 0, 0, 0, 0)])

    def test_last_pixel_stays_in_small_client_area(self):
        def small_window(hwnd, pointer):
            rect = ctypes.cast(pointer, ctypes.POINTER(wintypes.RECT)).contents
            rect.right, rect.bottom = 640, 360
            return True

        self.user.GetClientRect.side_effect = small_window
        self.assertTrue(self.job.native_mouse((1279, 719), None))
        self.user.SetCursorPos.assert_called_once_with(639, 359)

    def test_losing_focus_during_drag_still_releases_button(self):
        def switch_window(*args):
            self.user.GetForegroundWindow.return_value = 43

        self.user.mouse_event.side_effect = switch_window
        with self.assertRaises(StopShow):
            self.job.native_mouse((640, 360), (700, 400))
        self.user.SetCursorPos.assert_called_once_with(960, 540)
        self.assertEqual(self.user.mouse_event.call_args_list, [call(2, 0, 0, 0, 0), call(4, 0, 0, 0, 0)])
