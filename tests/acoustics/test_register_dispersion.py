from copy import deepcopy
from hashlib import sha256
import json
import runpy
import unittest
from zipfile import ZipFile

import numpy as np

from tools.acoustics import attack_trial, partial_spacing, register_dispersion as rd


HERE = attack_trial.BASE.parent


def series(note, stiffness, first=1, last=17):
    t = np.arange(round(rd.RATE*1.56))/rd.RATE
    f = 440.*2**((note-69)/12)
    signal = sum(.125*np.cos(2*np.pi*f*j*np.sqrt((1+j*j*stiffness)/(1+stiffness))*t+.23*j)
                 * np.exp(-.6*t)/j for j in range(first, last+1))
    return np.column_stack((signal, -.7*signal))


class RegisterDispersion(unittest.TestCase):
    def test_positive_fits_and_unresolved_series(self):
        for n, center in ((40, .000108), (44, .000102), (48, .000116)):
            for ratio in (.97, 1., 1.03):
                expected = center*ratio
                result = rd.fit(series(n, expected), n)
                self.assertTrue(result["eligible"])
                self.assertAlmostEqual(result["fit"]["B"], expected, delta=1e-7)
        for low, high in ((2, 17), (1, 14)):
            self.assertFalse(rd.fit(series(44, .000102, low, high), 44)["eligible"])

    def test_all_velocities_and_placements_must_agree(self):
        data = [dict(velocity=v, note=40, readings=[dict(eligible=True, fit=dict(B=v*1e-9+.0001))
                                                   for _ in range(3)]) for v in (49, 80, 96)]
        self.assertEqual(rd.qualify(data), data[1]["readings"][1]["fit"]["B"])
        with self.assertRaises(ValueError):
            rd.qualify(data[1:])
        with self.assertRaises(ValueError):
            rd.qualify([data[1], *data[1:]])
        altered = deepcopy(data)
        altered[0]["readings"][2]["eligible"] = False
        self.assertIsNone(rd.qualify(altered))
        data[2]["readings"][0]["fit"]["B"] *= 1.15
        self.assertIsNone(rd.qualify(data))

    def test_register_pack_changes_only_the_supported_stiffnesses(self):
        trial = runpy.run_path(str(HERE / "register_trial.py"))
        source = json.loads((HERE / "register-dispersion.json").read_bytes())
        self.assertEqual(source["previousSha256"], rd.MEASUREMENTS)
        self.assertEqual(source["role"], "calibration")
        self.assertEqual(source["velocity"], 80)
        anchors = {int(n): v for n, v in source["anchors"].items()}
        control = trial["LOADED"]["build"]("register")
        candidate = trial["build"]()
        prior = rd.paired_priors(control, candidate, anchors)
        self.assertEqual(set(prior), set(rd.EXTENDED + rd.REUSED))
        self.assertEqual(sha256(candidate).hexdigest(),
                         "1459b304c96d2d3bf36c7f345d84447b5e39ec3a5ac682b011bdcb0651f286e7")
        for altered in (candidate+b"damper_return=60,0.06,1\n", control):
            with self.assertRaises(ValueError):
                rd.paired_priors(control, altered, anchors)

    def test_compare_absolute_intervals_when_priors_differ(self):
        def peaks(frequency, cents):
            return {"1": dict(hz=frequency, cents=0.),
                    "2": dict(hz=frequency*2*2**(cents/1200), cents=0.)}
        rows = [dict(note=44, reference=peaks(104., 7.), control=peaks(103., 2.), trial=peaks(105., 9.))]
        data = partial_spacing.summarize(rows, ("control", "trial"), from_hz=True)
        np.testing.assert_allclose(data["meanAbsoluteCents"], [5., 2.], atol=1e-9)
        for invalid in (("control",), ("control", "control"), ("control", "reference")):
            with self.assertRaises(ValueError):
                partial_spacing.summarize(rows, invalid, from_hz=True)

    def test_native_results_reproduce_the_primary_and_shared_searches(self):
        with ZipFile(rd.PREVIOUS.with_name("register-response.zip")) as archive:
            data = json.loads(archive.read("dispersion.json"))
            attacks = json.loads(archive.read("register-attack.json"))
            contour = json.loads(archive.read("register-contour.json"))
        trial = runpy.run_path(str(HERE / "register_trial.py"))
        control = trial["LOADED"]["build"]("register")
        candidate = trial["build"]()
        fixture = json.loads((HERE / "register-dispersion.json").read_bytes())
        for key in ("dryMasterSha256", "previousSha256", "role"):
            self.assertEqual(data[key], fixture[key])
        self.assertTrue(data["complete"])
        self.assertEqual(data["accepted"], fixture["anchors"])
        for note in rd.EXTENDED:
            rows = [r for r in data["rows"] if r["note"] == note]
            self.assertEqual(rd.qualify(rows), data["accepted"][str(note)])
            for entry in rows:
                for reading in entry["readings"]:
                    self.assertLess(reading["maxOffset"], .39)
                    self.assertGreaterEqual(reading["fit"]["rSquared"], .95)
                    self.assertGreaterEqual(sum(i > 12 for i in reading["orders"]), 3)

        spacing = data["spacing"]
        self.assertEqual(spacing["packSha256"], {"control": sha256(control).hexdigest(),
                                                "trial": sha256(candidate).hexdigest()})
        observed = {(r["midiNote"], r["velocity"]): r["trial"]["floatWavSha256"]
                    for group in attacks["groups"].values() for r in group["rows"]}
        self.assertEqual(len(observed), 63)
        self.assertEqual(sorted(map(tuple, contour["used"])), sorted(observed))
        self.assertEqual(spacing["rendererSha256"], attacks["rendererSha256"])
        self.assertEqual(len(spacing["files"]), 6)
        for entry in spacing["files"]:
            self.assertEqual(entry["floatWavSha256"]["control"], observed[entry["note"], 80])
        priors = rd.paired_priors(control, candidate,
                                  {int(k): b for k, b in data["accepted"].items()})
        self.assertEqual([w["shiftSeconds"] for w in spacing["alignments"]], [-.005, 0., .005])
        for window in spacing["alignments"]:
            checks = window["sharedSearch"]
            self.assertEqual(set(checks), {"control", "midpoint", "trial"})
            for name, check in [("independent", window), *checks.items()]:
                self.assertEqual([r["note"] for r in check["rows"]], sorted(priors))
                for row in check["rows"]:
                    p = priors[row["note"]]
                    b = {"independent": p, "midpoint": (p["control"]+p["trial"])/2, **p}[name]
                    self.assertEqual(row["dispersion"], b)
                result = partial_spacing.summarize(check["rows"], ("control", "trial"), from_hz=True)
                frozen = check["summary"]
                for field in ("commonOrders", "countAtLeastTen", "missingReferencePeaks"):
                    self.assertEqual(result[field], frozen[field])
                np.testing.assert_allclose(result["meanAbsoluteCents"], frozen["meanAbsoluteCents"],
                                           rtol=0., atol=1e-9)
        primary = spacing["alignments"][1]["summary"]
        self.assertEqual(primary["commonOrders"], 73)
        self.assertEqual(primary["countAtLeastTen"], [18, 0])
        worse = [r["note"] for r in primary["notes"]
                 if r["meanAbsoluteCents"][1] > r["meanAbsoluteCents"][0]]
        self.assertEqual(worse, [44])
