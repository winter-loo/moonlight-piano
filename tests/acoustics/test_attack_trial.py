from hashlib import sha256
import json
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

import numpy as np

from tools.acoustics import attack_trial as trial
from tools.acoustics import keyboard_balance as balance


SCRIPT = trial.BASE.with_name("attack_trial.py")
BUILD = runpy.run_path(str(SCRIPT))["build"]
RESONANCE = runpy.run_path(str(trial.BASE.with_name("radiation_trial.py")))["build"](resonance=True)


def field(data, name):
    return [line.split("=", 1)[1] for line in data.decode("ascii").splitlines()
            if line.startswith(name + "=")]


class ContactControls(unittest.TestCase):
    def test_controls_keep_their_independent_variables(self):
        felt, board = BUILD("felt"), BUILD("board")
        for name in ("course", "unison_ports", "board_ports", "unison_width"):
            original = field(RESONANCE, name)
            self.assertTrue(original)
            for variant in trial_packs().values():
                self.assertEqual(field(variant, name), original)
        for name in ("board_mode", "board_output_gain", "partial", "output_gain", "damper"):
            self.assertEqual(field(felt, name), field(RESONANCE, name))
        for name in ("felt", "string", "damper"):
            self.assertEqual(field(board, name), field(RESONANCE, name))
        self.assertNotEqual(field(felt, "felt"), field(RESONANCE, "felt"))
        self.assertEqual(len(field(board, "partial")), 16)
        self.assertEqual(len(field(board, "board_mode")), 212)
        for pack in (felt, board):
            self.assertFalse(field(pack, "hammer_radiation_mode"))

    def test_contact_ablation_removes_only_the_readout(self):
        on = BUILD().decode("ascii").splitlines()
        off = BUILD("without-contact-radiation").decode("ascii").splitlines()
        self.assertEqual([line for line in on[2:] if not line.startswith("hammer_radiation_mode=")],
                         off[2:])
        for variant in ("combined", "balanced"):
            pack = BUILD(variant)
            modes = np.array([np.fromstring(row, sep=",") for row in field(pack, "hammer_radiation_mode")])
            self.assertEqual(modes.shape, (40, 92))
            self.assertTrue(np.all(np.isfinite(modes)))
            self.assertTrue(np.all(np.diff(modes[:, 0]) > 0))
            self.assertTrue(np.all((.001 <= modes[:, 1]) & (modes[:, 1] <= 1)))
            self.assertLessEqual(np.max(abs(modes[:, 2:4])), .001)
            self.assertLessEqual(np.max(abs(modes[:, 4:])), 1)
            counts = np.fromstring(field(pack, "partial_counts")[0], sep=",")
            self.assertEqual(len(counts), 88)
            self.assertTrue(np.all(counts[:24] == 24) and np.all(counts[33:] == 16))
            self.assertTrue(np.all(np.diff(counts) <= 0))

    def test_normalizing_pressure_weights_preserves_reciprocal_mobility(self):
        def coupling(variant):
            rows = np.array([np.fromstring(row, sep=",") for row in field(BUILD(variant), "board_mode")])
            self.assertEqual(rows.shape, (212, 93))
            self.assertLessEqual(np.max(abs(rows[:, 3:])), 1)
            self.assertTrue(np.all(rows[:, 2] > 0))
            return rows[:, :2], rows[:, 5:] / np.sqrt(rows[:, 2:3])

        first, original = coupling("combined")
        second, updated = coupling("balanced")
        np.testing.assert_array_equal(first, second)
        np.testing.assert_allclose(original, updated, rtol=2e-11)

    def test_generator_refuses_unknown_variant_or_overwrite(self):
        with self.assertRaises(ValueError):
            BUILD("unknown")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pack.mlpiano"
            cmd = [sys.executable, str(SCRIPT), "--output", str(path), "--variant", "balanced"]
            subprocess.run(cmd, check=True)
            self.assertEqual(path.read_bytes(), BUILD("balanced"))
            path.write_bytes(b"reserved")
            self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
            self.assertEqual(path.read_bytes(), b"reserved")


def trial_packs():
    return {"resonance": RESONANCE, **{name: BUILD(name) for name in runpy.run_path(str(SCRIPT))["VARIANTS"]}}


