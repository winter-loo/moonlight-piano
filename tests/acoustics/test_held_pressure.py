from copy import deepcopy
from hashlib import sha256
import json
import runpy
from statistics import median
import unittest
from zipfile import ZipFile

import numpy as np

from tools.acoustics import held_pressure as h, keyboard_balance as kb


class HeldPressure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = h.b.ROOT / "fixtures/physical-keyboard"
        cls.trial = runpy.run_path(str(root / "resistive_decay_trial.py"))
        with ZipFile(h.REFERENCE.parent / "resistive-decay.zip") as z:
            cls.files = {n[:-5]: json.loads(z.read(n)) for n in z.namelist()}
        cls.arms = cls.files["index"]["arms"]

    def test_same_windows_compared_against_the_original_three_takes(self):
        self.assertEqual(self.arms["balanced"]["model"],
                         sha256(self.trial["MOBILITY"]["build"]("balanced")).hexdigest())
        for label in ("balanced", "decay"):
            item = self.files[label+"-pressure"]
            arm = self.arms[label]
            self.assertEqual(item, h.report(item["renders"], arm["model"], arm["renderer"]))
            self.assertEqual([g["centralCount"] for g in item["groups"]], [41, 31, 21, 5])
            self.assertEqual(sum(sum(g["counts"].values()) for g in item["groups"]), 16 * 9)
            self.assertEqual(len({r["floatWavSha256"] for r in item["renders"]}), 16)
            release = self.files[label+"-release"]
            self.assertEqual(release["packSha256"]["trial"], arm["model"])
            for r in release["rows"]:
                self.assertLessEqual(abs(r["trial"]["releasedMinusHeldDb"]
                                         - r["recorded"]["releasedMinusHeldDb"]), 2.)
            self.assertLess(max(x["peak"] for x in release["trialBursts"]), .98)
        before, after = [self.files[k+"-pressure"] for k in ("balanced", "decay")]
        for a, b in zip(before["groups"], after["groups"], strict=True):
            self.assertLess(b["meanAbsoluteDb"], a["meanAbsoluteDb"])
        self.assertEqual(after["groups"][-1]["counts"]["unresolved"], 31)
        differences = {}
        for r in after["comparisons"]:
            differences[r["note"]] = r["readings"][3]["modelMinusMedianDb"]
        self.assertLess(abs(differences[36]), .03)
        self.assertGreater(differences[60], 10.)
        self.assertIsNone(differences[108])

    def test_reject_missing_keys_triggers_and_unusable_reference_window(self):
        rows = deepcopy(self.files["decay-pressure"]["renders"])
        with self.assertRaises(ValueError):
            h.report(rows[::-1], "pack", "host")
        rows[0]["events"] = h.events(60)
        with self.assertRaises(ValueError):
            h.report(rows, "pack", "host")
        x = np.zeros((int(h.RATE*h.DURATION), 2))
        # 290 ms is inside the central window but past the end of the early one.
        for frame in (0, 24000, 24000 + 48 * 290):
            x[frame] = .1
            with self.assertRaises(ValueError):
                h.observe(x, 60, "digest")
            x[frame] = 0.
        x[24000:] = (.25, -.25)
        trace = h.observe(x, 60, "digest")
        self.assertEqual(trace["pressure"]["levels"][1]["relativeDb"], [0.] * 10)

    def test_shared_pickups_preserve_the_entire_physical_configuration(self):
        before, after = [self.trial["build"](v) for v in ("decay", "balanced")]
        for tag, data in (("decay", before), ("projected", after)):
            self.assertEqual(sha256(data).hexdigest(), self.arms[tag]["model"])
            x = self.files[tag+"-prefix"]
            self.assertEqual(self.arms[tag]["model"], x["packSha256"])
            self.assertEqual(self.arms[tag]["probe"], x["probeSha256"])
            self.assertEqual(x["allKeys"], kb.summarize(x["rows"], 21, 108))
            self.assertEqual(x["central"], kb.summarize(x["rows"], 30, 93))
            self.assertLess(x["allKeys"]["maxSystemBalanceErrorJ"], 1.e-8)
        for a, b in zip(before.splitlines(), after.splitlines(), strict=True):
            if a == b or a.startswith(b"instrument_id="):
                continue
            tag = a.partition(b"=")[0]
            offset = {b"board_mode": 3, b"hammer_radiation_mode": 2}[tag]
            left, right = a.split(b","), b.split(b",")
            self.assertEqual(left[:offset], right[:offset])
            self.assertEqual(left[offset+2:], right[offset+2:])
        old, new = [self.files[k+"-prefix"] for k in ("decay", "projected")]
        for a, b in zip(old["rows"], new["rows"], strict=True):
            self.assertEqual(a["maxSystemBalanceErrorJ"], b["maxSystemBalanceErrorJ"])
        for field in ("stereoDb", "monoDb"):
            self.assertEqual(old["allKeys"][field]["fromNote"], 81)
            self.assertLess(new["allKeys"][field]["maxStepDb"], .76)
        self.assertLess(new["allKeys"]["maxMonoLossDb"], 1.19)

    def test_transfers_and_raised_key_controls(self):
        meta = self.files["index"]
        original = h.REFERENCE.parent / "bridge-mobility.zip"
        self.assertEqual(sha256(original.read_bytes()).hexdigest(), meta["receiverSource"])
        with ZipFile(original) as z:
            for n, r in meta["intervals"] + meta["adjacent"]:
                base = json.loads(z.read(f"body-receiver-{n}-{r}.json"))["connected"]
                t = self.files[f"decay-receiver-{n}-{r}"]
                self.assertEqual(t["packSha256"], self.arms["decay"]["model"])
                self.assertEqual(t["probeSha256"], self.arms["decay"]["receiver"])
                connected = t["connected"]
                self.assertFalse(connected["same"])
                self.assertTrue(t["disconnected"]["same"])
                for mode in (connected, t["disconnected"]):
                    for row in mode["rows"].values():
                        self.assertLess(row["maxSystemErrorJ"], 1.e-8)
                self.assertLess(abs(connected["driverDbfs"] - base["driverDbfs"]), 1.5)
                if [n, r] in meta["intervals"]:
                    field = "receiverTailOverInputDb"
                    self.assertGreater(connected["rows"]["held"][field], base["rows"]["held"][field])
                    for x, y in zip(connected["deltaOverDriverDb"], base["deltaOverDriverDb"], strict=True):
                        self.assertGreater(x, y)

    def test_transposed_layout_is_bit_identical_on_both_sample_rates(self):
        for kind in ("prototype", "retained"):
            trial = self.files[kind+"-layout"]
            self.assertEqual(trial["model"], self.arms["decay"]["model"])
            self.assertEqual(trial["hosts"]["before"], self.arms["decay"]["probe"])
            self.assertEqual(len(trial["rows"]), 16)
            self.assertCountEqual([r["rate"] for r in trial["rows"]], [44100, 48000] * 8)
            for i, r in enumerate(trial["rows"]):
                self.assertEqual([r["rate"], r["note"], r["velocity"]], trial["tasks"][i])
                self.assertEqual(r["order"], ["after", "before"] if i % 2 else ["before", "after"])
                self.assertEqual(r["sha256"]["before"], r["sha256"]["after"])
                self.assertEqual(set(r["sha256"]["before"]),
                                 {"stereo.f32le", "board-modes.f64le", "mechanics.json"})
            for field, summary in trial["summary"].items():
                changes = [(1.-r["timings"]["after"][field]/r["timings"]["before"][field])*100
                           for r in trial["rows"]]
                self.assertEqual(summary["medianSavingPercent"], median(changes))
                self.assertEqual(summary["faster"], sum(x > 0 for x in changes))
