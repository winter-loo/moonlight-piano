from hashlib import sha256
import json
import runpy
from statistics import median
import unittest
from zipfile import ZipFile

from tools.acoustics import attack_trial as attacks, held_pressure as pressure, held_spectrum as spectrum


ARTIFACTS = attacks.ROOT / "docs/audio/evidence/full-keyboard"


class BassBandwidth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.trial = runpy.run_path(str(attacks.BASE.with_name("bass_bandwidth_trial.py")))
        with ZipFile(ARTIFACTS / "bass-bandwidth.zip") as archive:
            cls.files = {name[:-5]: json.loads(archive.read(name)) for name in archive.namelist()}
        cls.arms = cls.files["index"]["arms"]
        with ZipFile(ARTIFACTS / "projection-touch.zip") as archive:
            cls.control = json.loads(archive.read("concert-attack.json"))
            cls.concert = json.loads(archive.read("index.json"))["arms"]["concert"]

    def test_only_the_requested_keys_and_parameters_change(self):
        self.assertCountEqual(self.arms, ("concert", "orders", "contact"))
        self.assertEqual(self.arms["concert"], self.concert)
        packs = {}
        counts = {}
        for name, ids in self.arms.items():
            generator = self.trial["PARENT"] if name == "concert" else self.trial
            body = generator["build"](name)
            self.assertEqual(sha256(body).hexdigest(), ids["model"])
            packs[name] = body.decode("ascii").splitlines()
            rows = [r.partition("=")[2] for r in packs[name] if r.startswith("partial_counts=")]
            self.assertEqual(len(rows), 1)
            counts[name] = list(map(int, rows[0].split(",")))
            self.assertEqual(len(counts[name]), 88)
            self.assertEqual(max(counts[name]), sum(r.startswith("partial=") for r in packs[name]))
        old, new = counts["concert"], counts["orders"]
        self.assertEqual((sum(old), sum(new)), (1736, 2504))
        self.assertEqual(new, counts["contact"])
        self.assertEqual([i for i, n in enumerate(new, 21) if n > 32], list(range(21, 47)))
        self.assertTrue(all(a <= b for a, b in zip(old, new, strict=True)))
        self.assertEqual(old[60-21:], new[60-21:])
        parent = [r for r in packs["concert"] if r.partition("=")[0] not in ("partial_counts", "instrument_id")]
        keep = set(parent)
        self.assertEqual([r for r in packs["orders"] if r in keep], parent)
        changed = set(packs["orders"]) ^ set(packs["contact"])
        self.assertGreater(len(changed), 2)
        for row in changed:
            field, _, payload = row.partition("=")
            if field != "instrument_id":
                self.assertIn(field, ("felt", "felt_linear_n_per_m", "string"))
                self.assertIn(int(payload.split(",")[0]), range(29, 60))

    def test_old_pack_is_bit_identical_on_the_new_solver(self):
        cost = self.files["cost"]
        for condition, pack, probe in (("parent", "concert", "concert"),
                                       ("base", "concert", "orders"), ("bass", "orders", "orders")):
            self.assertEqual(cost["arms"][condition], dict(
                modelSha256=self.arms[pack]["model"], probeSha256=self.arms[probe]["probe"]))
        self.assertNotEqual(self.arms["concert"]["probe"], self.arms["orders"]["probe"])
        self.assertEqual(len(cost["tasks"]), 16)
        for i, (row, task) in enumerate(zip(cost["rows"], cost["tasks"], strict=True)):
            self.assertEqual([row["rate"], row["note"], row["velocity"]], task)
            self.assertEqual(row["order"], ["parent", "base", "bass"][::-1 if i % 2 else 1])
            readings = row["readings"]
            self.assertEqual(readings["parent"]["sha256"], readings["base"]["sha256"])
            for data in readings.values():
                self.assertCountEqual(data["sha256"], ("stereo.f32le", "board-modes.f64le", "mechanics.json"))
                self.assertLess(data["energyErrorJ"], 1.e-8)
                self.assertTrue(all(t > 0 for t in data["timing"].values()))
        for metric in ("cpuSeconds", "wallSeconds"):
            for current, before in (("base", "parent"), ("bass", "base")):
                changes = [r["readings"][current]["timing"][metric] /
                           r["readings"][before]["timing"][metric] - 1 for r in cost["rows"]]
                self.assertEqual(median(changes), cost["medianChangeRatio"][metric][current])

    def test_held_notes_use_the_same_pressure_takes_and_windows(self):
        ref = self.files["held-reference"]
        with ZipFile(pressure.REFERENCE) as archive:
            calibration = json.loads(archive.read("calibration.json"))
        self.assertEqual(ref["inputs"], calibration["inputs"])
        errors = {}
        for name, ids in self.arms.items():
            report = self.files[name+"-spectrum"]
            for row in report["notes"]:
                self.assertEqual(row["events"], pressure.events(row["note"]))
            expected = spectrum.report(ref, report["notes"], ids["model"], ids["renderer"])
            del expected["reference"]
            self.assertEqual(json.loads(json.dumps(expected)), report)
            for note in report["errors"]:
                band = note["bands"][4]
                self.assertEqual(band["hz"], [2500, 6300])
                self.assertEqual(band["count"], len(spectrum.CENTERS_MS))
                errors[name, note["note"]] = band
        for note in (36, 42):
            before = errors["concert", note]["maeDb"]
            for variant in ("orders", "contact"):
                self.assertLess(errors[variant, note]["maeDb"], before)
        self.assertLess(errors["contact", 48]["modelMinusMedianDb"][-1], -15.)

    def test_contact_cost_on_the_same_27_low_dry_strikes(self):
        summary = self.files["index"]["lowErrors"]
        for name, ids in self.arms.items():
            report = self.control if name == "concert" else self.files[name+"-attack"]
            self.assertEqual(report["packSha256"]["trial"], ids["model"])
            self.assertEqual(report["rendererSha256"], ids["renderer"])
            self.assertEqual(report["inputSha256"], self.control["inputSha256"])
            low = []
            for group in attacks.NOTES:
                data = report["groups"][group]
                control = self.control["groups"][group]["rows"]
                if name == "orders":
                    control = [r for r in control if r["midiNote"] < 60]
                for a, b in zip(data["rows"], control, strict=True):
                    for field in ("midiNote", "velocity", "reference"):
                        self.assertEqual(a[field], b[field])
                    if a["midiNote"] < 60:
                        low.append(a)
                self.assertEqual(attacks.summarize(data["rows"], "trial"),
                                 data["meanAbsoluteErrors"]["trial"])
            self.assertEqual(len(low), 27)
            self.assertEqual(attacks.summarize(low, "trial"), summary[name])
        before, after = (summary[name][1] for name in ("concert", "contact"))
        self.assertGreater(after["attack.centroidHz"], before["attack.centroidHz"])
        self.assertLess(after["riseMs"], before["riseMs"])
