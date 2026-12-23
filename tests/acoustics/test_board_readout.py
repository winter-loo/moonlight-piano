import unittest

import numpy as np

from tools.acoustics.board_readout import band_levels


class BoardReadout(unittest.TestCase):
    def test_stereo_power_is_preserved_for_even_and_odd_window_lengths(self):
        # One channel is DC, the other is a tone. A mono sum would shift
        # the reported levels by 3 dB and lose a cancelling stereo signal.
        for rate in (44100, 48000):
            for length in (rate // 5, rate // 5 + 1):
                t = np.arange(length) / rate
                stereo = np.column_stack((np.ones_like(t), np.sin(200 * np.pi * t)))
                levels = band_levels(stereo, rate)
                self.assertAlmostEqual(levels["below20HzDbfs"], 10*np.log10(.5), places=6)
                self.assertAlmostEqual(levels["from20HzDbfs"], 10*np.log10(.25), places=6)
                self.assertAlmostEqual(levels["rmsDbfs"], 10*np.log10(np.mean(stereo**2)))

    def test_nyquist_bin_has_no_mirror(self):
        wave = np.tile([1., -1.], 4800)
        levels = band_levels(np.column_stack((wave, -wave)), 48000)
        self.assertAlmostEqual(levels["from20HzDbfs"], 0., places=7)
        self.assertLess(levels["below20HzDbfs"], -150)

    def test_silence_and_invalid_windows(self):
        self.assertEqual(set(band_levels(np.zeros((9600, 2)), 48000).values()), {-300.})
        for x in (np.zeros(9600), np.zeros((9600, 1)), np.zeros((1, 2)),
                  np.full((9600, 2), np.nan)):
            with self.assertRaises(ValueError):
                band_levels(x, 48000)
