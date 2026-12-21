import unittest

import numpy as np

from tools.acoustics.receiver_transfer import stereo_measurement, stereo_metrics, trace_metrics


class ReceiverTransfer(unittest.TestCase):
    def test_mechanical_readings_use_the_driver_input_and_block_end_times(self):
        t = np.zeros((750, 8))
        t[:, 0] = np.arange(1, 751) * 96
        t[50:, 1] = 2
        t[50:, 6] = 1
        t[374, 4] = .2
        t[375:725, 4] = .02
        t[725, 4] = .2
        t[-1, 5] = -.125
        measured = trace_metrics(t, True)
        self.assertAlmostEqual(measured["receiverMaxDb"], -10)
        self.assertAlmostEqual(measured["receiverTailOverInputDb"], -20)
        self.assertEqual(measured["receiverNetWorkJ"], -.125)
        with self.assertRaises(ValueError):
            trace_metrics(t, False)
        for i, j, bad in [(49, 4, .01), (50, 0, 5000), (120, 2, -1), (-1, 5, np.nan)]:
            broken = t.copy()
            broken[i, j] = bad
            with self.assertRaises(ValueError):
                trace_metrics(broken, True)

    def test_stereo_difference_is_distinct_from_the_receiver_energy(self):
        f = np.arange(72000) / 48000
        wave = np.sin(2 * np.pi * 600 * f)
        x = np.column_stack((wave, -wave))
        x[:4800] = 0
        self.assertEqual(stereo_metrics(x, x), [None] * 3)
        np.testing.assert_allclose(stereo_metrics(x, x*.99), [-40.] * 3, atol=.001)
        report = stereo_measurement(x, x*.99)
        self.assertAlmostEqual(report["driverDbfs"], 10*np.log10(.5), places=3)
        quieter = stereo_measurement(x/2, x*.99/2)
        self.assertEqual(report["deltaOverDriverDb"], quieter["deltaOverDriverDb"])
        self.assertAlmostEqual(quieter["driverDbfs"] - report["driverDbfs"], 20*np.log10(.5))
        for invalid in (x[:-1], np.zeros_like(x), np.ones_like(x), x[:, :1]):
            with self.assertRaises(ValueError):
                stereo_metrics(invalid, x)
