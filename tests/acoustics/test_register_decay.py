from hashlib import sha256
from itertools import product
import json
import runpy
import unittest
from zipfile import ZipFile

import numpy as np

from tools.acoustics import register_decay as rd


class RegisterDecay(unittest.TestCase):
    def test_replay_all_frozen_ordinal_comparisons(self):
        base = rd.ROOT / "docs/audio/evidence/full-keyboard"
        trial = runpy.run_path(str(rd.ROOT / "fixtures/physical-keyboard/pressure_trial.py"))
        with ZipFile(base / "register-decay.zip") as archive:
            def load(name):
                return json.loads(archive.read(name + ".json"))

            index, reference, protocol = load("index"), load("library"), load("protocol")
            self.assertEqual(reference["source"], rd.SOURCE)
            self.assertEqual(len(reference["rows"]), 90)
            self.assertTrue(reference["attribution"])
            self.assertEqual(sorted(protocol["notes"]), list(rd.NOTES))
            self.assertEqual(index["renderer"], protocol["renderer"])
            for label in trial["NAMES"]:
                pack = sha256(trial["build"](label)).hexdigest()
                self.assertEqual(pack, index["models"][label])
                self.assertEqual(pack, protocol["models"][index["keys"][label]])
                saved = load(label)
                renders = saved["renders"]
                for row in renders:
                    self.assertLess(row["peak"], .98)
                    self.assertEqual(row["frames"], 456000)
                    self.assertEqual(row["onsetFrames"], [24000])
                    self.assertIsNone(row["layer"])
                replay = rd.report(reference, renders, pack, index["renderer"])
                replay.pop("reference")
                self.assertEqual(json.loads(json.dumps(replay)), saved)
                counts = [g["counts"] for g in replay["byRegister"]]
                self.assertEqual(sum(sum(group.values()) for group in counts), 270)
                self.assertTrue(any(group.get("unresolved") for group in counts))
                self.assertTrue(any(group.get("above") or group.get("below") for group in counts))

    def test_predeclared_full_keyboard_inputs(self):
        trial = runpy.run_path(str(rd.ROOT / "fixtures/physical-keyboard/pressure_trial.py"))
        versions = {
            "body": "497b966dd62937449aff5b8b380dc465e1a5651f7f69d5b0e42d37fb0376c2f2",
            "pressure": "c001acd9f1adff78f3190c17bb2716aa619eb6991535690beec8d5d2f4fdb989",
            "polarization": "adc677418ded2677f48bc9a0ed6e7ea7adcb45417d00e477235a55ef09ceccb9",
        }
        inputs = []
        for name, digest in versions.items():
            data = trial["build"](name)
            self.assertEqual(sha256(data).hexdigest(), digest)
            inputs.append(data.decode("ascii").splitlines())
        changed = []
        for a, b, c in zip(*inputs, strict=True):
            if a.startswith("instrument_id="):
                continue
            if a != b:
                self.assertTrue(a.startswith("hammer_radiation_mode="))
                changed.append(float(a.split("=")[1].split(",")[0]))
            if b != c:
                self.assertTrue(b.startswith("course="))
                old, new = b.split(","), c.split(",")
                self.assertEqual(old[:4]+old[5:], new[:4]+new[5:])
                self.assertLess(float(new[4]), float(old[4]))
        self.assertEqual(len(changed), 13)
        self.assertLess(max(changed), 253.)

    def test_detect_and_follow_a_known_exponential(self):
        step = rd.RATE // 200
        signals = np.zeros((step*6, 2))
        signals[step:2*step] = .004
        signals[step*2:step*3] = .011
        signals[step*3:] = 1.
        self.assertEqual(rd.detect(signals), [step, 2*step, 3*step])
        t = np.arange(9*rd.RATE) / rd.RATE
        y = .1*np.sin(2*np.pi*440*t)*10**(-5*t/20)
        x = np.pad(np.column_stack((y, -y)), ((rd.RATE//2, 0), (0, 0)))
        row = rd.observe(x, 69, "model")
        self.assertEqual(row["onsetFrames"], [24000])
        for i, window in enumerate(row["alignments"]):
            self.assertEqual(window["start"], rd.RATE//2+round(rd.SHIFTS[i]*rd.RATE))
            self.assertEqual(window["flags"], ["ok"]*len(rd.CENTERS))
            np.testing.assert_allclose(window["relativeDb"], -5*(np.array(rd.CENTERS)-.2), atol=.0001)
            self.assertAlmostEqual(window["body"]["centroidHz"], 440., delta=.1)
        self.assertIn("note_on,69,", rd.score(69))
        self.assertIn("note_off,69,", rd.score(69))
        with self.assertRaises(ValueError):
            rd.observe(x[1:], 69, "wrong duration")
        x[1, 1] = .01
        with self.assertRaises(ValueError):
            rd.observe(x, 69, "early activity")

    def test_quiet_truncated_or_overloaded_windows_are_never_evidence_of_a_short_tail(self):
        x = np.full((round(rd.RATE*3.25), 2), .1)
        x[rd.RATE//2:] = .0001
        x[rd.RATE:] = .000001
        x[2*rd.RATE:] = 0.
        window = rd.envelope(x, 0, True)
        self.assertEqual(window["flags"][3], "low-absolute")
        self.assertEqual(window["flags"][5:7], ["silent", "truncated"])
        self.assertIsNone(window["relativeDb"][5])
        self.assertEqual(rd.envelope(x[:rd.RATE], 0, True)["flags"][2], "truncated")
        self.assertEqual(rd.envelope(x[:rd.RATE+6000], 0, True)["flags"][2], "near-end")
        x[rd.RATE//3:] = .0001
        self.assertEqual(rd.envelope(x, 0, True)["flags"][2], "low-relative")
        x[0, 0] = 1.
        row = rd.observe(x, 69, "library", 3)
        self.assertTrue(row["clipped"])
        self.assertIsNone(row["alignments"][0]["attack"])
        self.assertIsNone(rd.value(row, 4, 0))
        with self.assertRaises(ValueError):
            rd.detect(np.zeros_like(x))
        with self.assertRaises(ValueError):
            rd.observe(np.full((8000, 2), np.nan), 69, "nan", 8)

    def test_every_placement_and_every_layer_is_required(self):
        def row(note, layer, level):
            size = 3 if layer is None else 9
            readings = [dict(relativeDb=[0.]+[level]*9, flags=["ok"]*10) for _ in range(size)]
            return dict(note=note, layer=layer, clipped=False, alignments=readings)

        references = [row(n, v, -float(v)) for n, v in product(rd.NOTES, rd.LAYERS)]
        models = [row(n, None, -8.) for n in rd.NOTES]
        results = rd.compare(references, models)
        self.assertEqual(len(results), 30)
        self.assertEqual(len(results[0]["readings"]), 9)
        self.assertEqual(results[0]["readings"][0]["placement"], "inside")
        groups = rd.summary(results)
        self.assertEqual(len(groups), 36)
        self.assertEqual(sum(row["counts"]["inside"] for row in groups), 270)
        self.assertTrue(all(row["medianGapDb"] == 0. for row in groups))
        layers = references[:3]
        trial = row(21, None, -1.)
        above = rd.contrast(layers, trial, 1)
        self.assertEqual((above["placement"], above["outsideDb"]), ("above", 2.))
        trial["alignments"][0]["relativeDb"][1] = -8.
        self.assertEqual(rd.contrast(layers, trial, 1)["placement"], "sensitive")
        trial = row(21, None, -15.)
        below = rd.contrast(layers, trial, 1)
        self.assertEqual((below["placement"], below["outsideDb"]), ("below", -2.))
        layers[-1]["alignments"][8]["flags"][1] = "near-end"
        self.assertEqual(rd.contrast(layers, trial, 1)["placement"], "unresolved")
        layers[-1]["alignments"][4]["flags"][0] = "low-absolute"
        self.assertIsNone(rd.contrast(layers, trial, 1)["outsideDb"])
        for subset in (references[:-1], references+[references[-1]]):
            with self.assertRaises(ValueError):
                rd.compare(subset, models)
        with self.assertRaises(ValueError):
            rd.compare(references, models[:-1])
