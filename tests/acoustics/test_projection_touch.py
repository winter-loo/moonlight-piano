from hashlib import sha256
import json
import runpy
import unittest
from zipfile import ZipFile

from tools.acoustics import adjacent_touch, attack_trial, touch_ladder, touch_response


class ProjectionTouch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = attack_trial.ROOT / "docs/audio/evidence/full-keyboard"
        with ZipFile(path / "projection-touch.zip") as archive:
            cls.files = {k[:-5]: json.loads(archive.read(k)) for k in archive.namelist()}
        with ZipFile(path / "radiation-projection.zip") as archive:
            cls.ids = json.loads(archive.read("index.json"))["arms"]
        cls.build = staticmethod(runpy.run_path(
            str(attack_trial.BASE.with_name("resistive_decay_trial.py"))
        )["build"])

    def test_same_renderers_and_independent_velocity_steps(self):
        arms = self.files["index"]["arms"]
        self.assertCountEqual(arms, ("projection", "concert"))
        for variant, ids in arms.items():
            self.assertEqual(ids, self.ids[variant])
            self.assertEqual(ids["model"], sha256(self.build(variant)).hexdigest())
            steps = self.files[variant+"-adjacent"]
            self.assertEqual(steps["packSha256"], ids["model"])
            self.assertEqual(steps["rendererSha256"], ids["renderer"])
            self.assertEqual((steps["rateHz"], steps["frames"], steps["block"]), (48000, 5760, 128))
            self.assertCountEqual([row["note"] for row in steps["notes"]], touch_ladder.NOTES)
            digests = set()
            for note in steps["notes"]:
                summary = adjacent_touch.steps(note["rows"])
                self.assertEqual(summary, note["steps"])
                self.assertEqual(summary["flagged"], [])
                for r in note["rows"]:
                    self.assertEqual(r["note"], note["note"])
                    self.assertTrue(0. < r["peak"] < 1.)
                    digests.add(r["floatWavSha256"])
            self.assertEqual(len(digests), 381)

    def test_continuous_pass_uses_one_anchor(self):
        manifest = sha256((touch_ladder.DEFAULT_OUTPUT / "manifest.json").read_bytes()).hexdigest()
        self.assertEqual(self.files["index"]["midiManifestSha256"], manifest)
        for name, ids in self.files["index"]["arms"].items():
            take = self.files[name+"-ladder"]
            self.assertEqual(take["packSha256"], ids["model"])
            self.assertEqual(take["rendererSha256"], ids["renderer"])
            report = take["report"]
            self.assertEqual(report["manifestSha256"], manifest)
            self.assertAlmostEqual(report["anchor"]["adjustedAnchorLufs"], -32., places=5)
            self.assertLess(report["peak4x"], 1.)
            self.assertEqual([s["shiftMs"] for s in report["readings"]], list(attack_trial.SHIFTS_MS))
            for s in report["readings"]:
                rows = s["rows"]
                self.assertEqual([(r["frame"], r["midiNote"], r["velocity"]) for r in rows],
                                 touch_ladder.events())
                for note in touch_ladder.NOTES:
                    levels = [r["bodyDbfs"] for r in rows if r["midiNote"] == note]
                    minimum = min(b-a for a, b in zip(levels, levels[1:]))
                    self.assertGreater(minimum, 0.)
                    self.assertEqual(minimum, s["spacing"][str(note)]["minStepDb"])

    def test_rise_time_and_spectral_centroid_move_in_opposite_directions(self):
        first, second = (self.files[name+"-attack"] for name in ("projection", "concert"))
        self.assertEqual(first["inputSha256"], second["inputSha256"])
        for name, ids in self.files["index"]["arms"].items():
            attack = self.files[name+"-attack"]
            self.assertEqual(attack["packSha256"]["trial"], ids["model"])
            self.assertEqual(attack["rendererSha256"], ids["renderer"])
            intervals = touch_response.response(attack)
            self.assertEqual(intervals, self.files[name+"-intervals"])
            for group, results in attack["groups"].items():
                self.assertTrue(all(r["minStepDb"] > 0 for r in intervals[group]))
                self.assertEqual(attack_trial.summarize(results["rows"], "trial"),
                                 results["meanAbsoluteErrors"]["trial"])
        for group in attack_trial.NOTES:
            old, new = (q["groups"][group] for q in (first, second))
            for a, b in zip(old["rows"], new["rows"], strict=True):
                self.assertEqual(a["reference"], b["reference"])
            before, after = (q["meanAbsoluteErrors"]["trial"][1] for q in (old, new))
            self.assertLess(after["riseMs"], before["riseMs"])
            for metric in ("attack.centroidHz", "body.centroidHz"):
                self.assertGreater(after[metric], before[metric])
