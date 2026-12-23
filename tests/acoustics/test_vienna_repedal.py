import unittest
from math import log10

import numpy as np

from tools.acoustics import vienna_repedal as vr


class ViennaReturns(unittest.TestCase):
    def setUp(self):
        self.keys = {60: [(100, 300, 80, 64)]}
        self.controls = {64: [(0, 95), (500, 40), (510, 25), (700, 90)], 67: [(10, 0)]}
        self.audio = np.full((1200, 2), .5)
        self.audio[700:] *= .5
        self.audio[:, 1] *= -1

    def group(self, threshold=64):
        return vr.inspect(self.keys, self.controls, threshold, 100, .001, 0., .001, .02, self.audio, 1000)

    def test_empty_keyboard_and_unbroken_previous_sustain(self):
        group = self.group()
        self.assertEqual(group["crossings"], 2)
        row, = group["gestures"]
        self.assertTrue(row["strict"])
        self.assertEqual(row["minimum"], 25)
        release, = row["releases"]
        self.assertTrue(release["priorSustained"])
        self.assertFalse(release["restruckThroughReturn"])
        self.assertEqual([r["before"]["firstFrame"] for r in row["levels"]], [380, 400, 420])
        self.assertEqual([r["after"]["stopFrame"] for r in row["levels"]], [780, 800, 820])
        for value in group["summary"]["strict"]["medianChangesDb"]:
            self.assertAlmostEqual(value, 20*log10(.5))

    def test_same_tick_and_incomplete_lift_are_counted_in_preroll(self):
        self.controls[64] = [(0, 90), (30, 40), (30, 64), (900, 63)]
        first, last = self.group()["gestures"]
        self.assertTrue(first["preroll"])
        self.assertIn("zeroGap", first["exclusions"])
        self.assertEqual(first["levels"][0]["before"]["status"], "outside")
        self.assertIsNone(last["returnTick"])
        self.assertEqual(last["exclusions"], ["noReturn"])
        self.assertEqual(self.group(48)["summary"]["all"]["count"], 1)

    def test_new_strike_and_soft_change_at_guard_boundaries_exclude_pair(self):
        self.keys[60].append((560, 655, 81, 64))
        self.controls[67] += [(120, 0), (380, 35), (820, 48)]
        row, = self.group()["gestures"]
        self.assertEqual(row["softChangeTicks"], [380, 820])
        self.assertTrue(row["releases"][0]["restruckThroughReturn"])
        self.assertFalse(row["releases"][1]["priorSustained"])
        self.assertCountEqual(row["exclusions"], ["keyEdges", "softChanges"])

    def test_adjacent_crossings_and_stale_release_do_not_count_as_an_isolated_return(self):
        self.controls[64][1:1] = [(380, 40), (400, 100)]
        self.keys[64] = [(1, 1120, 49, 64)]
        row = self.group()["gestures"][1]
        self.assertEqual(row["otherCrossingTicks"], [380, 400])
        self.assertCountEqual(row["exclusions"], ["noPriorSustainedRelease", "keysHeld", "otherCrossings"])
        self.assertEqual(row["heldAtReturn"], [64])

    def test_expanded_interval_keeps_partial_levels_and_missing_silence(self):
        self.audio[800:] = 0
        self.audio = self.audio[:805]
        row, = self.group()["gestures"]
        self.assertEqual([r["after"]["status"] for r in row["levels"]], ["measured", "measured", "outside"])
        self.assertIn("missingLevel", row["exclusions"])
        self.audio[:] = 0
        group = self.group()
        self.assertEqual(group["gestures"][0]["levels"][0]["before"]["status"], "silent")
        self.assertIsNone(group["summary"]["all"]["medianChangesDb"])

    def test_short_limit_and_previous_key_release_boundaries(self):
        self.controls[64][-1] = (750, 90)
        self.assertTrue(self.group()["gestures"][0]["strict"])
        self.controls[64][-1] = (751, 90)
        self.assertIn("longGap", self.group()["gestures"][0]["exclusions"])
        self.keys = {60: [(100, 500, 80, 64)]}
        self.assertFalse(self.group()["gestures"][0]["releases"][0]["priorSustained"])

    def test_cross_piano_role_is_exclusive(self):
        assets = [f"{vr.vienna.SOURCE}:{name}" for name in ("events", "recording", "original-midi", "onset-anchors")]
        roles = dict(crossPianoValidation=assets, calibration=[], developmentValidation=[])
        vr.require_role(roles)
        for name in ["calibration", "developmentValidation"]:
            with self.assertRaises(ValueError):
                vr.require_role(dict(roles, **{name: [assets[0]]}))
        with self.assertRaises(ValueError):
            vr.require_role(dict(roles, crossPianoValidation=assets[1:]))
