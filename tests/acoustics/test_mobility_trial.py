from hashlib import sha256
import json
import runpy
import unittest
from zipfile import ZipFile

import numpy as np

from tools.acoustics.attack_trial import BASE


TRIAL = runpy.run_path(str(BASE.with_name("mobility_trial.py")))
BODY = runpy.run_path(str(BASE.with_name("pressure_trial.py")))
EVIDENCE = BASE.parents[2] / "docs/audio/evidence/full-keyboard"


class MobilityExperiment(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with ZipFile(EVIDENCE / "bridge-mobility.zip") as archive:
            cls.saved = {name[:-5]: json.loads(archive.read(name)) for name in archive.namelist()}
        cls.index = cls.saved["index"]
        cls.packs = {label: TRIAL["build"](label) for label in TRIAL["VARIANTS"]}
        cls.packs["body"] = BODY["build"]("body")

    def pair(self, label, driver, receiver):
        return self.saved[f"{label}-receiver-{driver}-{receiver}"]

    def test_shared_board_and_reciprocal_geometry(self):
        self.assertEqual(self.index["previousSha256"],
                         sha256((EVIDENCE / "body-response.zip").read_bytes()).hexdigest())
        for label, ids in self.index["arms"].items():
            self.assertEqual(sha256(self.packs[label]).hexdigest(), ids["model"])
        loaded = self.packs["loaded"].decode().splitlines()
        balanced = self.packs["balanced"].decode().splitlines()
        modes = 0
        for a, b in zip(loaded, balanced, strict=True):
            if a.startswith("instrument_id="):
                continue
            if a.startswith("board_mode="):
                x, y = (row.split("=")[1].split(",") for row in (a, b))
                self.assertEqual(len(x), 5+88)
                self.assertEqual(x[:3]+x[5:], y[:3]+y[5:])
                self.assertTrue(all(float(v) > 0. for v in x[:3]))
                self.assertTrue(all(abs(float(v)) <= 1. for v in y[3:5]))
                modes += 1
            else:
                self.assertEqual(a, b)
        self.assertEqual(modes, 212)
        with self.assertRaises(ValueError):
            TRIAL["mode"](["1"] * 92, TRIAL["TRIALS"]["loaded"])

    def test_transfer_on_six_loaded_pairs_and_their_disconnected_controls(self):
        notes = [(48, 60), (60, 72), (55, 74)]
        for n, r in notes + [(n, r+1) for n, r in notes]:
            for label, ids in self.index["arms"].items():
                row = self.pair(label, n, r)
                self.assertEqual((row["driver"], row["receiver"]), (n, r))
                self.assertEqual(row["packSha256"], ids["model"])
                self.assertEqual(row["probeSha256"], ids["receiver"])
                self.assertEqual(row["strikeVelocity"], 96)
                self.assertEqual(row["shiftsMs"], [-5, 0, 5])
                self.assertEqual(row["driverWindowFrames"], [7200, 14400])
                self.assertEqual(row["tailWindowFrames"], [36000, 69600])
                self.assertFalse(row["connected"]["same"])
                silent = row["disconnected"]
                self.assertTrue(silent["same"])
                self.assertEqual(silent["deltaOverDriverDb"], [None]*3)
                self.assertEqual(silent["rows"]["held"]["audio"], silent["rows"]["rest"]["audio"])
                for state in ("held", "rest"):
                    self.assertEqual(silent["rows"][state]["receiverMaxJ"], 0.)
                    for mode in ("connected", "disconnected"):
                        observed = row[mode]["rows"][state]
                        self.assertLess(observed["maxSystemErrorJ"], 1e-8)
                        if label == "balanced":
                            prior = self.pair("loaded", n, r)[mode]["rows"][state]
                            self.assertEqual(observed["trace"], prior["trace"])
                            for field in prior.keys() - {"audio"}:
                                self.assertEqual(observed[field], prior[field])

    def test_driver_changes_and_adverse_selectivity(self):
        def read(k, n, r):
            return self.pair(k, n, r)["connected"]

        def selectivity(k, n, r):
            return read(k, n, r)["deltaOverDriverDb"][1] - read(k, n, r+1)["deltaOverDriverDb"][1]

        for n, r in self.index["intervals"]:
            base, chosen = [read(k, n, r) for k in ("body", "balanced")]
            driver = chosen["driverDbfs"] - base["driverDbfs"]
            self.assertLess(abs(driver), 1.5)
            metric = "receiverTailOverInputDb"
            self.assertGreater(chosen["rows"]["held"][metric], base["rows"]["held"][metric])
            change = np.subtract(chosen["deltaOverDriverDb"], base["deltaOverDriverDb"])
            self.assertGreater(min(change), 0.)
            self.assertGreater(min(change+driver), 0.)
            self.assertGreater(selectivity("balanced", n, r), 24.)
        early = read("lighter", 48, 60)
        old = read("body", 48, 60)
        self.assertLess(early["deltaOverDriverDb"][1], old["deltaOverDriverDb"][1])
        self.assertLess(read("loaded", 48, 60)["driverDbfs"] - old["driverDbfs"], -1.5)
        self.assertLess(selectivity("balanced", 48, 60), selectivity("body", 48, 60))

    def test_observation_gains_predict_the_replayed_drivers(self):
        summary = self.saved["pickup-study"]
        self.assertEqual(summary["model"], self.index["arms"]["loaded"]["model"])
        self.assertEqual(len(set(summary["notes"])), 22)
        vector = np.array([1., 1., *summary["best"]["config"]])
        for n, r in self.index["intervals"]:
            matrix = np.array(summary["meanProducts"][str(n)])
            self.assertEqual(matrix.shape, (6, 6))
            np.testing.assert_allclose(matrix.T, matrix)
            self.assertGreaterEqual(min(np.linalg.eigvalsh(matrix)), -1e-16)
            for label, gain in (("loaded", np.ones(6)), ("balanced", vector)):
                db = 10*np.log10(gain @ matrix @ gain)
                self.assertAlmostEqual(db, self.pair(label, n, r)["connected"]["driverDbfs"], places=4)

    def test_release_and_stress(self):
        for label in ("lighter", "loaded", "balanced"):
            report = self.saved[label+"-release"]
            self.assertEqual(report["packSha256"]["trial"], self.index["arms"][label]["model"])
            self.assertEqual([r["velocity"] for r in report["rows"]], [49, 80, 96])
            for r in report["rows"]:
                key = "releasedMinusHeldDb"
                self.assertLess(abs(r["trial"][key] - r["recorded"][key]), 2.)
            self.assertEqual(len(report["trialBursts"]), 4)
            self.assertLess(max(r["peak"] for r in report["trialBursts"]), .98)

    def test_tuning_correction_preserves_the_measured_target(self):
        keys = ("balanced", "bass-correction")
        before, after = (self.saved[k+"-note34"] for k in keys)
        for k, data in zip(keys, (before, after), strict=True):
            self.assertEqual(data["model"], sha256(self.packs[k]).hexdigest())
            self.assertEqual(data["probe"], self.index["arms"]["balanced"]["probe"])
            self.assertEqual(len(data["rows"]), 5)
            self.assertEqual({(r["rate"], r["velocity"]) for r in data["rows"]},
                             {(48000, 80), (48000, 24), (48000, 120), (44100, 24), (44100, 120)})
        errors = [r["dominantFundamentalErrorCents"] for r in before["rows"]]
        self.assertEqual(round(-(min(errors)+max(errors))*.5, 3), 1.145)
        for old, new in zip(before["rows"], after["rows"], strict=True):
            self.assertEqual(old["note"], 34)
            for field in ("rate", "note", "velocity", "targetHz"):
                self.assertEqual(old[field], new[field])
            self.assertGreater(abs(old["dominantFundamentalErrorCents"]), 1.)
            self.assertLess(abs(new["dominantFundamentalErrorCents"]), .125)
