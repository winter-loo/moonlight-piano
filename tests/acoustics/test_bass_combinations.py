import io
import unittest

import numpy as np
import soundfile as sf

from tools.acoustics import bass_combinations as bc


def partials(f4=133.75):
    return dict(fundamental={"hz": 30.}, fit={"B": 0.},
                partials=[dict(index=3, hz=101.25), dict(index=4, hz=f4)])


def audio(frames, frequencies):
    t = np.arange(frames) / bc.RATE
    y = sum(np.cos(2*np.pi*t*f) for f in frequencies)
    return np.stack([y, -y], axis=1)


class BassCombinations(unittest.TestCase):
    def test_equal_mean_square_for_padded_background_and_full_stereo_signal(self):
        for length in (bc.FRAMES, bc.FRAMES//2):
            power = bc.spectrum(audio(length, [200]))
            self.assertAlmostEqual(power.sum(), 1., places=8)
            self.assertAlmostEqual(np.argmax(power)*bc.BIN, 200.)

    def test_stereo_sum_with_resolved_and_overlapping_lobes(self):
        for f4, ambiguous in [(133.75, False), (138.75, True)]:
            spectrum = bc.spectrum(audio(bc.FRAMES, [101.25, f4, 101.25+f4]))
            report = bc.screen(spectrum, np.full_like(spectrum, 1e-12), partials(f4))
            self.assertEqual(len(report["lines"]), 18)
            line = report["lines"][0]
            self.assertAlmostEqual(line["target"]["peakHz"], 101.25+f4, delta=bc.BIN/2)
            self.assertEqual(line["failures"], ["transverse-overlap"] if ambiguous else [])
            self.assertEqual(report["lines"][2]["failures"], ["missing-parent"])

    def test_screen_rejects_low_contrast_shifts_and_missing_peaks(self):
        spectrum = bc.spectrum(audio(bc.FRAMES, [101.25, 133.75, 235., 250.]))
        line = bc.screen(spectrum, spectrum, partials())["lines"][0]
        for reason in ["lower-low-contrast", "upper-low-contrast", "target-low-contrast", "shifted-control"]:
            self.assertIn(reason, line["failures"])
        empty = np.zeros_like(spectrum)
        line = bc.screen(empty, empty, partials())["lines"][0]
        self.assertIn("target-no-peak", line["failures"])
        self.assertIsNone(line["target"]["overBackgroundDb"])

    def test_reject_incomplete_nonfinite_or_released_windows(self):
        recorded = io.BytesIO()
        sf.write(recorded, audio(bc.FRAMES, [200])*.1, bc.RATE, format="WAV")
        recorded.seek(0)
        with sf.SoundFile(recorded) as stream:
            for start, end in [(0, bc.FRAMES-1), (1, bc.FRAMES+1), (-1, bc.FRAMES)]:
                with self.assertRaises(ValueError):
                    bc.window(stream, start, bc.FRAMES, end)
        for bad in [np.ones((bc.FRAMES, 1)), np.full((bc.FRAMES, 2), np.nan)]:
            with self.assertRaises(ValueError):
                bc.spectrum(bad)

    def test_repeated_measurements_do_not_count_as_independent_strikes(self):
        windows = [dict(note=n, velocity=v, detector=d, shiftSeconds=s,
                        lines=[dict(order=o, kind=k, failures=[] if v in (49, 80) else ["overlap"])
                               for o in bc.ORDERS for k in bc.TYPES])
                   for n in bc.NOTES for v in bc.VELOCITIES for d in range(3) for s in bc.SHIFTS]
        self.assertTrue(bc.summarize(windows)["groups"][0]["followUp"])
        windows[0]["lines"][0]["failures"].append("shifted-control")
        self.assertFalse(bc.summarize(windows)["groups"][0]["followUp"])
        for invalid in [windows[:-1], [*windows[:-1], windows[0]]]:
            with self.assertRaises(ValueError):
                bc.summarize(invalid)
