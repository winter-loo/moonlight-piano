from hashlib import sha256
import json
import runpy
import unittest
from zipfile import ZipFile

from tools.acoustics import attack_trial as a, touch_response as t


class TouchResponse(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with ZipFile(a.ROOT / "docs/audio/evidence/full-keyboard/touch-response.zip") as z:
            cls.files = {k[:-5]: json.loads(z.read(k)) for k in z.namelist()}
        cls.models = runpy.run_path(str(a.BASE.with_name("mobility_trial.py")))

    def test_host_change_and_curve_are_separable(self):
        arms = self.files["index"]["arms"]
        for name in ("balanced", "touch"):
            body = self.models["build"](name)
            self.assertEqual(sha256(body).hexdigest(), arms[name]["model"])
            attack = self.files[name+"-attack"]
            self.assertEqual(arms[name]["renderer"], attack["rendererSha256"])
            self.assertEqual(arms[name]["model"], attack["packSha256"]["trial"])
            release = self.files[name+"-release"]
            self.assertEqual(arms[name]["model"], release["packSha256"]["trial"])
            for row in release["rows"]:
                self.assertLessEqual(abs(row["trial"]["releasedMinusHeldDb"]
                                         - row["recorded"]["releasedMinusHeldDb"]), 2.)
            self.assertLess(max(r["peak"] for r in release["trialBursts"]), .98)
        old = self.files["balanced-attack"]
        new = self.files["touch-attack"]
        self.assertEqual(old["inputSha256"], new["inputSha256"])
        self.assertEqual(len(self.files["host-check"]), 6)
        for check in self.files["host-check"]:
            self.assertEqual(check["fd"], check["vu"])
            self.assertEqual(check["trial"] == check["vu"], check["v"] == 96)
        self.assertEqual(self.files["balanced-release"]["trialBursts"],
                         self.files["touch-release"]["trialBursts"])
        for group in a.NOTES:
            rows = [s["groups"][group]["rows"] for s in (old, new)]
            for x, y in zip(*rows, strict=True):
                n, v = x["midiNote"], x["velocity"]
                self.assertEqual((y["midiNote"], y["velocity"]), (n, v))
                self.assertEqual(x["reference"], y["reference"])
                fixed = v == 96 or (n >= 80 and v == 49)
                self.assertEqual(x["trial"]["floatWavSha256"] == y["trial"]["floatWavSha256"], fixed)
                self.assertEqual(x["trial"]["values"] == y["trial"]["values"], fixed)

    def test_recompute_contrasts_and_check_regression(self):
        for name in ("balanced", "touch"):
            arm = self.files[name+"-attack"]
            for group in arm["groups"].values():
                self.assertEqual(a.summarize(group["rows"], "trial"), group["meanAbsoluteErrors"]["trial"])
            self.assertEqual(t.response(arm), self.files[name+"-intervals"])
        for group in a.NOTES:
            old = self.files["balanced-intervals"][group]
            new = self.files["touch-intervals"][group]
            for x, y in zip(old, new, strict=True):
                self.assertGreater(y["minStepDb"], 0.)
                for before, after in zip(x["meanAbsoluteDb"], y["meanAbsoluteDb"], strict=True):
                    self.assertLess(after, before)
        old = self.files["balanced-intervals"]["development"][1]["notes"]
        new = self.files["touch-intervals"]["development"][1]["notes"]
        worse = [x["note"] for x, y in zip(old, new, strict=True)
                 if abs(x["intervals"][0]["errorDb"]) < abs(y["intervals"][0]["errorDb"])]
        self.assertEqual(worse, [76])

    def test_cannot_misplace_or_duplicate_a_strike(self):
        report = json.loads(json.dumps(self.files["touch-attack"]))
        rows = report["groups"]["development"]["rows"]
        rows.append(rows[0])
        with self.assertRaises(ValueError):
            t.response(report)
        rows.pop()
        rows.pop()
        with self.assertRaises(ValueError):
            t.response(report)
