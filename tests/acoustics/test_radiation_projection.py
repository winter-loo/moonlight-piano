from hashlib import sha256
import json
import runpy
import unittest
from zipfile import ZipFile

from tools.acoustics import held_pressure as h


def records(name):
    with ZipFile(h.REFERENCE.with_name(name+".zip")) as archive:
        return {key[:-5]: json.loads(archive.read(key)) for key in archive.namelist()}


class RadiationProjection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.trial = runpy.run_path(str(h.b.ROOT / "fixtures/physical-keyboard/resistive_decay_trial.py"))
        cls.files = records("radiation-projection")
        cls.base = records("resistive-decay")
        cls.control = records("bridge-mobility")
        cls.arms = cls.files["index"]["arms"]
        cls.packs = {k: cls.trial["build"](k) for k in cls.arms}

    def test_same_mechanical_model_with_two_different_observers(self):
        self.assertEqual(set(self.arms), {"projection", "concert", "transverse"})
        for name, digest in self.files["index"]["references"].items():
            self.assertEqual(sha256(h.REFERENCE.with_name(name+".zip").read_bytes()).hexdigest(), digest)
        for label, arm in self.arms.items():
            self.assertEqual(sha256(self.packs[label]).hexdigest(), arm["model"])
        base = self.trial["build"]()
        for label in ("projection", "concert"):
            self.assertEqual(self.files[label+"-design"]["source"], sha256(base).hexdigest())
            counts = {b"board_mode": 0, b"hammer_radiation_mode": 0}
            for a, b in zip(base.splitlines(), self.packs[label].splitlines(), strict=True):
                if a == b or a.startswith(b"instrument_id="):
                    continue
                name = a.partition(b"=")[0]
                counts[name] += 1
                index = 3 if name == b"board_mode" else 2
                left, right = a.split(b","), b.split(b",")
                self.assertEqual(left[:index], right[:index])
                self.assertEqual(left[index+2:], right[index+2:])
            self.assertEqual(counts, {b"board_mode": 198, b"hammer_radiation_mode": 64})
            release = self.files[label+"-release"]
            self.assertEqual(release["packSha256"]["trial"], self.arms[label]["model"])
            self.assertEqual(len(release["rows"]), 3)
            for row in release["rows"]:
                self.assertLessEqual(abs(row["trial"]["releasedMinusHeldDb"]
                                         - row["recorded"]["releasedMinusHeldDb"]), 2.)
            self.assertLess(max(b["peak"] for b in release["trialBursts"]), .98)
        self.assertEqual(self.files["transverse-design"]["source"], self.arms["concert"]["model"])

    def test_disconnected_null_and_coupled_mechanics_match_before_projection(self):
        intervals = self.files["index"]["intervals"]
        self.assertEqual(intervals, [[48, 60], [60, 72], [55, 74]])
        for label, ids in self.arms.items():
            for n, r in intervals:
                for neighbor in ((0,) if label == "transverse" else (0, 1)):
                    suffix = f"-receiver-{n}-{r+neighbor}"
                    data = self.files[label+suffix]
                    self.assertEqual((data["driver"], data["receiver"]), (n, r+neighbor))
                    self.assertEqual(data["packSha256"], ids["model"])
                    self.assertEqual(data["probeSha256"], ids["receiver"])
                    for state in ("connected", "disconnected"):
                        trace = data[state]
                        self.assertEqual(trace["same"], state == "disconnected")
                        for setting in ("rest", "held"):
                            row = trace["rows"][setting]
                            self.assertLess(row["maxSystemErrorJ"], 1.e-8)
                            if label != "transverse":
                                prior = self.base["decay"+suffix][state]["rows"][setting]
                                self.assertNotEqual(row["audio"], prior["audio"])
                                for key in prior.keys() - {"audio"}:
                                    self.assertEqual(row[key], prior[key])
                target = self.files[f"{label}-receiver-{n}-{r}"]["connected"]
                base = self.control[f"body-receiver-{n}-{r}"]["connected"]
                self.assertLess(abs(target["driverDbfs"]-base["driverDbfs"]), 1.5)
                if label != "transverse":
                    near = self.files[f"{label}-receiver-{n}-{r+1}"]["connected"]
                    for value, control in zip(target["deltaOverDriverDb"], near["deltaOverDriverDb"], strict=True):
                        self.assertGreater(value-control, 20.)

    def test_recovered_g3_and_cost_of_shortening_c4(self):
        def delta(label, n, r):
            return self.files[f"{label}-receiver-{n}-{r}"]["connected"]["deltaOverDriverDb"][1]

        self.assertGreater(delta("concert", 55, 74)-delta("projection", 55, 74), 6.5)
        self.assertLess(delta("transverse", 48, 60)-delta("concert", 48, 60), -4.5)
        reference = {r["note"]: r for r in records("bridge-decay")["calibration"]["rows"]}
        offsets = {}
        for label in self.arms:
            held = self.files[label+"-held"]
            self.assertEqual([x["render"]["note"] for x in held], [60, 72])
            for item in held:
                n = item["render"]["note"]
                observed = h.comparison(reference[n], item["render"])
                self.assertEqual(observed, item["comparison"])
                offsets[label, n] = next(t["modelMinusMedianDb"] for t in observed["readings"]
                                         if t["seconds"] == 2.)
        self.assertGreater(offsets["concert", 60], 11.)
        self.assertLess(abs(offsets["transverse", 60]), 2.5)
        self.assertGreater(abs(offsets["transverse", 72]), abs(offsets["concert", 72]))