class AttackMeasurements(unittest.TestCase):
    def test_temporal_landmarks_and_spectral_distances_do_not_follow_gain(self):
        for rate in (44100, 48000):
            start = round(.010*rate)
            time = (np.arange(round(rate*.63)) - start) / rate
            x = np.column_stack((np.sin(2*np.pi*440*time), .6*np.cos(2*np.pi*440*time)))
            x[time < .003] *= 0
            x[(time >= .003) & (time < .010)] *= .25
            x[time >= .3] *= .5
            readings = trial.shifted(x, rate, start, 69)
            self.assertEqual(len(readings), 3)
            self.assertEqual(readings[1]["riseMs"], 7)
            self.assertAlmostEqual(readings[1]["lateToBodyDb"], -6.0206, places=3)
            self.assertAlmostEqual(readings[1]["body"]["centroidHz"], 440., places=2)
            for ref, scaled in zip(readings, trial.shifted(x * .25, rate, start, 69)):
                self.assertAlmostEqual(sum(ref["attack"]["bandShares"]), 1)
                self.assertAlmostEqual(ref["bodyDb"] - scaled["bodyDb"], 12.0412, places=3)
                self.assertLess(max(trial.errors(ref, scaled).values()), 1e-8)

    def test_reject_invalid_windows_and_silent_spectra(self):
        x = np.ones((30000, 2))
        for samples, onset in [(x, 0), (x, 5000), (x[:, 0], 480), (x * np.nan, 480),
                               (np.zeros_like(x), 480)]:
            with self.assertRaises(ValueError):
                trial.shifted(samples, 48000, onset, 60)

    def test_mono_fold_and_adjacent_step_use_sample_power(self):
        x = np.ones((6000, 2))
        self.assertEqual(balance.levels(x)["monoLossDb"], 0)
        x[:, 1] = 0
        self.assertAlmostEqual(balance.levels(x)["monoLossDb"], 3.0103, places=4)
        rows = [dict(midiNote=n, **balance.levels(x*k), maxSystemBalanceErrorJ=0)
                for n, k in [(21, 1), (22, .5), (23, .5)]]
        result = balance.summarize(rows, 21, 23)
        self.assertEqual(result["stereoDb"]["fromNote"], 21)
        self.assertAlmostEqual(result["stereoDb"]["maxStepDb"], 6.0206, places=4)
        with self.assertRaises(ValueError):
            balance.summarize(rows[::2], 21, 23)


class RecordedAttackEvidence(unittest.TestCase):
    def test_evidence_covers_both_candidates_and_all_shifts(self):
        folder = trial.BASE.parents[2] / "docs/audio/evidence/full-keyboard"
        with ZipFile(folder / "attack-radiation.zip") as archive:
            report = json.loads(archive.read("attack.json"))
            packs = {key: sha256(data).hexdigest() for key, data in trial_packs().items()}
            self.assertEqual(report["packSha256"], packs)
            self.assertEqual(report["shiftsMs"], list(trial.SHIFTS_MS))
            self.assertEqual(report["role"], "calibration")
            for name, notes in trial.NOTES.items():
                group = report["groups"][name]
                pairs = [(r["midiNote"], r["velocity"]) for r in group["rows"]]
                self.assertEqual(pairs, [(n, v) for n in notes for v in trial.VELOCITIES])
                expected = set(packs) if name == "development" else {"resonance", "combined", "balanced"}
                self.assertEqual(set(group["meanAbsoluteErrors"]), expected)
                for arm, stats in group["meanAbsoluteErrors"].items():
                    self.assertEqual(stats, trial.summarize(group["rows"], arm))
            for arm in ("combined", "balanced"):
                for test in ("release", "bands", "balance", "decay"):
                    data = json.loads(archive.read(f"{arm}-{test}.json"))
                    if test in ("release", "bands"):
                        self.assertEqual(data["packSha256"]["trial"], packs[arm])
                    else:
                        self.assertEqual(data["models"]["trial"]["packSha256"], packs[arm])
                    if test == "balance":
                        for model in data["models"].values():
                            self.assertEqual(model["allKeys"], balance.summarize(model["rows"], 21, 108))
                    if test == "decay":
                        model = data["models"]["trial"]
                        self.assertTrue(model["disconnected"]["identicalSamples"])
                        self.assertFalse(model["connected"]["identicalSamples"])
                    if test == "release":
                        self.assertEqual([(r["rateHz"], r["spreadFrames"]) for r in data["trialBursts"]],
                                         [(44100, 0), (44100, 8), (48000, 0), (48000, 8)])
                        self.assertLess(max(row["peak"] for row in data["trialBursts"]), .98)

    def test_peak_and_reference_checks_use_the_frozen_packs(self):
        folder = trial.BASE.parents[2] / "docs/audio/evidence/full-keyboard"
        with ZipFile(folder / "attack-radiation.zip") as archive:
            peaks = json.loads(archive.read("probe-levels.json"))
            scan = json.loads(archive.read("balanced-oversampling.json"))
        packs = trial_packs()
        self.assertEqual(set(peaks["arms"]), {"resonance", "combined", "balanced"})
        for arm, row in peaks["arms"].items():
            self.assertEqual(row["packSha256"], sha256(packs[arm]).hexdigest())
            self.assertAlmostEqual(row["anchor"]["adjustedAnchorLufs"], peaks["targetLufs"], places=2)
            self.assertLess(row["probe4xPeakDbfs"], 0)
            self.assertEqual([r["velocity"] for r in row["first125ms"]], [32, 64, 96, 120])
            for strike in row["first125ms"]:
                self.assertTrue(0 <= strike["atMs"] < 125)
        self.assertEqual(scan["modelSha256"], peaks["arms"]["balanced"]["packSha256"])
        self.assertTrue(scan["complete"])
        self.assertEqual([(r["rate"], r["note"], r["velocity"]) for r in scan["rows"]],
                         [(s, n, 120) for s in (44100, 48000) for n in (60, 84, 108)])
        for row in scan["rows"]:
            for check in ("oversampling", "matchedBandOversampling"):
                self.assertEqual(row[check]["referenceRateHz"], 4 * row["rate"])
                self.assertTrue(np.isfinite(row[check]["commonBandRelativeRmsError"]))
