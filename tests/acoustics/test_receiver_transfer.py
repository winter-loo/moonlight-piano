from pathlib import Path
import tempfile
import unittest

import numpy as np

from tools.acoustics.receiver_transfer import (
    partial_metrics, stereo_measurement, stereo_metrics, tail_bands, trace_metrics,
)


class ReceiverTransfer(unittest.TestCase):
    def test_order_energy_sums_and_open_left_block_windows(self):
        totals = np.zeros((750, 8))
        totals[:, 0] = np.arange(1, 751) * 96
        totals[:, 2] = 3.
        totals[374, 4] = 100.
        totals[375:725, 4] = 4.
        totals[725, 4] = 100.
        orders = np.column_stack((totals[:, 0], np.ones(750), np.full(750, 2.), totals[:, 4]))
        header = "endFrame,driverH1J,driverH2J,receiverH1J"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "orders.csv"
            np.savetxt(path, orders, delimiter=",", header=header, comments="")
            result = partial_metrics(path, totals)
            self.assertEqual([w["shiftMs"] for w in result["rows"]], [-5, 0, 5]*3)
            early, middle, late = result["rows"][6:]
            self.assertEqual(middle["driverMeanJ"], [1., 2.])
            self.assertEqual(middle["receiverMeanJ"], [4.])
            for nearby in (early, late):
                self.assertGreater(nearby["receiverMeanJ"][0], 4.)
            for i, j, bad in ((0, 0, 0.), (58, 1, 1.5), (100, 1, -1.), (320, 3, np.nan)):
                altered = orders.copy()
                altered[i, j] = bad
                np.savetxt(path, altered, delimiter=",", header=header, comments="")
                with self.assertRaises(ValueError):
                    partial_metrics(path, totals)
            np.savetxt(path, orders, delimiter=",", header=header.replace("H2", "H3"), comments="")
            with self.assertRaises(ValueError):
                partial_metrics(path, totals)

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

    def test_difference_bands_preserve_opposite_channels_and_off_band_power(self):
        phase = 2*np.pi*np.arange(72000)/48000
        wave = np.sin(440*phase) + .5*np.sin(880*phase) + .5*np.sin(700*phase)
        delta = np.column_stack((wave, -wave))
        rows = tail_bands(delta, 69)["rows"]
        self.assertEqual([r["shiftMs"] for r in rows], [-5, 0, 5]*2)
        self.assertEqual([r["windowFrames"] for r in rows], [[24000, 36000]]*3 + [[36000, 69600]]*3)
        for row in rows:
            self.assertAlmostEqual(row["deltaDbfs"], 10*np.log10(.75), places=6)
            np.testing.assert_allclose(row["powerFractions"], [2/3, 1/6, 0., 0.], atol=1.e-7)
        for invalid in (delta[:-1], delta[:, :1], delta*np.nan):
            with self.assertRaises(ValueError):
                tail_bands(invalid, 69)
        for note in (20, 109):
            with self.assertRaises(ValueError):
                tail_bands(delta, note)

    def test_spectrum_option_reports_silence_and_two_distinct_windows(self):
        phase = 2*np.pi*np.arange(72000)/48000
        driver = np.column_stack((np.sin(220*phase), np.cos(220*phase)))
        driver[:4800] = 0.
        self.assertNotIn("tailBands", stereo_measurement(driver, driver))
        for r in stereo_measurement(driver, driver, 69)["tailBands"]["rows"]:
            self.assertEqual(r["powerFractions"], [None]*4)
            self.assertIsNone(r["deltaDbfs"])
        response = np.where(np.arange(len(phase)) < 36000, np.sin(440*phase), np.sin(1320*phase))
        response[:12000] = 0.
        result = stereo_measurement(driver, driver + response[:, None], 69)
        bands = result["tailBands"]
        self.assertEqual(bands["receiverHz"], 440.)
        self.assertGreater(bands["rows"][1]["powerFractions"][0], .99999)
        self.assertGreater(bands["rows"][4]["powerFractions"][2], .99999)
        for row, relative in zip(bands["rows"][3:], result["deltaOverDriverDb"], strict=True):
            self.assertAlmostEqual(row["deltaDbfs"] - result["driverDbfs"], relative)
