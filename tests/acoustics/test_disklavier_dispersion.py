"""Synthetic dispersion checks with known stiffness and missing orders."""
from copy import deepcopy
import math
import unittest
from unittest.mock import patch

from tools.acoustics import disklavier_dispersion as dispersion
from tools.acoustics import disklavier_keys as keys


def series(B=.00035, count=8):
    return [dict(index=n, status="measured", hz=n*110*math.sqrt(1+B*n*n))
            for n in range(1, count+1)]


def recording():
    windows = {label: dict(partials=series(B, 4))
               for label, B in zip(keys.WINDOWS, [.0002, .0003, .0004], strict=True)}
    return dict(note=60, velocity=None, railSamples=0, memberSha256="0"*64, windows=windows)


class DispersionTests(unittest.TestCase):
    def test_measured_orders_survive_gaps_and_do_not_use_ambiguous_peaks(self):
        partials = series()
        partials[1] = dict(index=2, status="weak-or-missing")
        partials[5].update(status="ambiguous", hz=999.)
        result = dispersion.window(partials, 0)
        self.assertTrue(result["qualified"])
        self.assertEqual(result["orders"], [1, 3, 4, 5, 7, 8])
        self.assertEqual([r["index"] for r in result["excluded"]], [2, 6])
        self.assertEqual([r["omitted"] for r in result["omissions"]], [3, 4, 5, 7, 8])
        self.assertEqual(result["failedOmissions"], 0)
        for fit in [result["fit"], *result["omissions"]]:
            self.assertAlmostEqual(fit["B"], .00035, places=14)
            self.assertAlmostEqual(fit["rSquared"], 1.)
            self.assertLess(fit["maxAbsCents"], 1e-9)

    def test_missing_fundamental_too_few_orders_and_rails_remain_unavailable(self):
        for status in ["weak-or-missing", "ambiguous", "outside-key"]:
            partials = series()
            partials[0]["status"] = status
            row = dispersion.window(partials, 0)
            self.assertEqual(row["reasons"], ["unresolved-fundamental"])
            self.assertIsNone(row["fit"])
            self.assertEqual(row["omissions"], [])
        self.assertEqual(dispersion.window(series(count=3), 0)["reasons"], ["insufficient-orders"])
        self.assertEqual(dispersion.window(series(), 1)["reasons"], ["pcm-rail"])
        self.assertEqual(dispersion.window(series(count=4), 0)["omissions"], [])

    def test_nonpositive_and_excessive_dispersion_remain_visible(self):
        for B in [-.0001, 0., .021]:
            row = dispersion.window(series(B), 0)
            self.assertFalse(row["qualified"])
            self.assertIn("dispersion-outside-range", row["reasons"])
            self.assertAlmostEqual(row["fit"]["B"], B)
            self.assertEqual(row["failedOmissions"], 7)
        with self.assertRaises(ValueError):
            dispersion.fit([(1, 100.), (2, 200.), (2, 200.), (4, 400.)])
        with self.assertRaises(ValueError):
            dispersion.fit([(1, 100.), (2, 200.), (3, float("nan")), (4, 400.)])

    def test_deleting_an_outlier_cannot_promote_the_original(self):
        partials = series()
        partials[-1]["hz"] *= 1.04
        result = dispersion.window(partials, 0)
        self.assertEqual(result["reasons"], ["weak-linear-fit"])
        self.assertLess(result["fit"]["residuals"][-1]["predictedMinusMeasuredCents"], 0)
        self.assertFalse(result["qualified"])
        self.assertTrue(result["omissions"][-1]["qualified"])
        self.assertEqual(result["failedOmissions"], 6)

    def test_all_three_required_for_a_span_and_distinct_groups_do_not_add_observations(self):
        row = recording()
        self.assertAlmostEqual(dispersion.analyze(row)["spanB"], .0002)
        row["windows"]["body"]["partials"][0]["status"] = "ambiguous"
        self.assertIsNone(dispersion.analyze(row)["spanB"])
        source = dict(source=keys.SOURCE, role="calibration", attribution="fixture", url="", inputSha256={},
                      rateHz=keys.RATE, tools={}, scripts={}, method={}, command=[], uncertainty="", rows=[])
        for n in keys.KEYS:
            current = deepcopy(row)
            current["note"] = n
            if n in keys.NOTES:
                current["exactScaleMatches"] = [dict(velocity=96, channel="mean", offsetFrames=0)]
            source["rows"].append(current)
        report = dispersion.report(source, "0"*64)
        self.assertEqual([report["groups"][g]["keys"] for g in ("all", "repeated", "other")], [88, 21, 67])
        self.assertEqual(report["groups"]["all"]["allWindows"], 0)
        self.assertIn("unresolved-fundamental", dispersion.markdown(report))
        source["role"] = "development-validation"
        with self.assertRaises(ValueError):
            dispersion.report(source, "")
        source["role"] = "calibration"
        source["rows"][0]["windows"].pop("short")
        with self.assertRaises(ValueError):
            dispersion.report(source, "")

    def test_cli_rejects_overwriting_the_peak_report_before_reading_audio(self):
        with patch("sys.argv", ["keys", "--output", "same.json", "--dispersion-output", "same.json"]), \
                patch.object(keys, "measure") as measure, patch("sys.stderr"):
            with self.assertRaises(SystemExit):
                keys.main()
            measure.assert_not_called()


if __name__ == "__main__":
    unittest.main()
