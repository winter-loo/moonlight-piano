from hashlib import sha256
import json
import math
from pathlib import Path
import runpy
import unittest
from zipfile import ZipFile

from tools.acoustics import bridge_profile, held_pressure


class BridgeProfile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        location = held_pressure.REFERENCE.parent
        with ZipFile(location / "bridge-profile.zip") as z:
            cls.data = {Path(k).stem: json.loads(z.read(k)) for k in z.namelist()}
        cls.index = cls.data["index"]
        cls.trial = runpy.run_path(str(bridge_profile.FIXTURE))
        cls.references = {}
        for name, sha in cls.index["references"].items():
            filename = location / (name + ".zip")
            if sha256(filename.read_bytes()).hexdigest() != sha:
                raise ValueError("reference archive changed")
            with ZipFile(filename) as z:
                cls.references[name] = {Path(k).stem: json.loads(z.read(k)) for k in z.namelist()}

    def test_smooth_profile_of_shared_inverse_mass(self):
        raw, parent = self.trial["build"](), self.trial["PARENT"]["build"]()
        self.assertEqual(sha256(raw).hexdigest(), self.index["arm"]["model"])
        self.assertEqual(sha256(parent).hexdigest(), self.index["parent"])
        self.assertEqual(self.index["parent"], self.references["order-transfer"]["index"]["arms"]["upper"])
        knots = self.trial["KNOTS_HZ"]
        for group, profile in enumerate(self.trial["PROFILES"]):
            self.assertEqual(list(profile), self.index["profile"][group*8:group*8+8])
            for hz, change in zip(knots, (0., *profile, 0.), strict=True):
                self.assertAlmostEqual(self.trial["scale"](hz, profile), 1.+change)
        count = 0
        for line, new in zip(parent.splitlines(), raw.splitlines(), strict=True):
            if line.startswith(b"board_mode="):
                old, current = (list(map(float, data[11:].split(b","))) for data in (line, new))
                self.assertEqual((old[:2], old[5:]), (current[:2], current[5:]))
                factor = self.trial["scale"](old[0], self.trial["PROFILES"][int(count >= 14)])
                for col in (2, 3, 4):
                    self.assertTrue(math.isclose(old[col], current[col]*factor, rel_tol=1.e-10))
                count += 1
            elif line.startswith(b"unloaded_tuning_cents="):
                before, after = (list(map(float, x.split(b"=")[1].split(b","))) for x in (line, new))
                before[40-21] += self.index["unloadedCents"]["40"]
                for a, b in zip(before, after, strict=True):
                    self.assertAlmostEqual(a, b, 10)
            elif not line.startswith(b"instrument_id="):
                self.assertEqual(line, new)
        self.assertEqual(count, 212)

    def test_linear_estimates_recomputed_from_rounded_profile(self):
        readings = bridge_profile.compare(bridge_profile.PRIMARY)
        self.assertEqual(readings["referenceSha256"], self.references["order-transfer"]["index"]["arms"]["board"])
        self.assertEqual(readings["profileSha256"], self.index["arm"]["model"])
        self.assertEqual(len(readings["intervals"]), 3)
        for i, row in enumerate(readings["intervals"]):
            self.assertEqual([row["driver"], row["receiver"]], self.index["intervals"][i])
            for value, estimate in zip(row["gainDb"], self.index["linearEstimatesDb"][i], strict=True):
                self.assertAlmostEqual(value, estimate, delta=.001)
        for pair in ((20, 32), (60, 73), (96, 115)):
            with self.assertRaises(ValueError):
                bridge_profile.estimate(None, None, None, *pair, 1)

    def test_unloaded_e2_correction_preserves_the_target(self):
        prior = self.references["order-transfer"]["upper-pitch40"]
        errors = [row["dominantFundamentalErrorCents"] for row in prior["rows"]]
        self.assertEqual(errors, self.index["inputErrors"])
        self.assertEqual(round(-.5*(min(errors)+max(errors)), 3), self.index["unloadedCents"]["40"])
        now = self.data["profile-pitch40"]
        self.assertEqual(now["model"], self.index["arm"]["model"])
        self.assertEqual(now["probe"], prior["probe"])
        self.assertEqual(len(now["rows"]), 5)
        for row, old in zip(now["rows"], prior["rows"], strict=True):
            for name in ("rate", "velocity", "note", "targetHz"):
                self.assertEqual(row[name], old[name])
            self.assertLess(abs(row["dominantFundamentalErrorCents"]), .20)
        others = self.data["profile-checks"]
        self.assertEqual(others["model"], self.index["arm"]["model"])
        self.assertCountEqual([r["note"] for r in others["rows"]], [41, 43, 48, 60, 72, 55, 74])
        self.assertTrue(all(abs(r["dominantFundamentalErrorCents"]) < 1. for r in others["rows"]))

    def test_receiver_controls_with_driver_level_failure(self):
        for n, r in self.index["intervals"]:
            base = self.references["order-transfer"][f"board-{n}-{r}"]["connected"]
            anchor = self.references["radiation-projection"][f"concert-receiver-{n}-{r}"]["connected"]
            records = [self.data[f"profile-{n}-{key}"] for key in (r, r+1)]
            for key, record in zip((r, r+1), records, strict=True):
                self.assertEqual((record["driver"], record["receiver"]), (n, key))
                self.assertEqual(record["packSha256"], self.index["arm"]["model"])
                self.assertEqual(record["probeSha256"], self.index["orderProbe"])
                self.assertTrue(record["disconnected"]["same"])
                self.assertFalse(record["connected"]["same"])
                for row in record["disconnected"]["rows"].values():
                    self.assertEqual(row["receiverMaxJ"], 0.)
                    for t in row["partialEnergy"]["rows"]:
                        self.assertEqual(sum(t["receiverMeanJ"]), 0.)
            trial, neighbor = (x["connected"] for x in records)
            self.assertEqual(trial["rows"]["rest"]["audio"], neighbor["rows"]["rest"]["audio"])
            self.assertEqual(abs(trial["driverDbfs"] - anchor["driverDbfs"]) > 1.5, n == 60)
            for i, shift in enumerate((-5, 0, 5)):
                delta = trial["deltaOverDriverDb"][i]
                self.assertGreater(delta - neighbor["deltaOverDriverDb"][i], 27.)
                self.assertGreater(delta - base["deltaOverDriverDb"][i], -2.)
                ratios, levels = [], []
                for item in (trial, base):
                    row = item["rows"]["held"]
                    self.assertLess(row["maxSystemErrorJ"], 1.e-8)
                    late = row["partialEnergy"]["rows"][6+i]
                    band = item["tailBands"]["rows"][3+i]
                    self.assertEqual((late["shiftMs"], band["shiftMs"]), (shift, shift))
                    ratios.append(late["receiverMeanJ"][1]/row["inputJ"])
                    levels.append(band["deltaDbfs"]+10*math.log10(band["powerFractions"][1]))
                self.assertGreater(10*math.log10(ratios[0]/ratios[1]), 8.)
                self.assertGreater(levels[0]-levels[1], 6.)
        release = self.data["profile-release"]
        self.assertEqual(release["inputSha256"], self.references["order-transfer"]["upper-release"]["inputSha256"])
        self.assertEqual([r["velocity"] for r in release["rows"]], [49, 80, 96])
        for row in release["rows"]:
            self.assertLess(abs(row["trial"]["releasedMinusHeldDb"]-row["recorded"]["releasedMinusHeldDb"]), 2.)
