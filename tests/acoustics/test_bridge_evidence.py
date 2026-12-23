from hashlib import sha256
import json
import math
import runpy
import unittest
from zipfile import ZipFile

from tools.acoustics import attack_trial, keyboard_balance, resonance_decay


PACKS = attack_trial.BASE.parent
EVIDENCE = PACKS.parents[1] / "docs/audio/evidence/full-keyboard"
SPOTS = (21, 24, 32, 33, 34, 36, 42, 48, 52, 55, 60, 72, 78, 84, 88, 92, 96, 108)
PAIRS = ((60, 72), (48, 60), (55, 74))


class BridgeEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build = runpy.run_path(str(PACKS / "bridge_trial.py"))["build"]
        base = runpy.run_path(str(PACKS / "voicing_trial.py"))["build"]()
        cls.hashes = {k: sha256(build(k)).hexdigest() for k in ("initial", "damped", "tuned")}
        cls.hashes["voicing"] = sha256(base).hexdigest()
        with ZipFile(EVIDENCE / "bridge-loading.zip") as archive:
            cls.data = {name[:-5]: json.loads(archive.read(name)) for name in archive.namelist()}

    def test_frozen_tuning_reproduces_the_88_key_input_and_keeps_rate_and_velocity_checks(self):
        self.assertEqual(self.data["index"]["packSha256"], self.hashes)
        self.assertEqual(self.data["index"]["spotNotes"], list(SPOTS))
        plan = [(48000, 80, n) for n in range(21, 109)]
        for name in ("initial", "tuned"):
            if name == "tuned":
                plan.extend((rate, v, n) for rate in (44100, 48000) for v in (24, 120) for n in SPOTS)
            result = self.data[name+"-tuning"]
            self.assertTrue(result["complete"])
            self.assertEqual(result["probeSha256"], self.data["index"]["probeSha256"])
            self.assertEqual(result["modelSha256"], self.hashes[name])
            self.assertEqual(result["fundamentalWindowSeconds"], [.1, .7])
            rows = result["rows"]
            self.assertCountEqual([(r["rate"], r["velocity"], r["note"]) for r in rows], plan)
            self.assertLessEqual(max(r["maxSystemBalanceErrorJ"] for r in rows), 1e-8)
            self.assertLess(max(r["peak"] for r in rows), .98)
            failures = [r for r in rows if r["dominantFundamentalErrorCents"] is None
                        or abs(r["dominantFundamentalErrorCents"]) > 1]
            self.assertEqual(len(failures), len(result["summary"]["pitchOutsideOneCentOrUnresolved"]))
            if name == "tuned":
                self.assertFalse(failures)
        readings = [dict(midiNote=r["note"], pitchErrorCents=r["dominantFundamentalErrorCents"])
                    for r in self.data["initial-tuning"]["rows"]]
        self.assertEqual(len([r for r in readings if abs(r["pitchErrorCents"]) > 1]), 26)
        tuning = json.loads((PACKS / "bridge-tuning.json").read_bytes())
        data = json.dumps(readings, sort_keys=True, separators=(",", ":")).encode()
        self.assertEqual(tuning["trainingInputSha256"], sha256(data).hexdigest())
        self.assertEqual(tuning["offsetCentsByMidiNote"],
                         {str(r["midiNote"]): -round(r["pitchErrorCents"], 3)
                          for r in readings if abs(r["pitchErrorCents"]) > .45})

    def test_transfer_ablation_checks_both_energy_and_audio_on_three_intervals(self):
        for n, r in PAIRS:
            levels = []
            for name in ("voicing", "tuned"):
                item = self.data[f"{name}-receiver-{n}-{r}"]
                self.assertEqual(item["packSha256"], self.hashes[name])
                self.assertEqual(item["probeSha256"], self.data["index"]["receiverProbeSha256"])
                self.assertEqual((item["driver"], item["receiver"]), (n, r))
                self.assertEqual(item["shiftsMs"], [-5, 0, 5])
                self.assertEqual(item["tailWindowFrames"], [36000, 69600])
                off = item["disconnected"]
                self.assertTrue(off["same"])
                self.assertEqual(off["deltaOverDriverDb"], [None]*3)
                self.assertEqual(off["rows"]["rest"]["audio"], off["rows"]["held"]["audio"])
                self.assertEqual([row["receiverMaxJ"] for row in off["rows"].values()], [0, 0])
                on = item["connected"]
                self.assertFalse(on["same"])
                self.assertEqual(len(on["deltaOverDriverDb"]), 3)
                row = on["rows"]["held"]
                self.assertGreater(row["receiverMaxJ"], 0)
                self.assertAlmostEqual(row["receiverMaxDb"], 10*math.log10(row["receiverMaxJ"]/row["inputJ"]))
                levels.append([row["receiverMaxDb"], *on["deltaOverDriverDb"]])
            self.assertTrue(all(a < b for a, b in zip(*levels, strict=True)))

    def test_calibration_keeps_release_controls_and_the_loss_of_sustain(self):
        attack = self.data["damped-attack"]
        self.assertEqual(attack["packSha256"]["trial"], self.hashes["damped"])
        for group, notes in attack_trial.NOTES.items():
            rows = attack["groups"][group]["rows"]
            self.assertEqual([(r["midiNote"], r["velocity"]) for r in rows],
                             [(n, v) for n in notes for v in attack_trial.VELOCITIES])
            self.assertEqual(attack_trial.summarize(rows, "trial"),
                             attack["groups"][group]["meanAbsoluteErrors"]["trial"])
        for key in ("damped", "tuned"):
            report = self.data[key+"-release"]
            self.assertEqual(report["packSha256"]["trial"], self.hashes[key])
            self.assertEqual([r["velocity"] for r in report["rows"]], [49, 80, 96])
            for r in report["rows"]:
                error = r["trial"]["releasedMinusHeldDb"]-r["recorded"]["releasedMinusHeldDb"]
                self.assertLessEqual(abs(error), 2)
            self.assertEqual([(r["rateHz"], r["spreadFrames"]) for r in report["trialBursts"]],
                             [(44100, 0), (44100, 8), (48000, 0), (48000, 8)])
            self.assertLess(max(r["peak"] for r in report["trialBursts"]), .98)
        balance = self.data["tuned-balance"]["models"]
        for arm, key in (("baseline", "voicing"), ("trial", "tuned")):
            model = balance[arm]
            self.assertEqual(model["packSha256"], self.hashes[key])
            self.assertEqual(model["allKeys"], keyboard_balance.summarize(model["rows"], 21, 108))
        self.assertGreater(balance["trial"]["allKeys"]["stereoDb"]["maxStepDb"],
                           balance["baseline"]["allKeys"]["stereoDb"]["maxStepDb"])
        hold = self.data["tuned-sustain"]
        self.assertEqual(hold["packSha256"], self.hashes["tuned"])
        self.assertEqual(hold["score"], resonance_decay.HOLD)
        self.assertEqual(hold["shiftsSeconds"], list(resonance_decay.SHIFTS))
        self.assertEqual(hold["centersSeconds"], list(resonance_decay.CENTERS))
        with ZipFile(EVIDENCE / "touch-and-voicing.zip") as archive:
            old = json.loads(archive.read("voicing-held.json"))
        self.assertEqual(old["packSha256"], self.hashes["voicing"])
        for a, b in zip(hold["relativeDb"], old["relativeDb"], strict=True):
            self.assertEqual(len(a), len(resonance_decay.CENTERS))
            self.assertLess(a[resonance_decay.CENTERS.index(4)], b[resonance_decay.CENTERS.index(4)]-14)
