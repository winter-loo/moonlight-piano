from copy import deepcopy
from hashlib import sha256
import json
import runpy
import unittest
from zipfile import ZipFile

import numpy as np

from tools.acoustics import adjacent_touch as at, attack_trial as trial, touch_ladder as ladder


class AdjacentTouch(unittest.TestCase):
    @staticmethod
    def rows():
        return [dict(velocity=i, note=60, levelDbfs=-70+.25*i, centroidHz=200.)
                for i in at.VELOCITIES]

    def test_limits_reversal_and_centroid_denominator(self):
        rows = self.rows()
        self.assertEqual(at.steps(rows)["flagged"], [])
        rows[1].update(levelDbfs=rows[0]["levelDbfs"]+.5, centroidHz=206.)
        summary = at.steps(rows)
        self.assertEqual([s["fromVelocity"] for s in summary["flagged"]], [2])
        changed = deepcopy(rows)
        changed[1]["centroidHz"] = 206.1
        report = at.steps(changed)
        self.assertEqual(report["largestPercent"]["fromVelocity"], 1)
        self.assertAlmostEqual(report["largestPercent"]["percent"], 3.05)
        self.assertEqual(report["minimumDb"]["db"], 0.)
        changed[1]["levelDbfs"] += .002
        report = at.steps(changed)
        self.assertEqual(report["largestDb"]["fromVelocity"], 1)
        self.assertGreater(report["largestDb"]["db"], .5)
        self.assertLess(report["minimumDb"]["db"], 0.)

    def test_require_finite_ordered_data(self):
        rows = self.rows()
        for group in (rows[:-1], rows[::-1], rows + [rows[-1]], rows[:5]+rows[6:]):
            with self.assertRaises(ValueError):
                at.steps(group)
        rows[0]["note"] += 1
        with self.assertRaises(ValueError):
            at.steps(rows)
        for field, value in (("centroidHz", 0.), ("centroidHz", np.nan), ("levelDbfs", np.inf)):
            bad = self.rows()
            bad[1][field] = value
            with self.assertRaises(ValueError):
                at.steps(bad)
        for x in (np.zeros((at.FRAMES, 2)), np.ones((at.FRAMES, 2)), np.zeros((1, 2))):
            with self.assertRaises(ValueError):
                at.observe(x, 60, 1, "digest")

    def test_opposite_polarity_channels_preserve_stereo_level_and_centroid(self):
        x = np.sin(2*np.pi*500*np.arange(at.FRAMES)/at.RATE)*.25
        out = at.observe(np.column_stack((x, -x)), 60, 1, "digest")
        self.assertAlmostEqual(out["levelDbfs"], -15.05149978, places=5)
        self.assertAlmostEqual(out["centroidHz"], 500., places=3)


class MeasuredVelocitySteps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with ZipFile(trial.ROOT / "docs/audio/evidence/full-keyboard/velocity-steps.zip") as z:
            cls.reports = {k[:-5]: json.loads(z.read(k)) for k in z.namelist()}
        build = runpy.run_path(str(trial.BASE.with_name("mobility_trial.py")))["build"]
        cls.packs = {k: sha256(build(k)).hexdigest() for k in ("balanced", "touch")}

    def test_fresh_strokes_at_all_velocities(self):
        data = self.reports["touch-adjacent"]
        self.assertEqual(data["packSha256"], self.packs["touch"])
        self.assertEqual(data["rendererSha256"], self.reports["touch-ladder"]["rendererSha256"])
        self.assertEqual((data["rateHz"], data["frames"], data["block"]), (48000, 5760, 128))
        self.assertCountEqual([x["note"] for x in data["notes"]], ladder.NOTES)
        digests = set()
        for x in data["notes"]:
            summary = at.steps(x["rows"])
            self.assertEqual(x["steps"], summary)
            self.assertFalse(summary["flagged"])
            for r in x["rows"]:
                self.assertEqual(r["note"], x["note"])
                self.assertTrue(0. < r["peak"] < 1.)
                digests.add(r["floatWavSha256"])
        self.assertEqual(len(digests), 381)

    def test_continuous_pass_at_one_reference_gain(self):
        manifest = sha256((ladder.DEFAULT_OUTPUT / "manifest.json").read_bytes()).hexdigest()
        self.assertEqual(manifest, self.reports["index"]["midiManifestSha256"])
        for name, digest in self.packs.items():
            take = self.reports[name+"-ladder"]
            self.assertEqual(take["packSha256"], digest)
            data = take["report"]
            self.assertEqual(data["manifestSha256"], manifest)
            self.assertLess(data["peak4x"], 1.)
            self.assertAlmostEqual(data["anchor"]["adjustedAnchorLufs"], -32., places=5)
            self.assertEqual(tuple(r["shiftMs"] for r in data["readings"]), tuple(trial.SHIFTS_MS))
            for x in data["readings"]:
                self.assertEqual([(r["frame"], r["midiNote"], r["velocity"]) for r in x["rows"]],
                                 ladder.events())
                for note in ladder.NOTES:
                    levels = [r["bodyDbfs"] for r in x["rows"] if r["midiNote"] == note]
                    self.assertEqual(min(np.diff(levels)), x["spacing"][str(note)]["minStepDb"])
                    self.assertGreater(min(np.diff(levels)), 0.)
