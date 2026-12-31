"""用合成的等级条、头像色块和预览文字回放战前选人，不连接游戏。"""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import numpy as np

from agent.custom.utils import ElysianRoster as picker
from agent.custom.utils.CharacterProfiles import CHARACTER_PROFILES
from agent.custom.utils.ElysianPortraits import PORTRAITS


RITA = "窈窕谍影"
TIME = "时序之律者"
DRAGON = "逆命魔龙·降临！"
BUTTONS = ("角色详情", "确定队伍")
OPEN = call(112, 320, 1.4)
CONFIRM = call(1164, 667, 1.5)
RETRY = call(1146, 667, 1.5, hold=.26)
REOPEN = call(145, 365, 1.4, hold=.25)


def line(text, x=800, y=583):
    return {"text": text, "box": [x, y, 160, 27]}


def screen(*cards, active=None):
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    for x, y, seed in cards:
        blocks = np.random.default_rng(seed).integers(0, 200, (10, 10, 3), dtype=np.uint8)
        frame[y-30:y+30, x-30:x+30] = blocks.repeat(6, axis=0).repeat(6, axis=1)
        frame[y+49:y+72, x-46:x+48] = 250
    if active is not None:
        x, y = active
        frame[y-60:y-39, x+35:x+59] = 245
    return frame


def playback(*screens, team=(True, True), fixed_preview=None):
    ui = Mock()
    ui.frame = screens[0][0]
    ui.capture.side_effect = lambda: ui.frame
    ui.context.run_recognition.side_effect = [SimpleNamespace(hit=hit) for hit in team]
    remaining = iter(screens)

    def read(roi):
        if fixed_preview is not None and roi[1] < 625:
            ui.frame, texts = fixed_preview
            return [line(text) for text in texts]
        ui.frame, texts = next(remaining)
        return [line(text) for text in texts]

    ui.read.side_effect = read
    return ui


class PortraitTests(unittest.TestCase):
    def test_every_registered_armor_has_a_distinguishable_portrait(self):
        self.assertEqual(set(PORTRAITS), set(CHARACTER_PROFILES))
        for role, code in PORTRAITS.items():
            with self.subTest(role=role), patch.object(picker, "fingerprint", return_value=code):
                self.assertEqual(picker.portrait_name(None, 77, 145), role)
                self.assertTrue(picker.preview_matches("1" + role, role, role))

    def test_reject_blank_and_ambiguous_portraits(self):
        frame = screen()
        self.assertIsNone(picker.portrait_name(frame, 77, 145))
        with patch.dict(PORTRAITS, {RITA: 1, TIME: 3}, clear=True):
            self.assertIsNone(picker.portrait_name(frame, 77, 145))

    def test_only_full_level_bars_are_clickable(self):
        frame = screen((455, 147, 1), (77, 146, 2), (203, 288, 3),
                       (329, 105, 4), (329, 570, 5))
        frame[350:354, 29:126] = 255
        self.assertEqual(picker.visible_cards(frame), [(77, 146), (455, 147), (203, 288)])

    def test_preview_filters_controls_and_sorts_fragments(self):
        rows = [line("降临！", 930), line("角色详情", 880, 650),
                line("80级", 205), line("1逆命魔龙·", 760)]
        self.assertEqual(picker.preview_text(rows), "1" + DRAGON)

    def test_shorter_suffix_is_not_enough_to_confirm_identity(self):
        short, long = "理之律者", "真理之律者"
        self.assertFalse(picker.preview_matches(long, short, short))
        self.assertFalse(picker.preview_matches(short, short, long))
        self.assertFalse(picker.preview_matches(short, short, None))
        self.assertTrue(picker.preview_matches(short, short, short))
        self.assertTrue(picker.preview_matches("1" + long, long, None))

    def test_ocr_exceptions_need_matching_portrait(self):
        self.assertFalse(picker.preview_matches("女武神", "女武神·强袭", "女武神·强袭"))
        self.assertFalse(picker.preview_matches("女武神", "女武神·热砂", "女武神·热砂"))
        self.assertFalse(picker.preview_matches("安武神热砂", "女武神·热砂", None))
        self.assertTrue(picker.preview_matches("安武神热砂", "女武神·热砂", "女武神·热砂"))
        self.assertTrue(picker.preview_matches("窈窕课影", RITA, RITA))
        self.assertTrue(picker.preview_matches("1三客逍游", "一客逍游", "一客逍游"))
        self.assertFalse(picker.preview_matches("1客逍游", "一客逍游", None))
        self.assertFalse(picker.preview_matches(RITA, RITA, TIME))
        self.assertFalse(picker.preview_matches("子遗千星", "孑遗千星", None))
        self.assertTrue(picker.preview_matches("子遗千星", "孑遗千星", "孑遗千星"))


