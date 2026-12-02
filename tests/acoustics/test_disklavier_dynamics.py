import unittest

import numpy as np

from tools.acoustics.disklavier_dynamics import RATE, window_features


class StereoStrikeFeatures(unittest.TestCase):
    def test_opposite_channels_preserve_gain_and_centroid(self):
        time = np.arange(RATE // 10) / RATE
        tone = 0.1 * np.sin(2 * np.pi * 2000 * time)
        stereo = np.column_stack((tone, -tone))
        low = window_features(stereo)
        high = window_features(2 * stereo)
        self.assertAlmostEqual(low["rmsDbfs"], 10 * np.log10(0.1**2 / 2))
        self.assertAlmostEqual(high["rmsDbfs"] - low["rmsDbfs"], 20 * np.log10(2))
        self.assertAlmostEqual(low["centroidHz"], 2000, places=4)
        self.assertEqual(high["centroidHz"], low["centroidHz"])
