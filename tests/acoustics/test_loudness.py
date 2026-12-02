import unittest

import numpy as np

from tools.acoustics.loudness import integrated_loudness


class LoudnessTests(unittest.TestCase):
    def test_calibration_and_front_channel_energy(self):
        for rate in (44100, 48000, 96000):
            with self.subTest(rate=rate):
                tone = 0.1 * np.sin(2 * np.pi * 997 * np.arange(rate * 2) / rate)
                mono = integrated_loudness(tone[:, None], rate)
                self.assertAlmostEqual(mono['integratedLufs'], -23.01, delta=0.05)
                stereo = integrated_loudness(np.column_stack((tone, -tone)), rate)
                self.assertAlmostEqual(stereo['integratedLufs'] - mono['integratedLufs'],
                                       10 * np.log10(2), places=8)
                self.assertEqual(mono['includedBlocks'], 17)

    def test_gates_and_incomplete_windows(self):
        rate = 48000
        t = np.arange(4 * rate) / rate
        tone = (0.1 * np.sin(2 * np.pi * 997 * t))[:, None]
        quiet = tone / 100
        joined = np.vstack((tone, quiet))
        result = integrated_loudness(joined, rate)
        self.assertEqual(result['gatingBlocks'], 77)
        self.assertEqual(result['includedBlocks'], 40)
        self.assertTrue(-23.3 < result['integratedLufs'] < -23.0)
        tail = np.ones((rate // 10 - 1, 1))
        self.assertEqual(result, integrated_loudness(np.vstack((joined, tail)), rate))
        self.assertIsNone(integrated_loudness(tone / 1000, rate)['integratedLufs'])
        self.assertIsNone(integrated_loudness(tone[:19199], rate)['integratedLufs'])
        self.assertEqual(integrated_loudness(tone[:19200], rate)['gatingBlocks'], 1)
        self.assertIsNone(integrated_loudness(np.tile(tone, (1, 3)), rate)['integratedLufs'])

    def test_frequency_weighting_against_independent_meter(self):
        # FFmpeg 8.1.1 ebur128 final integrated readings for two-second mono sines.
        for rate, bass, treble in ((44100, -25.484, -18.090), (48000, -25.484, -18.090),
                                   (96000, -25.513, -18.120)):
            for hz, expected in ((55, bass), (6000, treble)):
                with self.subTest(rate=rate, hz=hz):
                    t = np.arange(2 * rate) / rate
                    tone = (0.12 * np.sin(2 * np.pi * hz * t))[:, None]
                    self.assertAlmostEqual(integrated_loudness(tone, rate)['integratedLufs'],
                                           expected, delta=0.02)
