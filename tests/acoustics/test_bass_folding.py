import json
import unittest
from unittest.mock import call, patch

import numpy as np

from tools.acoustics import bass_folding as folding


RATE = 4096
PHASE = 2*np.pi*np.arange(1, 4*RATE+1)/(4*RATE)
TARGETS = dict(sum=100., difference=200., axial=300.)


class BassFoldingTest(unittest.TestCase):
    def test_known_product_and_stress_route(self):
        for rate in (44100, 48000):
            k = round(.075*rate)
            phase = 2*np.pi*np.arange(1, 4*rate+1)/(4*rate)
            stress = .01*np.cos(k*phase) - .008*np.cos(7*k*phase)
            with patch.object(folding.axial, "parameters", return_value={"note": 33}) as params, \
                    patch.object(folding.axial, "probe", return_value=(stress, {})) as probe:
                report = folding.positive_controls(None, {}, rate)
            params.assert_called_once_with({}, 33)
            probe.assert_called_once_with(None, dict(note=33, lowHz=3*k, highHz=4*k), 4*rate, .2, "aligned")
            for label in ("analytic", "stress"):
                self.assertEqual(report[label]["failures"], [])
                for row in report[label]["windows"].values():
                    self.assertLessEqual(row["identityRelativeL2"], 1e-12)
                    self.assertEqual(row["rawFoldBinHz"], rate-7*k)
                    self.assertEqual(row["sumBinHz"], 7*k)
                    self.assertEqual(row["differenceBinHz"], k)
            for row in report["analytic"]["windows"].values():
                self.assertAlmostEqual(row["outsideFraction"], .5, places=12)
                for field in ("sumAmplitude", "differenceAmplitude", "rawFoldAmplitude"):
                    self.assertAlmostEqual(row[field], .5, delta=1e-12)
                self.assertLessEqual(row["passRelativeError"], 1e-5)
                self.assertGreaterEqual(row["suppressionDb"], 100)
            json.dumps(report, allow_nan=False)

    def test_images_can_reinforce_or_cancel_at_fixed_outside_power(self):
        for sign in (-1, 1):
            samples = (.5*np.cos(100*PHASE) + .2*np.sin(200*PHASE) + .1*np.cos(300*PHASE)
                       + .25*np.cos((RATE-100)*PHASE) + sign*.25*np.cos((RATE+100)*PHASE))
            for window in folding.WINDOWS:
                row = folding.decompose(samples, RATE, window, TARGETS)
                self.assertLessEqual(row["identityRelativeL2"], 1e-12)
                self.assertAlmostEqual(row["outsidePower"], .0625, places=11)
                self.assertAlmostEqual(row["passPower"], .15, places=11)
                self.assertAlmostEqual(row["guardPower"], 0., places=11)
                targets = row["targets"]
                for name, projection in (("sum", [.5, 0]), ("difference", [0, -.2]), ("axial", [.1, 0])):
                    self.assertEqual(targets[name]["peakBinHz"], TARGETS[name])
                    np.testing.assert_allclose(targets[name]["directProjection"], projection, atol=1e-11)
                amplitude = .25*(1 + sign)
                np.testing.assert_allclose(targets["sum"]["foldedProjection"], [amplitude, 0], atol=1e-11)
                for measured in (row["foldedPassPower"], targets["sum"]["foldedPower"]):
                    self.assertAlmostEqual(measured, .5*amplitude**2, places=11)

    def test_noninteger_projection_matches_windowed_frame_ends(self):
        hz = 230.625
        samples = np.sin(hz*PHASE) + .42*np.sin((RATE-hz)*PHASE)
        t = np.arange(1, RATE+1)/RATE
        for name, exponent in (("hann", 1), ("hannSquared", 2)):
            window = (.5-.5*np.cos(2*np.pi*t))**exponent
            projection = 2*np.sum(window*samples[3::4]*np.exp(-2j*np.pi*hz*t))/window.sum()
            target = folding.decompose(samples, RATE, name, {"sum": hz})["targets"]["sum"]
            value = complex(*target["directProjection"]) + complex(*target["foldedProjection"])
            self.assertAlmostEqual(abs(value - projection), 0., delta=1e-12)

    def test_frame_end_comparison_includes_signed_zero(self):
        p = dict(note=33, targetsHz=TARGETS)
        taps = sum(np.sin(hz*PHASE) for hz in TARGETS.values())
        taps[3] = 0.
        for first in (0., -0.):
            base = taps[3::4].copy()
            base[0] = first
            with patch.object(folding.axial, "probe", side_effect=[(base, {}), (taps, {}), (2*taps, {})]) as probe:
                row = folding.measure_case(None, p, RATE, .2)
            self.assertEqual(probe.call_args_list, [call(None, p, RATE, .2, "aligned"),
                             call(None, p, RATE, .2, "substeps"), call(None, p, 4*RATE, .2, "aligned")])
            self.assertEqual(row["exactFrameEnds"], not np.signbit(first))
            self.assertEqual(row["failures"], ["frame-end-bits"] if np.signbit(first) else [])
            self.assertNotEqual(row["substeps"]["sha256"], row["fine"]["sha256"])
            json.dumps(row, allow_nan=False)

    def test_stress_rejects_mislocated_fold_without_a_level_limit(self):
        k = round(.075*RATE)
        for offset in (1, 2):
            samples = (.02*np.cos(k*PHASE) - .01*np.cos(7*k*PHASE)
                       + .2*np.cos((RATE-7*k+offset)*PHASE))
            report = folding.controls(samples, RATE, k, False)
            self.assertEqual(bool(report["failures"]), offset > 1)
            for row in report["windows"].values():
                self.assertEqual(row["foldErrorHz"], offset)

    def test_fir_group_delay_and_invalid_input(self):
        samples = np.zeros(4*RATE)
        samples[4*1000+3] = 1.
        raw, filtered = folding.filtered_pair(samples)
        self.assertEqual(len(raw), RATE-512)
        self.assertEqual(len(raw), len(filtered))
        self.assertEqual(raw.argmax(), 1000-256)
        self.assertEqual(raw.argmax(), filtered.argmax())
        for invalid in (samples[:-1], np.zeros_like(samples), np.full_like(samples, np.nan)):
            with self.assertRaises(ValueError):
                folding.decompose(invalid, RATE, "hann", TARGETS)


if __name__ == "__main__":
    unittest.main()
