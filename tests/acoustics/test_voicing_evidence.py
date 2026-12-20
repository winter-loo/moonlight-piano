from hashlib import sha256
import json
import runpy
import unittest
from zipfile import ZipFile

import numpy as np

from tools.acoustics import attack_trial, keyboard_balance, touch_ladder


PACKS = attack_trial.BASE.parent
EVIDENCE = PACKS.parents[1] / "docs/audio/evidence/full-keyboard"


def build(script, *args, **kwargs):
    return runpy.run_path(str(PACKS / script))["build"](*args, **kwargs)


class VoicingEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.models = dict(balanced=build("attack_trial.py", "balanced"),
                          touch=build("touch_trial.py"),
                          midpoint=build("touch_trial.py", midpoint=True),
                          voicing=build("voicing_trial.py"))
        cls.hashes = {key: sha256(pack).hexdigest() for key, pack in cls.models.items()}
        with ZipFile(EVIDENCE / "touch-and-voicing.zip") as archive:
            cls.raw = {name[:-5]: archive.read(name) for name in archive.namelist()}
        cls.reports = {name: json.loads(content) for name, content in cls.raw.items()}

    def test_pitch_trials_preserve_the_failure_and_match_the_calibration_source(self):
        self.assertEqual(self.hashes, self.reports["index"]["packSha256"])
        tuning = json.loads((PACKS / "touch-tuning.json").read_bytes())
        self.assertEqual(sha256(self.raw["balanced-tuning"]).hexdigest(), tuning["trainingInputSha256"])
        for key in ("balanced", "touch"):
            report = self.reports[key+"-tuning"]
            self.assertEqual(report["modelSha256"], self.hashes[key])
            self.assertTrue(report["complete"])
            plan = [(48000, n, 80) for n in range(21, 109)]
            if key == "touch":
                plan += [(rate, n, velocity) for rate in (44100, 48000) for velocity in (24, 120)
                         for n in (32, 33, 34, 60, 78, 84, 96, 108)]
            rows = report["rows"]
            self.assertCountEqual([(r["rate"], r["note"], r["velocity"]) for r in rows], plan)
            failures = sum(abs(r["dominantFundamentalErrorCents"]) > 1 for r in rows)
            self.assertEqual(failures, 0 if key == "touch" else 9)
        spot = self.reports["voicing-spot-pitch"]
        self.assertEqual(len(spot["rows"]), 17)
        self.assertTrue(all(r["packSha256"] == self.hashes["voicing"] for r in spot["rows"]))
        self.assertEqual([r["note"] for r in spot["rows"]
                          if abs(r["dominantFundamentalErrorCents"]) > 1], [33])

    def test_touch_uses_the_registered_ladder_and_fixed_gain(self):
        for key in ("balanced", "touch"):
            report = self.reports[key+"-ladder"]
            self.assertEqual(report["packSha256"], self.hashes[key])
            self.assertLess(report["peak4x"], 1)
            self.assertAlmostEqual(report["anchor"]["adjustedAnchorLufs"], -32, places=2)
            self.assertEqual([r["shiftMs"] for r in report["readings"]], list(attack_trial.SHIFTS_MS))
            for reading in report["readings"]:
                self.assertEqual([(r["frame"], r["midiNote"], r["velocity"])
                                  for r in reading["rows"]], touch_ladder.events())
                for n, spacing in reading["spacing"].items():
                    levels = [r["bodyDbfs"] for r in reading["rows"] if r["midiNote"] == int(n)]
                    self.assertAlmostEqual(spacing["minStepDb"], min(np.diff(levels)))
                    self.assertGreater(spacing["minStepDb"], 0)
                    self.assertAlmostEqual(spacing["from32To48Db"], levels[3]-levels[2])
                gap = reading["spacing"]["84"]["from32To48Db"]
                if key == "touch":
                    self.assertLess(gap, 5)
                else:
                    self.assertGreater(gap, 17)

    def test_all_calibration_strikes_and_centroid_changes_are_recoverable(self):
        motion = self.reports["spectral-motion"]
        for key in ("touch", "midpoint", "voicing"):
            attack = self.reports[key+"-attack"]
            self.assertEqual(attack["packSha256"]["trial"], self.hashes[key])
            self.assertEqual(motion["sourceDigests"][key], sha256(self.raw[key+"-attack"]).hexdigest())
            for group, notes in attack_trial.NOTES.items():
                rows = attack["groups"][group]["rows"]
                self.assertEqual([(r["midiNote"], r["velocity"]) for r in rows],
                                 [(n, v) for n in notes for v in attack_trial.VELOCITIES])
                self.assertEqual(attack_trial.summarize(rows, "trial"),
                                 attack["groups"][group]["meanAbsoluteErrors"]["trial"])
                for i in range(len(attack_trial.SHIFTS_MS)):
                    def fall(source):
                        return np.array([row[source]["values"][i]["attack"]["centroidHz"]
                                         - row[source]["values"][i]["body"]["centroidHz"]
                                         for row in rows])
                    error = np.mean(abs(fall("trial")-fall("reference")))
                    self.assertAlmostEqual(error, motion["groups"][group][i][key]["meanAbsoluteError"][0])
            release = self.reports[key+"-release"]
            self.assertEqual(release["packSha256"]["trial"], self.hashes[key])
            self.assertEqual([r["velocity"] for r in release["rows"]], [49, 80, 96])
            self.assertEqual([(r["rateHz"], r["spreadFrames"]) for r in release["trialBursts"]],
                             [(44100, 0), (44100, 8), (48000, 0), (48000, 8)])
            self.assertLess(max(r["peak"] for r in release["trialBursts"]), .98)
            failed = [r["velocity"] for r in release["rows"]
                      if abs(r["trial"]["releasedMinusHeldDb"]-r["recorded"]["releasedMinusHeldDb"]) > 2]
            self.assertEqual(failed, [96] if key == "midpoint" else [])
        for key in ("touch", "voicing"):
            report = self.reports[key+"-balance"]["models"]["trial"]
            self.assertEqual(report["packSha256"], self.hashes[key])
            self.assertEqual(report["allKeys"], keyboard_balance.summarize(report["rows"], 21, 108))
            self.assertEqual(self.reports[key+"-bands"]["packSha256"]["trial"], self.hashes[key])

    def test_velocity_readout_and_receiver_ablation_are_separate(self):
        rows = self.reports["board-readout"]["rows"]
        self.assertEqual(len(rows), 4)
        for rate in (44100, 48000):
            pair = {r["pickup"]: r for r in rows if r["rateHz"] == rate}
            self.assertEqual(pair["endpoint"]["modelSha256"], self.hashes["touch"])
            self.assertEqual(pair["midpoint"]["modelSha256"], self.hashes["midpoint"])
            self.assertEqual(pair["endpoint"]["events"], pair["midpoint"]["events"])
            self.assertLess(pair["midpoint"]["windows"]["residual"]["rmsDbfs"],
                            pair["endpoint"]["windows"]["residual"]["rmsDbfs"])
        for key in ("midpoint", "voicing"):
            report = self.reports[key+"-receiver"]
            self.assertEqual(report["packSha256"], self.hashes[key])
            self.assertTrue(report["disconnected"]["same"])
            self.assertEqual(report["disconnected"]["deltaOverDriverDb"], [None]*3)
            self.assertEqual(report["disconnected"]["rows"]["held"]["receiverMaxJ"], 0)
            self.assertFalse(report["connected"]["same"])
            self.assertGreater(report["connected"]["rows"]["held"]["receiverMaxJ"], 0)
