from hashlib import sha256
import json
import runpy
import unittest
from zipfile import ZipFile

from tools.acoustics import attack_trial as a, keyboard_balance as kb


SPOTS = (21, 24, 32, 33, 34, 36, 42, 48, 52, 55, 60, 72, 78, 84, 88, 92, 96, 108)
GRID = {(48000, 80, n) for n in range(21, 109)}
GRID.update((r, v, n) for r in (44100, 48000) for v in (24, 120) for n in SPOTS)


class RegisterTuning(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.trial = runpy.run_path(str(a.BASE.with_name("resistive_decay_trial.py")))
        cls.review = runpy.run_path(str(a.ROOT / "scripts/review-full-keyboard.py"))
        with ZipFile(a.ROOT / "docs/audio/evidence/full-keyboard/register-tuning.zip") as archive:
            cls.files = {name[:-5]: json.loads(archive.read(name)) for name in archive.namelist()}
        cls.arms = cls.files["index"]["arms"]
        cls.grid = {}
        for name in cls.arms:
            rows = cls.files[name+"-tuning"]["rows"]
            cls.grid[name] = {(r["rate"], r["velocity"], r["note"]): r for r in rows}

    def test_pitch_matrix_from_complete_packs(self):
        self.assertCountEqual(self.arms, ("balanced", "touch", "decay", "projection", "concert"))
        self.assertEqual(self.files["index"]["spotNotes"], list(SPOTS))
        for name, ids in self.arms.items():
            with self.subTest(name=name):
                early = name in ("balanced", "touch")
                gen = self.trial["MOBILITY"] if early else self.trial
                self.assertEqual(sha256(gen["build"](name)).hexdigest(), ids["model"])
                data = self.files[name+"-tuning"]
                self.assertTrue(data["complete"])
                self.assertEqual(data["modelSha256"], ids["model"])
                self.assertEqual(data["probeSha256"], ids["probe"])
                self.assertEqual(data["fundamentalWindowSeconds"], [.1, .7])
                self.assertEqual((data["releaseSeconds"], data["seed"]), (.75, 17))
                self.assertEqual(len(data["rows"]), len(GRID))
                self.assertEqual(set(self.grid[name]), GRID)
                self.assertEqual(self.review["summarize"](data["rows"]), data["summary"])
                misses = data["summary"]["pitchOutsideOneCentOrUnresolved"]
                self.assertEqual([r["note"] for r in misses], [34]*5 if early else [])
                for key, row in self.grid[name].items():
                    self.assertLess(row["maxSystemBalanceErrorJ"], 1e-8, key)
                    self.assertLess(row["peak"], .98, key)
                    self.assertGreater(row["inputJ"], 0., key)
                    self.assertIsNotNone(row["dominantFundamentalErrorCents"], key)

    def test_pickups_change_pressure_preserving_all_mechanical_traces(self):
        expected = self.files["index"]["identicalMechanicalReportCount"]
        for name in ("touch", "projection", "concert"):
            base = self.grid["balanced" if name == "touch" else "decay"]
            same = {i for i, r in self.grid[name].items()
                    if r["mechanicsSha256"] == base[i]["mechanicsSha256"]}
            pcm = {i for i, r in self.grid[name].items() if r["pcm"] == base[i]["pcm"]}
            self.assertEqual(len(same), expected[name])
            if name == "touch":
                self.assertEqual(len(same), 46)
                self.assertEqual(same, pcm)
            else:
                self.assertEqual(same, GRID)
                self.assertFalse(pcm)

    def test_short_window_is_distinct_from_the_pitch_window(self):
        for name, ids in self.arms.items():
            data = self.files[name+"-prefix"]
            self.assertEqual(data["packSha256"], ids["model"])
            self.assertEqual(data["probeSha256"], ids["probe"])
            self.assertEqual((data["sampleRateHz"], data["velocity"], data["frames"]),
                             (48000, 80, 6000))
            self.assertEqual([r["midiNote"] for r in data["rows"]], list(range(21, 109)))
            for row in data["rows"]:
                strike = self.grid[name][48000, 80, row["midiNote"]]
                self.assertEqual(row["maxSystemBalanceErrorJ"], strike["maxSystemBalanceErrorJ"])
                self.assertNotEqual(row["stereoF32Sha256"], strike["pcm"])
            self.assertEqual(kb.summarize(data["rows"], 21, 108), data["allKeys"])
            self.assertEqual(kb.summarize(data["rows"], 30, 93), data["central"])
        before = self.files["decay-prefix"]["allKeys"]
        self.assertEqual(before["stereoDb"]["fromNote"], 81)
        self.assertGreater(before["monoDb"]["maxStepDb"], 5.)
        for name in ("projection", "concert"):
            after = self.files[name+"-prefix"]["allKeys"]
            for metric in ("stereoDb", "monoDb"):
                self.assertLess(after[metric]["maxStepDb"], before[metric]["maxStepDb"])
