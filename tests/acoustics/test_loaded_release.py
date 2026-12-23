from hashlib import sha256
import json
import runpy
from statistics import mean
import unittest
from zipfile import ZipFile

from tools.acoustics import held_pressure, radiation_trial


INTERVALS = ((48, 60), (60, 72), (55, 74))
NOTES = (60, 66, 72, 78, 84)


def reports(name):
    with ZipFile(held_pressure.REFERENCE.with_name(name + ".zip")) as archive:
        return {p[:-5]: json.loads(archive.read(p)) for p in archive.namelist()}


class LoadedRelease(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = reports("loaded-release")
        cls.original = reports("radiation-projection")
        cls.index = cls.data["index"]
        cls.arms = cls.index["arms"]
        trial = runpy.run_path(str(radiation_trial.BASE.with_name("loaded_release_trial.py")))
        cls.packs = {name: (trial["BASS"] if name == "contact" else trial)["build"](name)
                     for name in cls.arms}

    def test_models_identical_except_the_returning_damper(self):
        self.assertCountEqual(self.arms, ("contact", "loading", "return"))
        self.assertEqual(self.arms["contact"], reports("bass-bandwidth")["index"]["arms"]["contact"])
        for name, digest in self.index["references"].items():
            self.assertEqual(sha256(held_pressure.REFERENCE.with_name(name+".zip").read_bytes()).hexdigest(),
                             digest)
        for variant, arm in self.arms.items():
            self.assertEqual(sha256(self.packs[variant]).hexdigest(), arm["model"])
            for key in ("renderer", "receiver", "probe"):
                self.assertEqual(arm[key], self.arms["contact"][key])
        for child, parent in (("loading", "contact"), ("return", "loading")):
            self.assertEqual(self.index["lineage"][child]["parentSha256"], self.arms[parent]["model"])
        ratios = {}
        for old, new in zip(self.packs["loading"].splitlines(), self.packs["return"].splitlines(),
                            strict=True):
            if old != new and not old.startswith(b"instrument_id="):
                key, value = old.split(b",")
                key2, altered = new.split(b",")
                self.assertEqual(key, key2)
                self.assertTrue(key.startswith(b"damper="))
                ratios[int(key.partition(b"=")[2])] = float(altered)/float(value)
        self.assertEqual(sorted(ratios), list(range(50, 71)))
        self.assertAlmostEqual(ratios[60], .84)
        for i in range(1, 11):
            self.assertAlmostEqual(ratios[60-i], ratios[60+i])
            self.assertLess(ratios[60+i-1], ratios[60+i])
            self.assertLess(ratios[60+i], 1.)

    def test_preserve_failed_return_windows_on_the_same_recording(self):
        base = self.original["concert-release"]
        for name, arm in self.arms.items():
            release = self.data[name+"-release"]
            self.assertEqual(release["inputSha256"], base["inputSha256"])
            self.assertEqual(release["packSha256"]["trial"], arm["model"])
            self.assertLess(max(row["peak"] for row in release["trialBursts"]), .98)
            failed = []
            for row, reference in zip(release["rows"], base["rows"], strict=True):
                self.assertEqual(row["recorded"], reference["recorded"])
                self.assertEqual(row["trial"]["events"], reference["trial"]["events"])
                delta = row["trial"]["releasedMinusHeldDb"] - row["recorded"]["releasedMinusHeldDb"]
                if abs(delta) > 2.:
                    failed.append(row["velocity"])
            self.assertEqual(failed, [49, 96] if name == "loading" else [])

    def test_shorter_c4_holds_without_claiming_every_window_improves(self):
        reference = {e["note"]: e for e in reports("bridge-decay")["calibration"]["rows"]}
        gaps, errors = {}, {}
        for name in self.arms:
            held = self.data[name+"-held"]
            self.assertEqual([item["render"]["note"] for item in held], list(NOTES))
            for item in held:
                note = item["render"]["note"]
                result = held_pressure.comparison(reference[note], item["render"])
                self.assertEqual(result, item["comparison"])
                gaps[name, note] = next(r["modelMinusMedianDb"] for r in result["readings"]
                                        if r["seconds"] == 2.)
                errors[name, note] = [r["modelMinusMedianDb"] for r in result["readings"]]
        self.assertGreater(gaps["contact", 60], 11.)
        self.assertLess(abs(gaps["return", 60]), 2.5)
        self.assertGreater(abs(gaps["return", 72]), abs(gaps["contact", 72]))
        for note in NOTES:
            before, after = errors["contact", note], errors["return", note]
            self.assertEqual([x is None for x in before], [x is None for x in after])
            self.assertLess(mean(abs(x) for x in after if x is not None),
                            mean(abs(x) for x in before if x is not None))

    def test_silent_key_response_and_high_neighbor_control(self):
        self.assertEqual(self.index["intervals"], [list(pair) for pair in INTERVALS])
        for name, arm in self.arms.items():
            for n, r in INTERVALS:
                pair = []
                for receiver in (r, r+1):
                    data = self.data[f"{name}-receiver-{n}-{receiver}"]
                    self.assertEqual((data["driver"], data["receiver"]), (n, receiver))
                    self.assertEqual(data["packSha256"], arm["model"])
                    self.assertEqual(data["probeSha256"], arm["receiver"])
                    self.assertEqual(data["tailWindowFrames"], [36000, 69600])
                    self.assertEqual(data["shiftsMs"], [-5, 0, 5])
                    for state in ("connected", "disconnected"):
                        case = data[state]
                        self.assertEqual(case["same"], state == "disconnected")
                        for values in case["rows"].values():
                            self.assertLess(values["maxSystemErrorJ"], 1.e-8)
                            if state == "disconnected":
                                self.assertEqual(values["receiverMaxJ"], 0.)
                    pair.append(data["connected"])
                target, neighbor = pair
                base = self.original[f"concert-receiver-{n}-{r}"]["connected"]
                self.assertLess(abs(target["driverDbfs"] - base["driverDbfs"]), 1.5)
                self.assertGreater(target["rows"]["held"]["receiverMaxDb"] -
                                   base["rows"]["held"]["receiverMaxDb"], -1.)
                for a, b, c in zip(*(p["deltaOverDriverDb"] for p in (target, neighbor, base)),
                                   strict=True):
                    self.assertGreater(a - b, 20.)
                    self.assertGreater(a - c, -1.)
                if n == 48 and name == "return":
                    tail = target["rows"]["held"]["receiverTailOverInputDb"]
                    self.assertLess(tail - base["rows"]["held"]["receiverTailOverInputDb"], -1.5)
