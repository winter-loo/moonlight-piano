from hashlib import sha256
import json
import runpy
import unittest

import numpy as np

from tools.acoustics.radiation_trial import BASE
from tools.acoustics.unison_decay import GROUPS, envelope, summarize


build = runpy.run_path(str(BASE.with_name("radiation_trial.py")))["build"]


class UnisonSpacing(unittest.TestCase):
    def test_only_three_string_offsets_and_id_change(self):
        original = build().decode("ascii").splitlines()
        candidate = build(unison=True).decode("ascii").splitlines()
        self.assertEqual(len(original), len(candidate))
        offsets = {}
        for old, new in zip(original, candidate):
            if old.startswith("instrument_id="):
                self.assertTrue(new.startswith("instrument_id="))
                self.assertNotEqual(old, new)
            elif old.startswith("course="):
                note, cents, rest = old.removeprefix("course=").split(",", 2)
                if int(note) < 52:
                    self.assertEqual(old, new)
                    continue
                self.assertTrue(new.startswith("course="))
                new_note, new_cents, new_rest = new.removeprefix("course=").split(",", 2)
                self.assertEqual((note, rest), (new_note, new_rest))
                offsets.setdefault(int(note), []).append((float(cents), float(new_cents)))
            else:
                self.assertEqual(old, new)

        self.assertEqual(list(offsets), list(range(52, 109)))
        for note, courses in offsets.items():
            with self.subTest(note=note):
                self.assertEqual(len(courses), 3)
                old, new = np.array(courses).T
                self.assertAlmostEqual(new.mean(), 0.0)
                self.assertAlmostEqual(new[2] - new[0], 0.62 * (old[2] - old[0]))
                self.assertAlmostEqual((new[1] - new[0]) / (new[2] - new[1]), 0.64 / 1.36)


class UnisonDecay(unittest.TestCase):
    def test_evidence_covers_both_packs_and_all_strikes(self):
        path = BASE.parents[2] / "docs/audio/evidence/full-keyboard/unison-decay.json"
        measured = json.loads(path.read_bytes())
        rows = measured["centralDecayDb"]
        self.assertEqual([(r["group"], r["note"], r["velocity"]) for r in rows],
                         [(name, *pair) for name, pairs in GROUPS.items() for pair in pairs])
        for arm in ("baseline", "trial"):
            self.assertEqual(measured["packSha256"][arm],
                             sha256(build(unison=arm == "trial")).hexdigest())
            for name in GROUPS:
                errors = [np.asarray(row[arm]["decayDb"]) - row["recordedDb"]
                          for row in rows if row["group"] == name]
                np.testing.assert_allclose(np.mean(np.abs(errors), axis=(0, 1)),
                                           measured["meanAbsoluteErrorDb"][name][arm][1], atol=.0002)

    def test_average_keeps_shifts_and_bands_separate(self):
        errors = np.zeros((2, 3, 4, 2))
        errors[:, 1, 0, 0] = [-8, 8]
        errors[0, 2, :, 1] = -6
        np.testing.assert_allclose(summarize(errors), [[0, 0], [2, 0], [0, 3]])

    def test_stereo_band_power_relative_to_early_hold(self):
        rate = 48000
        time = np.arange(round(1.45 * rate)) / rate
        windows = [(0.10, 0.25), (0.40, 0.60), (0.70, 0.90), (1.00, 1.20), (1.25, 1.40)]
        gains = np.array([(1, 1), (1, 0.5), (0.5, 1), (0.25, 0.25), (0.5, 0.125)])
        mono = np.zeros_like(time)
        for (start, end), (low, high) in zip(windows, gains):
            span = slice(round(start * rate), round(end * rate))
            phase = 2 * np.pi * 440 * time[span]
            mono[span] = low * np.sin(phase) + high * np.sin(4 * phase)
        result = envelope(np.column_stack((mono, -mono)), rate, 69)
        power = gains[1:] ** 2
        expected = 10 * np.log10(np.column_stack((power.mean(axis=1), power[:, 1])))
        self.assertEqual(result.shape, (4, 2))
        np.testing.assert_allclose(result, expected, atol=1e-5)

    def test_reject_missing_or_silent_windows(self):
        truncated = np.random.default_rng(0).normal(size=(66000, 2))
        for samples in (truncated[:0], truncated, np.zeros((72000, 2))):
            with self.subTest(frames=len(samples)), self.assertRaises(ValueError):
                envelope(samples, 48000, 69)
