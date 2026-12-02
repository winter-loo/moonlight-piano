import unittest

import numpy as np

from tools.acoustics.teldex import stereo_levels


class StereoMeasurements(unittest.TestCase):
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
