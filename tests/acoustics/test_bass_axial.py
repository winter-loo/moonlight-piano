import json
import math
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from tools.acoustics import bass_axial as axial


RATE = 4096
PARAMS = dict(note=21, lengthM=1.5, linearMassKgPerM=.035, axialRigidityN=200000,
              lowerOrder=3, lowHz=300., highHz=400., targetsHz=dict(sum=700., difference=100., axial=900.))


def analytic(_exe, p, rate, speed, route):
    t = np.arange(1, rate+1) / rate
    v = np.zeros(rate)
    if route == "aligned":
        v = speed**2 * (2*np.cos(2*np.pi*700*t) + np.sin(2*np.pi*100*t) - .25*np.cos(2*np.pi*900*t))
    return v, dict(initialJ=1., finalJ=.125, dissipatedJ=.875, maxRelativeBalanceError=1e-12,
                   axialLossJ=.125, transverseLossJ=.75, transferJ=.2, maxAxialError=1e-14, maxTransverseError=1e-12,
                   peakAxialMps=float(np.max(abs(v))), axialHz=900.)


class BassAxialTest(unittest.TestCase):
    def test_generated_targets_cover_the_registered_range(self):
        scale = runpy.run_path(str(axial.GENERATOR))
        for note in range(21, 52):
            params = axial.parameters(scale, note)
            geometry = scale["string_geometry"](note)
            self.assertEqual(params["pitchHz"], scale["stretch_and_pitch"](note)[1])
            targets = params["targetsHz"]
            self.assertAlmostEqual(targets["axial"], math.sqrt(params["axialRigidityN"] /
                                   params["linearMassKgPerM"])/(2*geometry.length_m))
            self.assertAlmostEqual(targets["difference"], params["highHz"] - params["lowHz"])
            self.assertAlmostEqual(targets["sum"], params["highHz"] + params["lowHz"])
            self.assertGreater(targets["sum"], 7*params["pitchHz"])
            first = axial.parameters(scale, note, 1)
            self.assertEqual(first["lowHz"], params["pitchHz"])
            for order in range(3, 12):
                pair = axial.parameters(scale, note, order)
                for n, field in ((order, "lowHz"), (order + 1, "highHz")):
                    wave = n * math.pi / geometry.length_m
                    expected = math.sqrt((geometry.tension_n * wave**2
                                          + geometry.bending_rigidity_nm2 * wave**4)
                                         / geometry.linear_mass_kg_per_m) / (2*math.pi)
                    self.assertAlmostEqual(pair[field], expected, places=9)

    def test_exact_frequency_projection_and_frame_end_alignment(self):
        with patch.object(axial, "probe", side_effect=analytic) as fake:
            case = axial.measure_note(None, PARAMS, RATE)
        self.assertEqual(fake.call_count, 8)
        self.assertEqual(case["failures"], [])
        for comparison in case["comparisons"]:
            self.assertEqual(comparison["relativeRms"], 0.)
        for row in case["runs"]:
            scale = row["speedMps"]**2 if row["route"] == "aligned" else 0.
            for key, weight in (("sum", 2.), ("difference", 1.), ("axial", .25)):
                self.assertAlmostEqual(row["projectionsMps"][key], weight*scale, delta=1e-14)
        for ratio in case["doublingRatios"].values():
            self.assertAlmostEqual(ratio, 4.)
        coarse = np.arange(1., 101.)
        fine = np.arange(.25, 100.25, .25)
        self.assertAlmostEqual(axial.relative_rms(coarse*1.1, fine), .1)
        self.assertIsNone(axial.relative_rms(coarse, np.zeros(400)))
        with self.assertRaises(ValueError):
            axial.relative_rms(coarse, fine[:-1])

    def test_retain_energy_control_doubling_and_convergence_failures(self):
        def faulty(exe, p, rate, speed, route):
            v, summary = analytic(exe, p, rate, speed, route)
            if rate == 4*RATE:
                v *= .9
            if route == "disabled":
                v[-1] = 1e-20
            if route == "orthogonal":
                summary["peakAxialMps"] = .01
            if speed == .0002:
                v *= 1.02
            if speed == .1:
                summary["finalJ"] = .5
            return v, summary

        with patch.object(axial, "probe", side_effect=faulty):
            case = axial.measure_note(None, PARAMS, RATE)
        self.assertEqual(len(case["runs"]), 8)
        self.assertEqual(axial.summarize([case], RATE)["overLimit"], 2)
        for kind in ("energy", "control-motion", "relative-rms"):
            self.assertEqual(sum(f.endswith("/" + kind) for f in case["failures"]), 2)
        self.assertIn("small-velocity-doubling/sum", case["failures"])
        self.assertIn("small-velocity-doubling/difference", case["failures"])

    def test_invalid_output_never_becomes_a_numeric_comparison(self):
        bad = SimpleNamespace(returncode=0, stdout=b"short", stderr=b"{}")
        with patch.object(axial.subprocess, "run", return_value=bad):
            case = axial.measure_note(None, PARAMS, RATE)
        self.assertEqual(len([r for r in case["runs"] if "error" in r]), 8)
        summary = axial.summarize([case], RATE)
        self.assertEqual(summary["unavailable"], 2)
        report = dict(summary=[summary], passed=False, failures=case["failures"], cases=[case])
        self.assertIn("failed", axial.markdown(report))
        json.dumps(report, allow_nan=False)
        samples, info = analytic(None, PARAMS, RATE, .2, "aligned")
        samples[5] = np.nan
        bad.stdout, bad.stderr = samples.astype("<f8").tobytes(), json.dumps(info).encode()
        with patch.object(axial.subprocess, "run", return_value=bad):
            with self.assertRaisesRegex(ValueError, "nonfinite axial"):
                axial.probe(Path("probe"), PARAMS, RATE, .2, "aligned")
