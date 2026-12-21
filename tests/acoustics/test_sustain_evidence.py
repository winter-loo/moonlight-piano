from hashlib import sha256
import json
import runpy
import unittest
from zipfile import ZipFile

import numpy as np

from tools.acoustics import attack_trial, keyboard_balance, resonance_decay, unison_decay


HERE = attack_trial.BASE.parent
EVIDENCE = HERE.parents[1] / "docs/audio/evidence/full-keyboard"
ARMS = ("control", "selective")


class SustainEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build = runpy.run_path(str(HERE / "sustain_trial.py"))["build"]
        cls.hashes = {k: sha256(build(k)).hexdigest() for k in ARMS}
        cls.voicing = sha256(runpy.run_path(str(HERE / "voicing_trial.py"))["build"]()).hexdigest()
        with ZipFile(EVIDENCE / "selective-loss.zip") as z:
            cls.data = {p[:-5]: json.loads(z.read(p)) for p in z.namelist()}
        cls.arms = cls.data["index"]["arms"]

    def test_held_band_errors_keep_the_failed_control_and_all_three_alignments(self):
        for arm in ARMS:
            data = self.data[arm + "-bands"]
            self.assertEqual(self.arms[arm]["model"], self.hashes[arm])
            self.assertEqual(data["rendererSha256"], self.arms[arm]["renderer"])
            self.assertEqual(data["packSha256"], dict(baseline=self.voicing, trial=self.hashes[arm]))
            np.testing.assert_array_equal(data["shiftsSeconds"], unison_decay.SHIFTS)
            np.testing.assert_array_equal(data["windowSeconds"], unison_decay.WINDOWS)
            np.testing.assert_array_equal(data["bandMultiples"], unison_decay.BANDS)
            rows = data["centralDecayDb"]
            means = data["meanAbsoluteErrorDb"]
            for group, cases in unison_decay.GROUPS.items():
                members = [r for r in rows if r["group"] == group]
                self.assertEqual([(r["note"], r["velocity"]) for r in members], cases)
                for key in ("baseline", "trial"):
                    errors = [np.subtract(r[key]["decayDb"], r["recordedDb"]) for r in members]
                    self.assertEqual(np.shape(errors), (len(cases), 4, 2))
                    observed = np.mean(np.abs(errors), axis=(0, 1))
                    # The individual values and the final mean each have four decimal places.
                    np.testing.assert_allclose(observed, means[group][key][1], rtol=0, atol=.00015)
            test = means["heldOutNotes"]
            improved = np.less(test["trial"], test["baseline"])
            self.assertEqual(improved.shape, (3, 2))
            self.assertEqual(bool(np.all(improved)), data["heldOutNotesImprovedBothBandsAtAllShifts"])
            self.assertEqual(bool(np.all(improved)), arm == "selective")
            if arm == "control":
                self.assertGreater(test["trial"][1][1], 23.)
            else:
                # The lower-velocity broadband regression is still present.
                layers = means["heldOutVelocities"]
                self.assertGreater(layers["trial"][1][0], layers["baseline"][1][0])

    def test_attack_release_and_keyboard_balance_use_the_same_trial(self):
        for arm in ARMS:
            attack = self.data[arm + "-attack"]
            self.assertEqual(attack["rendererSha256"], self.arms[arm]["renderer"])
            self.assertEqual(attack["packSha256"]["trial"], self.hashes[arm])
            for group, notes in attack_trial.NOTES.items():
                g = attack["groups"][group]
                self.assertEqual([(r["midiNote"], r["velocity"]) for r in g["rows"]],
                                 [(n, v) for n in notes for v in attack_trial.VELOCITIES])
                self.assertEqual(attack_trial.summarize(g["rows"], "trial"),
                                 g["meanAbsoluteErrors"]["trial"])
            release = self.data[arm + "-release"]
            self.assertEqual(release["packSha256"]["trial"], self.hashes[arm])
            self.assertEqual([r["velocity"] for r in release["rows"]], [49, 80, 96])
            for row in release["rows"]:
                self.assertLessEqual(abs(row["trial"]["releasedMinusHeldDb"]
                                         - row["recorded"]["releasedMinusHeldDb"]), 2.)
            bursts = release["trialBursts"]
            self.assertCountEqual([(r["rateHz"], r["spreadFrames"]) for r in bursts],
                                  [(r, s) for r in (44100, 48000) for s in (0, 8)])
            self.assertLess(max(r["peak"] for r in bursts), .98)
            report = self.data[arm + "-balance"]
            self.assertEqual(report["probeSha256"], self.arms[arm]["probe"])
            self.assertEqual(report["models"]["baseline"]["packSha256"], self.voicing)
            trial = report["models"]["trial"]
            self.assertEqual(trial["packSha256"], self.hashes[arm])
            summary = keyboard_balance.summarize(trial["rows"], 21, 108)
            self.assertEqual(trial["allKeys"], summary)
            self.assertLessEqual(summary["maxSystemBalanceErrorJ"], 1e-8)

    def test_tuning_scope_hold_and_silent_key_controls(self):
        for arm in ARMS:
            tuning = self.data[arm + "-tuning"]
            self.assertEqual(tuning["modelSha256"], self.hashes[arm])
            self.assertEqual(tuning["probeSha256"], self.arms[arm]["probe"])
            self.assertTrue(tuning["complete"])
            notes = self.data["index"]["spotNotes"] if arm == "control" else range(21, 109)
            self.assertEqual(len(notes), 18 if arm == "control" else 88)
            self.assertCountEqual([(r["rate"], r["velocity"], r["note"]) for r in tuning["rows"]],
                                  [(48000, 80, n) for n in notes])
            for r in tuning["rows"]:
                self.assertLessEqual(abs(r["dominantFundamentalErrorCents"]), 1.)
                self.assertLessEqual(r["maxSystemBalanceErrorJ"], 1e-8)
                self.assertLess(r["peak"], .98)
            hold = self.data[arm + "-sustain"]
            self.assertEqual(hold["packSha256"], self.hashes[arm])
            self.assertEqual(hold["rendererSha256"], self.arms[arm]["renderer"])
            self.assertEqual(hold["score"], resonance_decay.HOLD)
            np.testing.assert_array_equal(hold["shiftsSeconds"], resonance_decay.SHIFTS)
            np.testing.assert_array_equal(hold["centersSeconds"], resonance_decay.CENTERS)
            levels = np.asarray(hold["relativeDb"])
            self.assertEqual(levels.shape, (3, len(resonance_decay.CENTERS)))
            self.assertTrue(np.isfinite(levels).all())
            np.testing.assert_array_equal(levels[:, 0], 0.)
            for n, r in ((60, 72), (48, 60), (55, 74)):
                pair = self.data[f"{arm}-receiver-{n}-{r}"]
                self.assertEqual(pair["packSha256"], self.hashes[arm])
                self.assertEqual(pair["probeSha256"], self.arms[arm]["receiver"])
                self.assertEqual((pair["driver"], pair["receiver"]), (n, r))
                on, off = pair["connected"], pair["disconnected"]
                self.assertTrue(off["same"])
                self.assertEqual(off["rows"]["held"]["audio"], off["rows"]["rest"]["audio"])
                self.assertEqual(off["rows"]["held"]["receiverMaxJ"], 0.)
                self.assertFalse(on["same"])
                self.assertGreater(on["rows"]["held"]["receiverMaxJ"], 0.)
                self.assertTrue(np.isfinite(on["deltaOverDriverDb"]).all())
