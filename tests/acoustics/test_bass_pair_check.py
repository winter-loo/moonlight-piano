import math
import unittest

import numpy as np

from tools.acoustics import bass_pair_check as pair


def window(peak=225., first=32., shift=0., failed=False):
    parents = {str(i): {"centerHz": i * first} for i in range(1, 6)}
    parents["5"]["centerHz"] += .5
    target = dict(centerHz=7 * first, peakHz=peak)
    line = dict(order=3, kind="sum", target=target, failures=["low-contrast"] if failed else [])
    return dict(note=24, velocity=80, detector=1, shiftSeconds=shift, parents=parents, lines=[line])


def compare(windows, peaks=(224., 224.), prediction=224., follow_up=True):
    params = dict(note=24, lowerOrder=3, pitchHz=32., targetsHz={"sum": prediction})
    trials = [dict(rate=rate, peakHz=hz) for rate, hz in zip((44100, 48000), peaks)]
    group = dict(note=24, order=3, kind="sum", followUp=follow_up)
    return pair.compare(params, trials, dict(summary={"groups": [group]}, windows=windows))


class BassPairCheckTest(unittest.TestCase):
    def test_closest_strict_peak_on_one_second_grid(self):
        t = np.arange(4096) / 4096
        strong = np.cos(2 * np.pi * 202 * t)
        self.assertEqual(pair.closest_peak(strong, 200.), 202)
        self.assertIsNone(pair.closest_peak(strong, 199.99))
        self.assertIsNone(pair.closest_peak(np.zeros_like(t), 200.))
        # Distance wins first, then magnitude breaks a tie.
        self.assertEqual(pair.closest_peak(strong + .7 * np.cos(2 * np.pi * 199 * t), 200.), 199)
        self.assertEqual(pair.closest_peak(strong + .7 * np.cos(2 * np.pi * 198 * t), 200.), 202)

    def test_two_recorded_bins_are_inclusive_for_both_signs(self):
        limit = 2 / 1.2
        for model, observed in [(2 * limit, limit), (limit, 2 * limit)]:
            result = pair.offsets(model, observed, 1., 1.)
            self.assertTrue(result["rawMatch"] and result["normalizedMatch"])
            self.assertEqual(result["rawHz"], model - observed)
        outside = pair.offsets(math.nextafter(2 * limit, math.inf), limit, 1., 1.)
        self.assertFalse(outside["rawMatch"])
        self.assertFalse(outside["normalizedMatch"])
        self.assertEqual(pair.offsets(None, 225., 32., 32.),
                         dict(rawHz=None, normalizedHz=None, rawMatch=False, normalizedMatch=False))

    def test_geometry_and_simulated_peaks_are_compared_separately_to_observed_peak(self):
        case = compare([window()], peaks=(224., 225.), prediction=223.25)
        self.assertTrue(case["rawMatch"])
        self.assertFalse(case["predictedMatch"])
        row = case["comparisons"][0]
        self.assertEqual((row["measuredSumHz"], row["peakHz"]), (224., 225.))
        self.assertEqual(row["geometry"]["rawHz"], -1.75)
        self.assertEqual([item["rawHz"] for item in row["modeled"]], [-1., 0.])
        # Only 2+5 is a nearby non-adjacent sum. It cannot veto or rescue a match.
        self.assertEqual(row["otherSum"], dict(name="2+5", centerHz=224.5, gapHz=.5))
        missed = compare([window()], peaks=(223., 223.))
        self.assertEqual(missed["comparisons"][0]["otherSum"], row["otherSum"])
        self.assertFalse(missed["rawMatch"])
        self.assertTrue(missed["predictedMatch"])

    def test_each_rate_must_match_every_eligible_window(self):
        windows = [window(), window(222.5, shift=.005), window(240., shift=-.005, failed=True)]
        good = compare(windows)
        self.assertTrue(good["rawMatch"])
        self.assertEqual(len(good["comparisons"]), 2)
        for peaks in [(224., 225.), (225., 224.), (224., None)]:
            case = compare(windows, peaks)
            self.assertFalse(case["rawMatch"])
            self.assertFalse(case["normalizedMatch"])
            self.assertTrue(case["predictedMatch"])

    def test_normalization_cannot_replace_raw_agreement(self):
        case = compare([window(227.5, first=32.5)])
        self.assertTrue(case["normalizedMatch"] and case["predictedNormalizedMatch"])
        self.assertFalse(case["rawMatch"])
        self.assertFalse(case["predictedMatch"])
        result = case["comparisons"][0]["modeled"][0]
        self.assertEqual((result["rawHz"], result["normalizedHz"]), (-3.5, 0.))

    def test_no_vacuous_pass_for_missing_rates_or_observations(self):
        fields = ("rawMatch", "normalizedMatch", "predictedMatch", "predictedNormalizedMatch")
        for case in [compare([]), compare([window(failed=True)]),
                     compare([window()], peaks=()), compare([window()], peaks=(224.,))]:
            for field in fields:
                self.assertIs(case[field], False)
        excluded = compare([window()], follow_up=False)
        for field in fields:
            self.assertIsNone(excluded[field])