class PickerTests(unittest.TestCase):
    def setUp(self):
        # 使用本地生成的测试头像，指纹提取、查找和选中标记都走正式代码。
        refs = {role: picker.fingerprint(screen((77, 145, seed)), 77, 145)
                for seed, role in enumerate((RITA, TIME, DRAGON), 1)}
        self.enterContext(patch.dict(PORTRAITS, refs, clear=True))
        self.selected = screen((77, 145, 1), active=(77, 145))
        self.proof = (self.selected, (RITA,))

    def test_traditional_text_still_requires_the_selected_armor(self):
        controls = (self.selected, ("角色詳情", "確定隊伍"))
        proof = (self.selected, ("窈窕諜影",))
        ui = playback(controls, proof, proof, controls)
        picker.choose_armor(ui, RITA)
        self.assertEqual(ui.tap.call_args_list, [OPEN, CONFIRM])
        self.assertTrue(picker.preview_matches("逆命魔龍·降臨！", DRAGON, DRAGON))
        self.assertFalse(picker.preview_matches("時序之律者", RITA, RITA))

    def test_different_orders_prefer_known_portrait_over_unknown_slots(self):
        for x, y in ((455, 145), (77, 287), (203, 429)):
            with self.subTest(position=(x, y)):
                cards = [(77, 145, 2), (329, 145, 8), (x, y, 1)]
                marked = screen(*cards, active=(x, y))
                ui = playback((screen(*cards), BUTTONS), (marked, (RITA,)),
                              (marked, (RITA,)), (marked, BUTTONS))
                picker.choose_armor(ui, RITA)
                self.assertEqual(ui.tap.call_args_list, [OPEN, call(x, y, .52), CONFIRM])
                ui.swipe.assert_not_called()

    def test_scroll_to_end_then_reverse_and_relocate(self):
        middle = screen((203, 145, 2))
        last = screen((455, 300, 3))
        ui = playback(*[(page, BUTTONS) for page in (middle, last, last, last, middle, self.selected)],
                      self.proof, self.proof, (self.selected, BUTTONS))
        picker.choose_armor(ui, RITA)
        self.assertEqual(ui.swipe.call_args_list, [call(268, 548, 226)] * 2 + [call(268, 209, 531)] * 2)
        self.assertEqual(ui.tap.call_args_list, [OPEN, CONFIRM])

    def test_unknown_costume_requires_full_preview_and_selection(self):
        marked = screen((77, 145, 9), active=(77, 145))
        self.assertIsNone(picker.portrait_name(marked, 77, 145))
        ui = playback((marked, BUTTONS), (marked, (RITA,)), (marked, (RITA,)), (marked, BUTTONS))
        picker.choose_armor(ui, RITA)
        self.assertEqual(ui.tap.call_args_list, [OPEN, CONFIRM])

    def test_unrecognized_wrong_armor_is_not_retried_on_return_scroll(self):
        frame = screen((77, 145, 9))
        marked = screen((77, 145, 9), active=(77, 145))
        ui = playback((frame, BUTTONS), *[(marked, BUTTONS)] * 4, fixed_preview=(marked, (TIME,)))
        with self.assertRaisesRegex(RuntimeError, "未找到"):
            picker.choose_armor(ui, RITA)
        self.assertEqual(ui.tap.call_args_list, [OPEN, call(77, 145, .52)])

    def test_lost_selection_marker_or_one_good_preview_cannot_confirm(self):
        unmarked = screen((77, 145, 1))
        for reads in ([(unmarked, (RITA,))], [(self.selected, (TIME,))] * 8):
            with self.subTest(reads=len(reads)):
                ui = playback((self.selected, BUTTONS), self.proof, *reads)
                with self.assertRaisesRegex(RuntimeError, "头像与预览"):
                    picker.choose_armor(ui, RITA)
                self.assertEqual(ui.tap.call_args_list, [OPEN])

    def test_do_not_confirm_if_picker_disappears_after_verification(self):
        ui = playback((self.selected, BUTTONS), self.proof, self.proof, (self.selected, ("开始战斗",)))
        with self.assertRaisesRegex(RuntimeError, "选人页面"):
            picker.choose_armor(ui, RITA)
        self.assertEqual(ui.tap.call_args_list, [OPEN])

    def test_unconfirmed_team_page_never_repeats_the_overlapping_launch_click(self):
        ui = playback((self.selected, BUTTONS), self.proof, self.proof,
                      (self.selected, BUTTONS), *[(screen(), ())] * 4, team=(True,) + (False,) * 5)
        with self.assertRaisesRegex(RuntimeError, "战前队伍页"):
            picker.choose_armor(ui, RITA)
        self.assertEqual(ui.tap.call_args_list, [OPEN, CONFIRM])

    def submit(self, polls):
        ui = playback((self.selected, BUTTONS))
        ui.read.side_effect = None
        ui.read.return_value = [line("角色详情", 867, 650), line("确定队伍", 1082, 650)]
        ui.context.run_recognition.side_effect = [
            None if hit is None else SimpleNamespace(hit=hit) for hit in polls]
        return ui

    def retry_rows(self, role=RITA):
        return [line("角色详情", 867, 650), line("确定队伍", 1082, 650), line(role)]

    def test_confirm_retries_only_after_two_frames_of_the_same_selected_card(self):
        ui = self.submit([False, False, False, True])
        ui.read.return_value = self.retry_rows()
        picker._confirm_team(ui, RITA, (77, 145))
        self.assertEqual(ui.tap.call_args_list, [CONFIRM, RETRY])
        self.assertEqual(ui.wait.call_count, 2)

    def test_slow_transition_and_conflicting_evidence_do_not_trigger_retry(self):
        for wrong in ([], self.retry_rows(TIME), self.retry_rows()[:-1],
                      self.retry_rows() + [line("开始战斗", 1082, 650)],
                      [line(RITA), line("角色详情", 867, 650), line("确定队伍", 867, 650)]):
            with self.subTest(rows=wrong):
                ui = self.submit([False, False, False, False, True])
                ui.read.side_effect = [self.retry_rows(), self.retry_rows(), wrong,
                                       self.retry_rows(), self.retry_rows()]
                picker._confirm_team(ui, RITA, (77, 145))
                self.assertEqual(ui.tap.call_args_list, [CONFIRM])

    def test_retry_needs_marker_and_a_completed_team_probe(self):
        for marker, probe in ((True, None), (False, False)):
            ui = self.submit([False, probe, False, True])
            def read(roi):
                if roi[1] == 556 and not marker:
                    ui.frame = screen((77, 145, 1))
                return self.retry_rows()
            ui.read.side_effect = read
            picker._confirm_team(ui, RITA, (77, 145))
            self.assertEqual(ui.tap.call_args_list, [CONFIRM])

    def test_repeated_misses_stop_even_with_valid_proof(self):
        ui = self.submit([False] * 11)
        ui.read.return_value = self.retry_rows()
        with self.assertRaisesRegex(RuntimeError, "战前队伍页"):
            picker._confirm_team(ui, RITA, (77, 145))
        self.assertEqual(ui.tap.call_args_list, [CONFIRM, RETRY, call(1182, 667, 1.5, hold=.26)])

    def test_do_not_enter_picker_on_unrecognized_page(self):
        ui = playback((screen(), ()), team=(False,))
        with self.assertRaisesRegex(RuntimeError, "战前队伍页"):
            picker.choose_armor(ui, RITA)
        ui.tap.assert_not_called()

    def test_missed_party_click_retries_only_on_confirmed_team(self):
        ui = playback((screen(), ("开始战斗",)), (self.selected, BUTTONS),
                      self.proof, self.proof, (self.selected, BUTTONS), team=(True, True, True))
        picker.choose_armor(ui, RITA)
        self.assertEqual(ui.tap.call_args_list, [OPEN, REOPEN, CONFIRM])
        ui = playback((screen(), ()), team=(True, False))
        with self.assertRaisesRegex(RuntimeError, "队伍页"):
            picker.choose_armor(ui, RITA)
        self.assertEqual(ui.tap.call_args_list, [OPEN])

    def test_two_missed_party_clicks_can_recover_without_pressing_start(self):
        team = (screen(), ("开始战斗",))
        ui = playback(team, team, (self.selected, BUTTONS), self.proof, self.proof,
                      (self.selected, BUTTONS), team=(True,) * 4)
        picker.choose_armor(ui, RITA)
        self.assertEqual(ui.tap.call_args_list, [OPEN, REOPEN, call(96, 268, 1.4, hold=.25), CONFIRM])

    def test_persistent_party_misses_never_leave_captain_slot(self):
        ui = playback(*[(screen(), ("开始战斗",))] * 4, team=(True,) * 4)
        with self.assertRaisesRegex(RuntimeError, "选人页面"):
            picker.choose_armor(ui, RITA)
        self.assertEqual(len(ui.tap.call_args_list), 4)
        self.assertTrue(all(50 < c.args[0] < 200 for c in ui.tap.call_args_list))

    def test_missed_card_click_rechecks_portrait_and_selection(self):
        cards = screen((77, 145, 1))
        ui = playback((cards, BUTTONS), (cards, (TIME,)), (cards, BUTTONS),
                      self.proof, self.proof, (self.selected, BUTTONS))
        picker.choose_armor(ui, RITA)
        self.assertEqual(ui.tap.call_args_list,
                         [OPEN, call(77, 145, .52), call(77, 145, .65), CONFIRM])

    def test_persistent_missed_clicks_are_bounded_and_never_confirm(self):
        cards = screen((77, 145, 1))
        ui = playback(*[(cards, BUTTONS)] * 4, fixed_preview=(cards, (TIME,)))
        with self.assertRaisesRegex(RuntimeError, "头像与预览"):
            picker.choose_armor(ui, RITA)
        self.assertEqual(ui.tap.call_args_list, [
            OPEN, call(77, 145, .52), call(77, 145, .65),
            call(63, 154, .65), call(87, 137, .65),
        ])

    def test_first_row_badge_can_be_partly_hidden_by_header(self):
        frame = screen((77, 123, 1), active=(77, 123))
        frame[:74] = 0
        self.assertTrue(picker.selected(frame, 77, 123))
        ui = playback((frame, BUTTONS), (frame, (RITA,)), (frame, (RITA,)))
        picker.select_in_picker(ui, RITA)
        ui.tap.assert_not_called()

    def test_notification_over_badge_keeps_selected_captain(self):
        frame = screen((329, 144, 1))
        frame[84:116, 326:970] = 136
        self.assertFalse(picker.selected(frame, 329, 144))
        frame[126:176, 274] = 215
        self.assertFalse(picker.selected(frame, 329, 144))
        frame[126:176, 384] = 230
        self.assertTrue(picker.selected(frame, 329, 144))
        ui = playback((frame, BUTTONS), (frame, (RITA,)), (frame, (RITA,)))
        picker.select_in_picker(ui, RITA)
        ui.tap.assert_not_called()
        self.assertFalse(picker.selected(np.roll(frame, 142, axis=0), 329, 286))

    def test_empty_captain_permits_reselection_but_not_confirmation(self):
        frame = screen((77, 145, 1))
        empty = (frame, ("确定队伍",))
        ui = playback(empty, (frame, ("1队长",)), self.proof, self.proof, empty)
        with self.assertRaisesRegex(RuntimeError, "选人页面"):
            picker.choose_armor(ui, RITA)
        self.assertEqual(ui.tap.call_args_list, [OPEN, call(77, 145, .52)])

    def test_missing_or_filtered_out_cards_never_submit(self):
        ui = playback((screen(), BUTTONS))
        with self.assertRaisesRegex(RuntimeError, "未能定位可选装甲"):
            picker.choose_armor(ui, RITA)
        self.assertEqual(ui.tap.call_args_list, [OPEN])
        ui.swipe.assert_not_called()
