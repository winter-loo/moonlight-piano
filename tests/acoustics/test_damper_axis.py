import hashlib
import json
from pathlib import Path
import runpy
import unittest

import numpy as np

from tools.acoustics import damper_axis as axis


DATA = axis.FIXTURE.parents[2] / "docs/audio/evidence/full-keyboard/damper-axis.json"


class DamperAxisTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads(DATA.read_bytes())

    def test_matching_felt_and_contact_only_for_damped_keys(self):
        build = runpy.run_path(str(axis.FIXTURE))["build"]
        expected = self.report["chord"]["modelSha256"]
        rows = {}
        for label in ("control", "trial"):
            raw = build(label == "trial")
            self.assertEqual(hashlib.sha256(raw).hexdigest(), expected[label])
            rows[label] = raw.decode("ascii").splitlines()
        damped = [r.split("=")[1].split(",")[0] for r in rows["control"]
                  if r.startswith("damper=") and float(r.split(",")[1]) > 0]
        contact = [r for r in rows["trial"] if r.startswith("secondary_damper_ratio=")]
        self.assertEqual(contact, [f"secondary_damper_ratio={note},0.35" for note in damped])
        self.assertEqual([r for r in rows["trial"][2:] if r not in contact], rows["control"][2:])

    def test_full_stereo_power_and_reference_window(self):
        t = np.arange(81600) / 48000
        x = np.sin(2 * np.pi * 1000 * t)
        x[t >= .6] *= .1
        stereo = np.column_stack([x, -x])
        result = axis.pressure(stereo, 600)
        self.assertAlmostEqual(result["bodyDbfs"], -3.0103, places=3)
        np.testing.assert_allclose(result["afterDb"][1:], -20., atol=.005)
        for bad in [stereo[:-1], x, np.zeros_like(stereo), np.full_like(stereo, np.nan)]:
            with self.assertRaises(ValueError):
                axis.pressure(bad, 600)

    def test_preserve_early_excess_alongside_longer_chord_tails(self):
        chord = self.report["chord"]
        self.assertEqual(chord["timesMs"], list(axis.TIMES_MS))
        for pedal, row in zip([False, True], chord["rows"], strict=True):
            events, release = axis.score(pedal)
            self.assertEqual(row["pedal"], pedal)
            self.assertEqual(row["events"], events.splitlines())
            self.assertEqual(row["releaseMs"], release)
            change = np.subtract(row["trial"]["afterDb"], row["control"]["afterDb"])
            self.assertGreater(change[axis.TIMES_MS.index(200)], 4.)
            self.assertGreater(change[axis.TIMES_MS.index(700)], 9.)
        control, trial = [self.report["c4"][arm] for arm in ("control", "trial")]
        self.assertEqual(control["inputSha256"], trial["inputSha256"])
        for arm, report in [("control", control), ("trial", trial)]:
            self.assertEqual(report["packSha256"]["trial"], chord["modelSha256"][arm])
            self.assertEqual([r["velocity"] for r in report["rows"]], [49, 80, 96])
        for old, new in zip(control["rows"], trial["rows"], strict=True):
            self.assertEqual(old["recorded"], new["recorded"])
            self.assertEqual(old["trial"]["events"], new["trial"]["events"])
            excess = new["trial"]["releasedMinusHeldDb"] - old["recorded"]["releasedMinusHeldDb"]
            self.assertGreater(excess, 10.)
