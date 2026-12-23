from hashlib import sha256
import json
import runpy
import unittest
from zipfile import ZipFile

import numpy as np

from tools.acoustics import attack_trial, partial_spacing as spacing


class PartialSpacing(unittest.TestCase):
    def test_registered_comparison_rebuilds_the_pair_and_checks_the_independent_renders(self):
        root = attack_trial.BASE.parent
        archive = root.parents[1] / "docs/audio/evidence/full-keyboard/loaded-spacing.zip"
        with ZipFile(archive) as z:
            data = json.loads(z.read("spacing.json"))
            attack = json.loads(z.read("uniform-attack.json"))
            release = json.loads(z.read("uniform-release.json"))
        build = runpy.run_path(str(root / "loaded_trial.py"))["build"]
        packs = {k: build(k) for k in ("uniform", "loaded")}
        dispersion = spacing.paired_dispersions(**packs)
        hashes = {k: sha256(p).hexdigest() for k, p in packs.items()}
        self.assertEqual(data["packSha256"], hashes)
        self.assertEqual(attack["packSha256"]["trial"], hashes["uniform"])
        self.assertEqual(release["packSha256"]["trial"], hashes["uniform"])
        self.assertEqual(data["inputSha256"], attack["inputSha256"])
        self.assertEqual(data["windowSeconds"], list(spacing.WINDOW))
        self.assertEqual(data["fftSize"], spacing.FFT_SIZE)
        self.assertEqual(data["velocity"], spacing.VELOCITY)
        strikes = {r["midiNote"]: r["trial"]["floatWavSha256"]
                   for group in attack["groups"].values() for r in group["rows"]
                   if r["velocity"] == spacing.VELOCITY}
        self.assertEqual([f["note"] for f in data["files"]], list(spacing.NOTES))
        for f in data["files"]:
            self.assertEqual(f["floatWavSha256"]["uniform"], strikes[f["note"]])
        for group in attack["groups"].values():
            self.assertEqual(attack_trial.summarize(group["rows"], "trial"),
                             group["meanAbsoluteErrors"]["trial"])
        for row in release["rows"]:
            self.assertLessEqual(abs(row["trial"]["releasedMinusHeldDb"]
                                     - row["recorded"]["releasedMinusHeldDb"]), 2.)
        self.assertLess(max(b["peak"] for b in release["trialBursts"]), .98)
        windows = data["alignments"]
        self.assertEqual([w["shiftSeconds"] for w in windows], list(spacing.SHIFTS))
        for window in windows:
            rows = window["rows"]
            self.assertEqual([r["note"] for r in rows], list(spacing.NOTES))
            for r in rows:
                self.assertEqual(r["dispersion"], dispersion[r["note"]])
            result = spacing.summarize(rows)
            self.assertEqual(result, window["summary"])
            self.assertEqual(result["missingFundamental"], [32])
            for metric in ("meanAbsoluteCents", "medianAbsoluteCents", "countAtLeastTwentyFive"):
                self.assertLess(result[metric][1], result[metric][0])
        self.assertEqual(windows[1]["summary"]["commonOrders"], 153)

    def test_peak_interpolation_resolves_stretched_orders_and_rejects_a_weak_line(self):
        b = .0003
        t = np.arange(round(.62*spacing.RATE_MODEL)) / spacing.RATE_MODEL
        x = np.zeros_like(t)
        for n, cents, amplitude in ((1, 2., .25), (2, -6., .13), (3, 10., .0001), (4, 13., .04)):
            target = n*440*np.sqrt((1 + b*n*n)/(1 + b))
            x += amplitude*np.sin(2*np.pi*target*2**(cents/1200)*t)
        for shift in spacing.SHIFTS:
            # Anti-phase channels would cancel in a mono fold-down.
            found = spacing.peaks(np.column_stack((x, -x)), 69, b, shift)
            self.assertEqual(set(found), {"1", "2", "4"})
            for order, cents in (("1", 2.), ("2", -6.), ("4", 13.)):
                self.assertAlmostEqual(found[order]["cents"], cents, delta=.01)
        for invalid in (np.zeros((30000, 2)), np.full((30000, 2), np.nan), x[:, None], x[:4000]):
            with self.assertRaises(ValueError):
                spacing.peaks(invalid, 69, b)

    def test_excess_spacing_removes_key_tuning_and_counts_missing_orders(self):
        def spectrum(*offsets):
            return {str(i+1): dict(cents=v) for i, v in enumerate(offsets) if v is not None}

        rows = [
            dict(note=36, reference=spectrum(4, 7, 9, 12), uniform=spectrum(-4, -31, 15, 22),
                 loaded=spectrum(10, 13, 13, None)),
            dict(note=40, reference=spectrum(None, 2), uniform=spectrum(2, 3), loaded=spectrum(1, 3)),
        ]
        summary = spacing.summarize(rows)
        self.assertEqual(summary["commonOrders"], 2)
        self.assertEqual(summary["notes"][0]["orders"], [2, 3])
        self.assertEqual(summary["missingFundamental"], [40])
        self.assertEqual(summary["missingReferencePeaks"], {"uniform": 0, "loaded": 1})
        self.assertEqual(summary["meanAbsoluteCents"], [22., 1.])
        self.assertEqual(summary["countAtLeastTen"], [2, 0])
        self.assertEqual(summary["countAtLeastTwentyFive"], [1, 0])
        with self.assertRaises(ValueError):
            spacing.summarize(rows[1:])

    def test_control_pair_rejects_changes_to_dispersion_or_gain(self):
        base = b"instrument_id=first\nstring=24,0,0.0001,1\ngain=1\n"
        trial = base.replace(b"first", b"second") + spacing.LAW.encode() + b"\n"
        self.assertEqual(spacing.paired_dispersions(base, trial), {24: .0001})
        for changed in (base, trial.replace(b"0.0001", b"0.0002"), trial.replace(b"gain=1", b"gain=2")):
            with self.assertRaises(ValueError):
                spacing.paired_dispersions(base, changed)
