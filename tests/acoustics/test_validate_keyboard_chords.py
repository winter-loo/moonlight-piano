from copy import deepcopy
from hashlib import sha256
import unittest

from tools.acoustics import validate_keyboard_chords as validation
from tools.acoustics.disklavier_chords import RATE, SHIFTS, WINDOWS, SOURCE, ROOT, score_rows
from tools.acoustics.keyboard_chords import START, STOP, DURATION, events


def arm(reference=False, extra_decay=0.):
    rows = []
    for row in score_rows():
        if not reference:
            row.update(keyOnFrame=START, keyOffFrame=STOP, scoreHash=sha256(events(row)).hexdigest(),
                       audioHash="0"*64, peak=.2)
        level = -30. + row["velocity"] / 10
        windows = {w: [dict(rmsDbfs=level - (1. + extra_decay) * i, centroidHz=440.) for _ in SHIFTS]
                   for i, w in enumerate(WINDOWS)}
        rows.append(dict(row, complete=True, detectorReadings=[
            dict(frame=row["keyOnFrame"], overBackgroundDb=b, belowPeakDb=p, windows=deepcopy(windows))
            for b, p in ((9, 46), (12, 40), (15, 34))]))
    scripts = {name: "a"*64 for name in ("disklavier_chords.py", "disklavier_dynamics.py", "disklavier_scale.py")}
    if reference:
        sources = validation.read(ROOT / "data/acoustic/registry.json")["sources"]
        entry = next(s for s in sources if s["id"] == SOURCE)
        return dict(rows=rows, frames=502*RATE, source=SOURCE, role="development-validation",
                    rate=RATE, shiftsSeconds=SHIFTS, windowsSeconds=WINDOWS, scripts=scripts,
                    inputSha256={a["id"]: a["integrity"]["sha256"] for a in entry["assets"]})
    return dict(rows=rows, identity=dict(rate=RATE, analysis=scripts, seed=0x4d4f4f4e, renderer="control",
                                        durationSeconds=DURATION, block=128, shiftsSeconds=SHIFTS, pack="base"))


class ChordComparison(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ref = arm(reference=True)
        cls.before = arm(extra_decay=1.)
        cls.after = arm()
        cls.after["identity"]["pack"] = "fitted"

    def test_exact_match_improves_both_groups_and_a_a_cannot_pass(self):
        better = validation.compare(self.ref, self.before, self.after, 0.)
        self.assertTrue(better["passed"])
        self.assertEqual([g["cases"] for g in better["groups"]], [63]*3 + [21]*3)
        self.assertEqual(better["groups"][0]["windows"]["tail"]["after"]["adjacentSteps"], 42)
        self.assertEqual(len(better["cases"]), 84)
        self.assertEqual(len(better["byRoot"]), 7)
        same = validation.compare(self.ref, self.before, self.before, 0.)
        self.assertFalse(same["passed"])
        self.assertEqual(len(same["failures"]), 12)
        self.assertIn("onGrid/wide/tail/decay", same["failures"])

    def test_missing_middle_velocity_does_not_create_a_step_across_the_gap(self):
        ref = deepcopy(self.ref)
        ref["rows"][28]["detectorReadings"][0]["windows"]["tail"][0] = None
        result = validation.compare(ref, self.before, self.after, 0.)
        self.assertEqual(result["failures"], ["chord/28/incomplete"])
        self.assertEqual(result["groups"][0]["cases"], 62)
        self.assertEqual(result["groups"][0]["windows"]["tail"]["before"]["adjacentSteps"], 40)
        self.assertEqual(result["groups"][3]["cases"], 21)
        result["attribution"] = "synthetic"
        self.assertIn("62/63", validation.markdown(result))
        self.assertIn("missing reading", validation.markdown(result))

    def test_reversal_centroid_and_level_regression_in_one_alignment(self):
        trial = deepcopy(self.after)
        value = trial["rows"][0]["detectorReadings"][0]["windows"]["earlyHold"][4]
        value.update(rmsDbfs=-50., centroidHz=220.)
        # Equal and opposite 0.5 dB early errors before introducing the one bad reading.
        results = validation.compare(self.ref, self.before, trial, .5)
        for reason in ("level", "centroid", "reversals"):
            self.assertIn("offGrid/wide/earlyHold/" + reason, results["failures"])
            self.assertNotIn("offGrid/narrow/earlyHold/" + reason, results["failures"])
        change = results["groups"][2]["windows"]["earlyHold"]["worstChanges"]["levelDb"]
        self.assertLess(change["after"], 0.)
        self.assertEqual(change["note"], (24, "major"))

    def test_reference_inputs_and_schedule_are_mandatory(self):
        validation.verify_reference(self.ref)
        for field, value in (("role", "calibration"), ("inputSha256", {}), ("rate", 48000)):
            with self.assertRaises(ValueError):
                validation.verify_reference(dict(self.ref, **{field: value}))
        ref = deepcopy(self.ref)
        ref["rows"][3]["velocity"] = 81
        with self.assertRaisesRegex(ValueError, "schedule"):
            validation.verify_reference(ref)

    def test_checkpoint_identities_scores_and_coverage(self):
        isolated = dict(self.before["identity"])
        validation.verify_replay(self.ref, self.before, self.after, isolated, "fitted")
        for field, value in (("pack", "base"), ("renderer", "unknown"), ("seed", 123)):
            trial = dict(self.after, identity=dict(self.after["identity"], **{field: value}))
            with self.assertRaisesRegex(ValueError, "settings"):
                validation.verify_replay(self.ref, self.before, trial, isolated, "fitted")
        with self.assertRaisesRegex(ValueError, "incomplete"):
            validation.verify_replay(self.ref, self.before, dict(self.after, rows=self.after["rows"][:-1]),
                                     isolated, "fitted")
        for field in ("scoreHash", "audioHash"):
            trial = deepcopy(self.after)
            trial["rows"][3][field] = "wrong"
            with self.assertRaises(ValueError):
                validation.verify_replay(self.ref, self.before, trial, isolated, "fitted")

    def test_out_of_range_measurement_fails_even_if_marked_complete(self):
        ref = dict(self.ref, frames=501*RATE)
        _, coverage = validation.observations(ref["rows"], ref["frames"])
        self.assertEqual([m["index"] for m in coverage["missing"]], [83])
        self.assertIn("out-of-range", coverage["missing"][0]["error"])
