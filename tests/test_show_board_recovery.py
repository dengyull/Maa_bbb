"""同一回合内重复获得同一画面时，停止无效操作并优先尝试其他合法落点。"""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from agent.custom.action.SpecialShowDaily import ShowRunner, StopShow
from agent.custom.utils.ShowRound import Screen

MODULE = "agent.custom.action.SpecialShowDaily."
LAYOUT = [(578, 258, "front"), (702, 258, "front"), (578, 444, "empty"), (702, 444, "empty")]


def screen(*items):
    return Screen([{"text": t, "box": [x - 10, y - 5, 20, 10]} for t, x, y in items])


def prompt(n="2/3"):
    return screen(
        ("棋子数" + n, 360, 124),
        ("可出战棋子数未达到上限，是否确认出战？", 643, 323),
        ("取消", 476, 535),
        ("确认", 804, 535),
    )


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        with patch("pathlib.Path.mkdir"):
            self.job = ShowRunner(SimpleNamespace(tasker=Mock()), {})
        self.job.frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        self.job.log, self.job.wait, self.job.click = Mock(), Mock(), Mock()
        self.job.screen = screen(("棋子数2/3", 360, 124), ("等级1", 76, 580))
        self.job.in_game = True

    def test_try_other_legal_destination_then_stop_dragging(self):
        job = self.job
        job.finish_preparation = True
        bench = [(330, 633, "back")]
        with (
            patch(MODULE + "board_slots", return_value=LAYOUT),
            patch(MODULE + "bench_slots", return_value=bench),
        ):
            for _ in range(5):
                job.board()
        drags = [c.kwargs["drag"] for c in job.click.call_args_list if "drag" in c.kwargs]
        self.assertEqual(drags, [LAYOUT[2]] * 2 + [LAYOUT[3]] * 2)
        self.assertEqual(job.click.call_args.args[0], (1166, 486))
        job.screen = prompt()
        job.menu()
        job.menu()
        self.assertEqual(job.click.call_args.args[0], (804, 535))
        self.assertEqual(job.click.call_count, 6)

    def test_cancel_does_not_reset_failed_routes_or_repeat_endlessly(self):
        job = self.job
        route = ((330, 633, "back"), LAYOUT[2])
        job.moves[route] = 2
        job.screen = prompt()
        for _ in range(6):
            job.menu()
        self.assertEqual(job.short_team, 1)
        self.assertEqual(job.moves[route], 2)
        self.assertEqual(job.click.call_count, 2)
        self.assertEqual(job.click.call_args.args[0], (476, 535))

    def test_avoid_reverse_cross_row_drag_after_a_move(self):
        job = self.job
        job.finish_preparation = True
        job.moves[((578, 444, "both"), (578, 258, "empty"))] = 1
        layout = [(578, 258, "both"), *LAYOUT[1:]]
        with (
            patch(MODULE + "board_slots", return_value=layout),
            patch(MODULE + "bench_slots", return_value=[(330, 633, "front")]),
        ):
            job.board()
        self.assertEqual(job.click.call_args.args[0], layout[0])
        self.assertEqual(job.click.call_args.kwargs["drag"], layout[3])

    def test_incompatible_bench_rechecks_before_fighting_without_extra_shopping(self):
        job = self.job
        job.shop_done = True
        board = job.screen
        with (
            patch(MODULE + "board_slots", return_value=LAYOUT),
            patch(MODULE + "bench_slots", return_value=[(330, 633, "front")]),
        ):
            for _ in range(3):
                job.screen = board
                job.board()
                if not job.shop_done:
                    job.shop_done = True
                    job.board()
                job.screen = prompt()
                job.menu()
        self.assertEqual(job.short_team, 3)
        self.assertEqual(job.click.call_args.args[0], (804, 535))
        self.assertEqual(sum(c.args[0] == (476, 535) for c in job.click.call_args_list), 2)

    def test_no_confirmation_without_matching_board_or_on_red_position(self):
        job = self.job
        job.finish_preparation = True
        job.short_team = 2
        job.screen = prompt()
        with self.assertRaises(StopShow):
            job.menu()
        wrong = [(578, 258, "back"), *LAYOUT[1:]]
        with (
            patch(MODULE + "board_slots", return_value=wrong),
            patch(MODULE + "bench_slots", return_value=[]),
        ):
            for dst in wrong[2:]:
                job.moves[wrong[0], dst] = 2
            with self.assertRaises(StopShow):
                job.board()
        job.click.assert_not_called()

    def test_end_preparation_ignores_equipment_experience_and_swaps(self):
        job = self.job
        job.finish_preparation = True
        job.screen = screen(
            ("棋子数2/2", 360, 124),
            ("等级3", 75, 580),
            ("39", 1096, 665),
            ("0/20", 184, 576),
            ("购买经验", 148, 663),
        )
        with (
            patch(MODULE + "board_slots", return_value=LAYOUT),
            patch(MODULE + "bench_slots", return_value=[(330, 633, "front")]),
            patch(MODULE + "item_slots", return_value=[(1097, 198)]),
            patch(MODULE + "value", side_effect=lambda f, c: 6 if c[1] > 550 else 1),
        ):
            job.board()
        job.click.assert_called_once()
        self.assertEqual(job.click.call_args.args[0], (1166, 486))

    def test_unchanged_shelf_does_not_repeat_refresh_or_failed_purchase(self):
        job = self.job
        job.screen = screen(("棋子数2/3", 360, 124), ("等级1", 75, 580), ("7", 1096, 665), ("千劫", 376, 295))
        with patch(MODULE + "card_costs", side_effect=lambda _: [1, 0, 0, 0, 0]):
            for _ in range(5):
                job.shop()
        self.assertEqual(job.bought, 0)
        self.assertEqual(job.refreshed, 1)
        self.assertEqual(job.click.call_args.args[0], (1154, 672))
        self.assertTrue(job.shop_done)
        self.assertIn(0, job.skip)

    def test_shop_failures_are_bounded_and_state_resets(self):
        job = self.job
        with (
            patch(MODULE + "board_slots", return_value=LAYOUT),
            patch(MODULE + "bench_slots", return_value=[]),
        ):
            for _ in range(3):
                job.board()
        self.assertEqual(job.click.call_args.args[0], (1166, 486))
        job.finish_preparation = True
        for _ in range(3):
            job.shop()
        with self.assertRaises(StopShow):
            job.shop()
        job.reset_round()
        self.assertEqual((job.shop_opens, job.shop_closes), (0, 0))
        self.assertFalse(job.finish_preparation)
