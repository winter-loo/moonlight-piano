import unittest

import numpy as np

from tools.acoustics.teldex import level_comparison, stereo_levels


class StereoMeasurements(unittest.TestCase):
    def test_known_stereo_gain_survives_paired_window_trims(self):
        rng = np.random.default_rng(42)
        rim = rng.normal(0, .02, size=(2000, 2))
        rear = rim * .5
        for region in (slice(None), slice(100, None), slice(None, -100)):
            report = level_comparison(rim[region], rear[region])
            self.assertAlmostEqual(report["rearMinusRimRmsDb"], 20 * np.log10(.5))
            self.assertAlmostEqual(report["rim"]["interchannelCorrelation"], report["rear"]["interchannelCorrelation"])
            self.assertAlmostEqual(report["rim"]["monoFoldRelativePowerDb"], report["rear"]["monoFoldRelativePowerDb"])

    def test_mono_sum_and_cancellation_keep_the_original_channel_gain(self):
        signal = np.array([-.5, .5, -.5, .5])
        same = stereo_levels(np.column_stack((signal, signal)))
        self.assertAlmostEqual(same["stereoRmsDbfs"], 20 * np.log10(.5))
        self.assertAlmostEqual(same["monoFoldRelativePowerDb"], 0)
        self.assertAlmostEqual(same["interchannelCorrelation"], 1)
        opposite = stereo_levels(np.column_stack((signal, -signal)))
        self.assertTrue(opposite["monoFoldSilent"])
        self.assertIsNone(opposite["monoFoldRelativePowerDb"])
        self.assertAlmostEqual(opposite["interchannelCorrelation"], -1)
