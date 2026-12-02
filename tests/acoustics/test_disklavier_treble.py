import unittest

import numpy as np

from tools.acoustics.disklavier_treble import RATE, window_levels


class FundamentalBandLevel(unittest.TestCase):
    def test_sums_antiphase_fundamental_without_counting_upper_partial(self):
        t = np.arange(RATE//5) / RATE
        fundamental = 0.1*np.sin(2*np.pi*2000*t)
        overtone = 0.2*np.sin(2*np.pi*4000*t)
        result = window_levels(np.column_stack((fundamental+overtone, -fundamental+overtone)), 2000)
        self.assertAlmostEqual(result["rmsDbfs"], 10*np.log10((0.1**2+0.2**2)/2))
        self.assertAlmostEqual(result["fundamentalBandDbfs"], 10*np.log10(0.1**2/2), places=6)
