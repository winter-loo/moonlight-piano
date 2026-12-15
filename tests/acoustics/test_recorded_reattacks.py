import unittest

import numpy as np

from tools.acoustics.disklavier_repetitions import level_change, repeated_attacks


class RecordedReattackTests(unittest.TestCase):
    def test_recovers_known_level_steps_and_source_clock(self):
        rate, first, start = 1000, 50, 360000
        pattern = [(10, 110, 80, 70), (210, 260, 80, 85), (310, 360, 80, 75)]
        samples = np.zeros((500, 2))
        for attack, amplitude in ((50, .2), (250, .4), (350, .1)):
            samples[attack:attack+40] = [amplitude, 0.]
        samples[210:248] = [.1, 0.]
        samples[310:348] = [.05, 0.]
        result = repeated_attacks(samples, first, start, pattern, .001, rate)
        second, third = result["strikes"]
        self.assertEqual([r["predictedSourceFrame"] for r in (second, third)], [360250, 360350])
        self.assertEqual([r["precedingReleaseVelocity"] for r in (second, third)], [70, 85])
        self.assertAlmostEqual(third["intervalSeconds"], .1)
        self.assertAlmostEqual(third["precedingKeyUpSeconds"], .05)
        np.testing.assert_allclose(result["firstAttackPostRmsDbfs"], 10*np.log10(.2**2/2))
        np.testing.assert_allclose(second["attackMinusResidual"]["byShiftDb"], 20*np.log10(4))
        np.testing.assert_allclose(second["attackMinusFirst"]["independentRangeDb"], 20*np.log10(2))
        np.testing.assert_allclose(third["attackMinusFirst"]["pairedRangeDb"], -20*np.log10(2))

    def test_zero_input_and_independent_window_sensitivity(self):
        rows = repeated_attacks(np.zeros((300, 2)), 50, 100, [(0, 50, 80, 85), (100, 150, 80, 85)], .001, 1000)
        change = rows["strikes"][0]["attackMinusResidual"]
        self.assertEqual(change["byShiftDb"], [None]*3)
        self.assertIsNone(change["independentRangeDb"])
        distinct = level_change([-10., -9., -8.], [-20., -19., -18.])
        self.assertEqual(distinct["pairedRangeDb"], [10., 10.])
        self.assertEqual(distinct["independentRangeDb"], [8., 12.])

    def test_preserves_valid_shifts_and_excludes_only_windows_crossing_a_key_event(self):
        samples = np.zeros((300, 2))
        result = repeated_attacks(samples + .1, 50, 0, [(0, 50, 80, 85), (80, 111, 80, 85)], .001, 1000)
        strike = result["strikes"][0]
        self.assertEqual(strike["preWindowFitsKeyState"], [False, True, True])
        self.assertEqual(strike["postWindowFitsKeyState"], [True, True, False])
        self.assertEqual(strike["attackMinusResidual"]["byShiftDb"], [None, 0, None])
        self.assertIsNone(strike["attackMinusResidual"]["pairedRangeDb"])
        with self.assertRaisesRegex(ValueError, "outside excerpt"):
            repeated_attacks(samples[:172], 50, 0, [(0, 50, 80, 85), (100, 150, 80, 85)], .001, 1000)

    def test_short_anchor_limits_only_comparison_to_first_and_keeps_exact_boundary(self):
        samples = np.full((300, 2), .1)
        result = repeated_attacks(samples, 50, 0, [(0, 30, 80, 85), (100, 135, 80, 85)], .001, 1000)
        self.assertEqual(result["firstPostWindowFitsKeyState"], [True, True, False])
        strike = result["strikes"][0]
        self.assertEqual(strike["attackMinusResidual"]["byShiftDb"], [0., 0., 0.])
        self.assertEqual(strike["attackMinusFirst"]["byShiftDb"], [0., 0., None])
        self.assertIsNone(strike["attackMinusFirst"]["independentRangeDb"])

    def test_invalid_command_sequences_are_not_treated_as_silence(self):
        samples = np.full((300, 2), .1)
        for events in ([], [(0, 0, 80, 85), (90, 135, 80, 85)],
                       [(0, 95, 80, 85), (90, 135, 80, 85)],
                       [(0, 50, 80, 85), (90, 90, 80, 85)]):
            with self.subTest(events=events), self.assertRaises(ValueError):
                repeated_attacks(samples, 50, 0, events, .001, 1000)
