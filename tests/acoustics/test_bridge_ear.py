import unittest

import numpy as np

from tools.acoustics.bridge_ear import FREQUENCIES, bridge_ear_response


class BridgeEarTests(unittest.TestCase):
    def test_known_pressure_gain_phase_and_weak_harmonics_at_all_native_rates(self):
        for rate in (44100, 48000, 50000):
            phase = 2*np.pi*FREQUENCIES[0]*np.arange(rate//2)/rate
            source = np.cos(phase)
            channels = np.column_stack((source, 2*source, .5*np.cos(phase+.7)))
            for window in bridge_ear_response(channels, rate, 0):
                row = window["rows"][0]
                self.assertTrue(row["left"]["supported"] and row["right"]["supported"])
                self.assertAlmostEqual(row["left"]["gainDb"], 20*np.log10(2), places=5)
                self.assertAlmostEqual(row["right"]["phaseRad"], .7, places=4)
                self.assertAlmostEqual(row["rightMinusLeftDb"], 20*np.log10(.25), places=3)
                self.assertFalse(any(h["left"]["supported"] for h in window["rows"][1:]))

    def test_quiet_input_has_no_transfer_or_phase(self):
        result = bridge_ear_response(np.zeros((24000, 3)), 48000, 0)
        for window in result:
            for row in window["rows"]:
                self.assertFalse(row["left"]["supported"])
                self.assertIsNone(row["right"]["phaseRad"])
                self.assertNotIn("rightMinusLeftDb", row)

    def test_note_selects_the_bass_or_treble_harmonic_grid(self):
        rate = 48000
        for ratio in (.25, 4.):
            frequencies = FREQUENCIES * ratio
            source = np.cos(2*np.pi*frequencies[0]*np.arange(rate//2)/rate)
            data = np.column_stack((source, source, -source))
            for window in bridge_ear_response(data, rate, 0, frequencies):
                row = window["rows"][0]
                self.assertEqual(row["hz"], frequencies[0])
                self.assertTrue(row["right"]["supported"])
                self.assertAlmostEqual(abs(row["rightMinusLeftPhaseRad"]), np.pi)
