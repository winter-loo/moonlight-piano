import copy
from hashlib import sha256
import json
import runpy
import unittest
from zipfile import ZipFile

import numpy as np

from tools.acoustics import pressure_rise as p


class PressureRiseTest(unittest.TestCase):
    def setUp(self):
        t = np.arange(64000)/48000
        self.x = np.column_stack([np.sin(2*np.pi*115*t), np.zeros_like(t)])

    def test_stereo_hann_and_band_limits(self):
        self.assertAlmostEqual(p.power(self.x, 20000, 84), .25, places=4)
        self.assertLess(p.power(self.x, 20000, 52), .1)
        with self.assertRaises(ValueError):
            p.power(self.x, 20000, 24)
        with self.assertRaises(ValueError):
            p.power(self.x, 63999, 84)

    def test_background_is_a_flag_and_body_is_relative(self):
        full = p.observe(self.x, 48000, 84, True)
        self.assertFalse(any(full["windows"][1]["aboveBackground"]))
        self.x[:48000] *= .1
        quiet = p.observe(self.x, 48000, 84, True)
        self.assertTrue(all(quiet["windows"][1]["aboveBackground"]))
        for k, row in enumerate(p.observe(self.x*.02, 48000, 84, True)["windows"]):
            np.testing.assert_allclose(row["levelsDb"], quiet["windows"][k]["levelsDb"],
                                       rtol=0, atol=1e-10)
        self.assertNotEqual(quiet["windows"][0]["levelsDb"][0], quiet["windows"][2]["levelsDb"][0])

    def test_incomplete_strike_and_missing_background_fail(self):
        for x, start in ((self.x[:30000], 48000), (self.x, 40), (self.x[:, 0], 48000),
                         (np.zeros_like(self.x), 48000), (self.x*np.nan, 48000)):
            with self.assertRaises(ValueError):
                p.observe(x, start, 84, True)

    def test_complete_grid_requires_each_velocity_and_time_shift(self):
        record = p.observe(self.x, 48000, 84, True)
        trial = p.observe(self.x, 48000, 84, False)
        rows = [dict(note=n, velocity=v, recorded=record, model=trial) for n, v in p.CASES]
        result = p.summarize(rows)
        self.assertEqual([item["count"] for item in result[1::3]], [105, 45, 60])
        self.assertTrue(all(not item["maeDb"] and item["aboveBackgroundMaeDb"] is None
                            for item in result))
        for invalid in (rows[1:], rows+[rows[0]], rows[1:]+[rows[-1]]):
            with self.assertRaises(ValueError):
                p.summarize(invalid)
        swapped = copy.deepcopy(rows)
        swapped[-1]["model"]["windows"].reverse()
        with self.assertRaises(ValueError):
            p.summarize(swapped)
        rows[0]["model"]["windows"][0]["levelsDb"][0] = np.nan
        with self.assertRaises(ValueError):
            p.summarize(rows)

    def test_subband_and_full_strike_are_the_same_native_render(self):
        root = p.ROOT / "docs/audio/evidence/full-keyboard"
        fixture = runpy.run_path(str(p.ROOT / "fixtures/physical-keyboard/pressure_trial.py"))
        with ZipFile(root / "pressure-rise.zip") as archive, ZipFile(root / "body-response.zip") as base:
            header = json.loads(archive.read("index.json"))
            self.assertEqual(header["bodyArchiveSha256"],
                             sha256((root / "body-response.zip").read_bytes()).hexdigest())
            refs = {}
            for name in fixture["NAMES"]:
                data = json.loads(archive.read(name+"-subband.json"))
                src = base if name == "body" else archive
                strike = json.loads(src.read(name+"-attack.json"))
                self.assertEqual(data["packSha256"], sha256(fixture["build"](name)).hexdigest())
                self.assertEqual(data["packSha256"], strike["packSha256"]["trial"])
                for field in ("inputSha256", "rendererSha256", "attribution"):
                    self.assertEqual(data[field], strike[field])
                self.assertEqual(data["summary"], p.summarize(data["rows"]))
                cases = {(row["midiNote"], row["velocity"]): row
                         for group in strike["groups"].values() for row in group["rows"]}
                self.assertEqual(len(cases), 63)
                for row in data["rows"]:
                    key = row["note"], row["velocity"]
                    full = cases[key]
                    self.assertEqual(row["floatWavSha256"], full["trial"]["floatWavSha256"])
                    self.assertEqual(row["referenceOnsetFrame"], full["reference"]["onsetFrame"])
                    self.assertEqual(row["recorded"], refs.setdefault(key, row["recorded"]))
