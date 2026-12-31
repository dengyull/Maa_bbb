"""回放时序纯键盘首次输入、补按和演出隐藏 HUD 时的核对边界。"""
from contextlib import redirect_stdout
import io
import json
import numpy as np
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from agent.custom.action.Role import CharacterCombat as combat
from agent.custom.utils.ElysianBianli import BianliCast, energy


class BianliEnergyTests(TestCase):
    def test_wide_sp_gain_text_does_not_fake_an_ultimate(self):
        for left, right in ((209, 275), (219, 265)):
            mask = np.ones((3, 480), dtype=bool)
            mask[:, left:right] = False
            mask[:, left+3:left+16] = True
            with patch("agent.custom.utils.ElysianBianli.keyboard_bar_masks", return_value=(None, mask)):
                self.assertEqual(energy(None), 1.)
                mask[:, 350:360] = False
                self.assertEqual(energy(None), round(left / 480, 4))

    def test_true_half_bar_with_isolated_effects_stays_partial(self):
        mask = np.ones((3, 480), dtype=bool)
        mask[:, 223:298] = False
        with patch("agent.custom.utils.ElysianBianli.keyboard_bar_masks", return_value=(None, mask)):
            self.assertEqual(energy(None), .4646)
            mask[:, 280:] = True
            self.assertEqual(energy(None), .4646)


LIT = (1., True, True)
DARK = (.46, False, False)


class BianliTests(TestCase):
    def setUp(self):
        self.ctx = Mock()
        self.ctx.tasker.stopping = False
        self.ctx.run_action.return_value = NS(success=True)
        self.e = combat.CharacterCombat()
        self.e._refresh_gate = Mock(return_value=False)
        self.e._weapon_ultimate_keyboard = Mock(return_value=True)
        self.e._is_desktop = Mock(return_value=True)
        self.e._input_node = Mock(side_effect=lambda _, name: name)
        self.key = (1, "时序之律者", "elysian_bianli")
        self.args = NS(task_detail=NS(task_id=1), custom_action_param={
            "character": self.key[1], "variant": self.key[2], "confirmed_signet": "遍历", "floor": 15})
        self.now = 100.
        self.enterContext(patch.object(combat, "time", NS(monotonic=lambda: self.now, sleep=self.advance)))
        self.enterContext(patch.object(combat, "bianli_energy", side_effect=lambda frame: frame[0]))
        self.enterContext(patch.object(combat, "keyboard_ultimate_ready",
                         side_effect=lambda frame, check_controls=True, **kw: frame[2 if check_controls else 1]))
        self.log = self.enterContext(redirect_stdout(io.StringIO()))

    def advance(self, delay):
        self.now += delay

    def cast(self, *frames):
        self.e._battle_frame = Mock(side_effect=frames)
        return self.e._bianli_ultimate(self.ctx, self.key, 15, LIT, .55)

    def events(self):
        rows = [json.loads(x.split(" ", 1)[1]) for x in self.log.getvalue().splitlines()
                if x.startswith("BianliCast ")]
        self.assertEqual(len({r["id"] for r in rows}), 1)
        return [r["event"] for r in rows]

    def test_floor_15_bouncing_energy_does_not_confirm_or_repeat(self):
        self.cast((.50, True, True), LIT)
        self.assertEqual(self.events(), ["first", "unknown"])
        self.assertEqual(list(self.e.recent_actions), ["ultimate"])

    def test_hidden_hud_is_pending_until_same_floor_resumes_then_weapon(self):
        self.assertIsNone(self.cast(None))
        self.assertEqual(self.events(), ["first", "pending"])
        self.now += 6.4
        self.e._battle_frame = Mock(return_value=DARK)
        self.e.support_at[self.key] = self.e.signet_check_at[self.key] = self.now
        self.assertTrue(self.e.run(self.ctx, self.args))
        self.assertEqual(self.events(), ["first", "pending", "confirmed"])
        self.assertEqual(list(self.e.recent_actions), ["ultimate"] + ["weapon"] * 4)
        self.assertIsNone(self.e.bianli_pending)

    def test_resumed_lit_hud_never_repeats_or_confirms(self):
        self.cast((None, False, False))
        self.e._battle_frame = Mock(return_value=LIT)
        self.e.support_at[self.key] = self.e.signet_check_at[self.key] = self.now
        self.assertTrue(self.e.run(self.ctx, self.args))
        self.assertEqual(self.events(), ["first", "pending", "unknown"])
        self.assertEqual(list(self.e.recent_actions).count("ultimate"), 1)

    def test_stale_hud_is_not_carried_to_next_floor(self):
        self.cast(None)
        self.args.custom_action_param["floor"] = 16
        self.e._battle_frame = Mock(return_value=None)
        self.assertTrue(self.e.run(self.ctx, self.args))
        self.assertEqual(self.events(), ["first", "pending", "unknown"])
        self.assertIsNone(self.e.bianli_pending)

    def test_retry_requires_two_ready_samples_and_has_own_confirmation(self):
        self.cast(LIT, LIT, DARK, DARK)
        self.assertEqual(self.events(), ["first", "retry_due", "retry", "confirmed"])
        self.assertEqual(list(self.e.recent_actions), ["ultimate", "ultimate"])

    def test_dark_icon_or_sp_drop_alone_and_late_readings_are_inconclusive(self):
        cast = BianliCast(self.key, 15, self.now, 1)
        for sample in ((1., False, False), (.46, True, False), (.46, True, True),
                       (None, False, False), (1., True, False)):
            self.assertEqual(cast.assess([sample, sample], 1), "unknown")
        self.assertEqual(cast.assess([DARK, LIT], 1), "unknown")
        self.assertEqual(cast.assess([DARK, DARK], 10.1), "unknown")
        self.assertEqual(cast.assess([LIT, LIT], 1.6), "unknown")

    def test_refresh_gate_cancels_verification_and_weapon(self):
        self.e._refresh_gate.return_value = True
        self.assertIsNone(self.cast(LIT))
        self.assertEqual(self.events(), ["first", "unknown"])
        self.assertEqual(list(self.e.recent_actions), ["ultimate"])
