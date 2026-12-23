from copy import deepcopy
import unittest

import numpy as np

from tools.acoustics import held_spectrum as s


class HeldSpectrum(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.trigger = s.RATE // 2
        t = np.arange(2 * s.RATE) / s.RATE
        a = np.sin(2 * np.pi * 400 * t)
        b = np.sin(2 * np.pi * 3000 * t)
        # Opposite signs at 3 kHz cancel in mono.
        y = np.column_stack((a + b, a - b)) * .1
        cls.played = np.pad(y, ((cls.trigger, 0), (0, 0)))

    def test_power_of_the_inverted_band_is_preserved(self):
        observations = s.spectrum(self.played, self.trigger, recorded=True)
        matrix = s.matrix(observations)
        self.assertEqual(matrix.shape, (3, 8, 6))
        for band in (1, 4):
            np.testing.assert_allclose(matrix[:, :, band], 10*np.log10(.5), atol=1e-6)
        mono = self.played.mean(axis=1)
        rows = s.spectrum(np.column_stack((mono, mono)), self.trigger, recorded=False)
        np.testing.assert_allclose(s.matrix(rows)[:, :, 1], 0., atol=1e-6)

    def test_noisy_band_is_unresolved_and_remains_in_total_power(self):
        noisy = self.played.copy()
        noisy[:self.trigger] = noisy[self.trigger:2*self.trigger]
        # Pre-trigger noise is at 3 kHz only.
        side = (noisy[:self.trigger, 0] - noisy[:self.trigger, 1]) / 2
        noisy[:self.trigger] = np.column_stack((side, -side))
        rows = s.spectrum(noisy, self.trigger, recorded=True)
        observed = s.matrix(rows)
        self.assertTrue(np.isnan(observed[:, :, 4]).all())
        np.testing.assert_allclose(observed[:, :, 1], 10*np.log10(.5), atol=1e-6)

    def test_reject_incomplete_windows_and_silence(self):
        for signal, trigger in [(self.played, 400), (self.played[:s.RATE], self.trigger),
                                (np.zeros_like(self.played), self.trigger),
                                (self.played[:, 0], self.trigger)]:
            with self.assertRaises(ValueError):
                s.spectrum(signal, trigger, recorded=True)
        bad = self.played.copy()
        bad[-1] = np.nan
        with self.assertRaises(ValueError):
            s.spectrum(bad, self.trigger, recorded=False)

    def test_all_takes_and_all_offsets_are_required(self):
        sample = s.spectrum(self.played, self.trigger, recorded=True)
        def take(number):
            return dict(take=number, spectrum=deepcopy(sample))
        refs = [dict(note=n, takes=[take(v) for v in s.plath.TAKES]) for n in s.NOTES]
        trial = [dict(note=n, spectrum=deepcopy(sample)) for n in s.NOTES]
        refs[0]["takes"][2]["spectrum"][0]["shareDb"][2][4] = None
        trial[0]["spectrum"][2]["shareDb"][3][4] = None
        band = s.summarize(refs, trial)[0]["bands"][4]
        self.assertEqual(band["count"], 6)
        self.assertEqual(band["maeDb"], 0.)
        self.assertEqual(band["modelMinusMedianDb"][2:4], [None, None])
        for broken in (trial[:-1], trial[::-1], [trial[0]] + trial[0:-1]):
            with self.assertRaises(ValueError):
                s.summarize(refs, broken)
        refs[0]["takes"].pop()
        with self.assertRaises(ValueError):
            s.summarize(refs, trial)

    def test_power_and_offset_validation(self):
        sample = s.spectrum(self.played, self.trigger, recorded=False)
        with self.assertRaises(ValueError):
            s.matrix(sample[::-1])
        sample[1]["shareDb"][0] = [-1.]*6
        with self.assertRaises(ValueError):
            s.matrix(sample)
