from hashlib import sha256
import json
from pathlib import Path
import runpy
from statistics import mean
import unittest
from zipfile import ZipFile

from tools.acoustics import adjacent_touch, attack_trial, held_pressure, held_spectrum, touch_ladder


def reports(name):
    with ZipFile(held_pressure.REFERENCE.with_name(name + ".zip")) as archive:
        return {Path(p).stem: json.loads(archive.read(p)) for p in archive.namelist()}


class LoadedTouch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = reports("loaded-touch")
        cls.index = cls.data["index"]
        cls.arms = cls.index["arms"]
        cls.bass = reports("bass-bandwidth")

    def test_pack_lineage_and_inputs(self):
        self.assertCountEqual(self.arms, ("contact", "return", "hold"))
        self.assertCountEqual(self.index["references"], ("bass-bandwidth", "loaded-release", "bridge-decay"))
        for name, digest in self.index["references"].items():
            self.assertEqual(sha256(held_pressure.REFERENCE.with_name(name + ".zip").read_bytes()).hexdigest(),
                             digest)
        origin = reports("loaded-release")["index"]["arms"]
        trial = runpy.run_path(str(attack_trial.BASE.with_name("loaded_release_trial.py")))
        for label, arm in self.arms.items():
            if label != "hold":
                self.assertEqual(arm, origin[label])
            fixture = trial["BASS"] if label == "contact" else trial
            self.assertEqual(sha256(fixture["build"](label)).hexdigest(), arm["model"])
            self.assertEqual(arm["renderer"], origin["return"]["renderer"])
        unchanged = ("course=", "damper=", "damper_return=", "board_", "hammer_", "unison_")
        for prefix in unchanged:
            before, after = ([line for line in trial["build"](label).decode().splitlines()
                              if line.startswith(prefix)] for label in ("return", "hold"))
            self.assertTrue(before)
            self.assertEqual(before, after)

    def test_cold_and_continuous_velocity_steps(self):
        manifest = sha256((touch_ladder.DEFAULT_OUTPUT / "manifest.json").read_bytes()).hexdigest()
        for name in ("contact", "return"):
            ids = self.arms[name]
            cold, ladder = (self.data[name+"-"+tag] for tag in ("adjacent", "ladder"))
            for result in (cold, ladder):
                self.assertEqual(result["rendererSha256"], ids["renderer"])
                self.assertEqual(result["packSha256"], ids["model"])
            self.assertEqual((cold["rateHz"], cold["frames"], cold["block"]), (48000, 5760, 128))
            self.assertCountEqual([n["note"] for n in cold["notes"]], touch_ladder.NOTES)
            audio = set()
            for measurement in cold["notes"]:
                rows = measurement["rows"]
                self.assertEqual(adjacent_touch.steps(rows), measurement["steps"])
                self.assertFalse(measurement["steps"]["flagged"])
                for r in rows:
                    self.assertEqual(r["note"], measurement["note"])
                    self.assertTrue(0. < r["peak"] < .98)
                    audio.add(r["floatWavSha256"])
            self.assertEqual(len(audio), 381)
            run = ladder["report"]
            self.assertEqual(run["manifestSha256"], manifest)
            self.assertAlmostEqual(run["anchor"]["adjustedAnchorLufs"], -32.)
            self.assertLess(run["peak4x"], .98)
            self.assertEqual([r["shiftMs"] for r in run["readings"]], list(attack_trial.SHIFTS_MS))
            for r in run["readings"]:
                rows = r["rows"]
                self.assertEqual([(x["frame"], x["midiNote"], x["velocity"]) for x in rows],
                                 touch_ladder.events())
                for n in touch_ladder.NOTES:
                    levels = [x["bodyDbfs"] for x in rows if x["midiNote"] == n]
                    step = min(b-a for a, b in zip(levels, levels[1:]))
                    self.assertAlmostEqual(step, r["spacing"][str(n)]["minStepDb"])
                    self.assertGreater(step, 0.)

    def test_all_held_windows_include_unavailable_recordings(self):
        estimates = {}
        for label in ("contact", "return"):
            report = self.data[label+"-pressure"]
            ids = self.arms[label]
            self.assertEqual(report, held_pressure.report(report["renders"], ids["model"], ids["renderer"]))
            self.assertEqual([r["note"] for r in report["renders"]], list(held_pressure.b.NOTES))
            errors = [x["modelMinusMedianDb"] for c in report["comparisons"] for x in c["readings"]]
            self.assertEqual((len(errors), errors.count(None)), (144, 46))
            estimates[label] = mean(abs(e) for e in errors if e is not None)
        self.assertAlmostEqual(estimates["contact"], 5.1531, places=4)
        self.assertAlmostEqual(estimates["return"], 3.7755, places=4)

    def test_low_attack_and_late_level_tradeoff(self):
        base = self.bass["contact-attack"]
        for label, ids in self.arms.items():
            record = base if label == "contact" else self.data[label+"-attack"]
            self.assertEqual(record["packSha256"]["trial"], ids["model"])
            self.assertEqual(record["rendererSha256"], ids["renderer"])
            self.assertEqual(record["inputSha256"], base["inputSha256"])
            self.assertEqual(record["shiftsMs"], list(attack_trial.SHIFTS_MS))
            self.assertCountEqual(record["groups"], attack_trial.NOTES)
            low = []
            for group, block in record["groups"].items():
                expected = [(n, v) for n in attack_trial.NOTES[group] if label != "hold" or n < 60
                            for v in (49, 80, 96)]
                rows = block["rows"]
                self.assertEqual([(r["midiNote"], r["velocity"]) for r in rows], expected)
                self.assertEqual(block["meanAbsoluteErrors"]["trial"], attack_trial.summarize(rows, "trial"))
                self.assertEqual([r["reference"] for r in rows], [
                    r["reference"] for r in base["groups"][group]["rows"]
                    if label != "hold" or r["midiNote"] < 60])
                low.extend(r for r in rows if r["midiNote"] < 60)
            self.assertEqual(len(low), 27)
            self.assertEqual(attack_trial.summarize(low, "trial"), self.index["lowErrors"][label])
        err = self.index["lowErrors"]
        for old, new in zip(err["return"], err["hold"], strict=True):
            self.assertLess(new["attack.centroidHz"], old["attack.centroidHz"])
            self.assertLess(new["body.centroidHz"], old["body.centroidHz"])
            self.assertGreater(new["lateToBodyDb"], old["lateToBodyDb"])

    def test_spectral_regression_at_c2(self):
        errors = {}
        ref = self.bass["held-reference"]
        for label in ("return", "hold"):
            data = self.data[label+"-spectrum"]
            ids = self.arms[label]
            result = held_spectrum.report(ref, data["notes"], ids["model"], ids["renderer"])
            del result["reference"]
            self.assertEqual(data, json.loads(json.dumps(result)))
            for row in data["errors"]:
                band = row["bands"][4]
                self.assertEqual((band["hz"], band["count"]), ([2500, 6300], 8))
                errors[label, row["note"]] = band["maeDb"]
        self.assertGreater(errors["hold", 36], errors["return", 36])
        for n in (42, 48):
            self.assertLess(errors["hold", n], errors["return", n])
