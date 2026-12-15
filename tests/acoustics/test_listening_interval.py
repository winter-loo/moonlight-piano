"""Synthetic values exercise the registered statistic, without assigning listening tolerances."""

import itertools
import json
import math
import sys
import unittest
from copy import deepcopy

from tools.acoustics.listening_interval import paired_interval


class PairedIntervalTests(unittest.TestCase):
    def test_one_vote_per_participant_even_with_unequal_repetitions(self):
        data = [[9] * 101] + [[0]] * 8
        saved = deepcopy(data)
        result = paired_interval(data, 1, .95)
        self.assertEqual(result, paired_interval([[9]] + [[0]] * 8, 1, .95))
        self.assertEqual(result["participants"], 9)
        self.assertEqual(result["estimate"], 0)
        self.assertEqual(result["interval"], [0, 0])
        self.assertEqual(result["achievedCoverage"], 492 / 512)
        self.assertEqual(result["status"], "within")
        self.assertEqual(saved, data)

    def test_even_and_odd_medians_and_unsorted_inputs(self):
        data = [[6, -2], [50, 0, -1], [4, 8, 2], [3, -1], [5], [3]]
        saved = deepcopy(data)
        result = paired_interval(data, 5, .95)
        self.assertEqual(result["estimate"], 2.5)
        self.assertEqual(result["interval"], [0, 5])
        self.assertEqual(result["achievedCoverage"], 62 / 64)
        self.assertEqual(result, paired_interval([r[::-1] for r in data[::-1]], 5, .95))
        self.assertEqual(data, saved)

    def test_endpoints_and_overlap_in_both_directions(self):
        cases = [
            (-1, 1, "within"), (-1, -1, "within"), (1, 1, "within"),
            (1, 2, "inconclusive"), (-2, -1, "inconclusive"),
            (0, 4, "inconclusive"), (-4, 0, "inconclusive"),
            (-2, 2, "inconclusive"), (2, 3, "outside"), (-3, -2, "outside"),
            (math.nextafter(1., math.inf), 2, "outside"),
            (-2, math.nextafter(-1., -math.inf), "outside"),
        ]
        for lo, hi, status in cases:
            with self.subTest(lo=lo, hi=hi):
                result = paired_interval([[hi], [lo]], 1, .5)
                self.assertEqual(result["status"], status)
                self.assertEqual(result["interval"], [lo, hi])
                self.assertEqual(result["achievedCoverage"], .5)

    def test_interval_decides_even_when_point_estimate_favors_one_side(self):
        for values in ((0, 0, 0, 0, 0, 2), (0, 3, 3, 3, 3, 3)):
            with self.subTest(values=values):
                result = paired_interval([[x] for x in values], 1, .95)
                self.assertEqual(result["status"], "inconclusive")
                self.assertIsNotNone(result["interval"])

    def test_ties_do_not_reduce_participant_count_or_create_confidence(self):
        for value in (0., -1., 2.):
            for n in (1, 2, 5):
                with self.subTest(value=value, n=n):
                    result = paired_interval([[value] * 100 for _ in range(n)], 1, .95)
                    self.assertEqual(result["participants"], n)
                    self.assertEqual(result["estimate"], value)
                    self.assertEqual(result["status"], "inconclusive")
                    self.assertIsNone(result["interval"])
                    self.assertIsNone(result["achievedCoverage"])
                    self.assertEqual(result["maxCoverage"], 1 - 2 / 2**n)
                    self.assertEqual(result["reason"], "insufficient-coverage")

    def test_exact_confidence_transition_to_unattainable(self):
        data = [[i] for i in range(5)]
        self.assertEqual(paired_interval(data, 5, .9375)["interval"], [0, 4])
        above = math.nextafter(.9375, 1.)
        self.assertIsNone(paired_interval(data, 5, above)["interval"])
        self.assertIsNone(paired_interval([[0]], 1, math.nextafter(0., 1.))["interval"])

    def test_exact_confidence_transition_between_ranks(self):
        data = [[3], [2], [1], [0]]
        for confidence, bounds, coverage in [
            (.01, [1, 2], .375),
            (.375, [1, 2], .375),
            (math.nextafter(.375, 1.), [0, 3], .875),
        ]:
            with self.subTest(confidence=confidence):
                result = paired_interval(data, 1, confidence)
                self.assertEqual(result["interval"], bounds)
                self.assertEqual(result["achievedCoverage"], coverage)

    def test_exact_coverage_against_enumerated_independent_signs(self):
        for n in range(2, 11):
            signs = [sorted(pattern) for pattern in itertools.product((-1, 1), repeat=n)]
            data = [[i] for i in range(n)]
            for target in (.1, .5, .8, .95, .99):
                with self.subTest(n=n, target=target):
                    valid = []
                    for rank in range(n // 2):
                        hits = sum(row[rank] < 0 < row[-rank-1] for row in signs)
                        if hits / len(signs) >= target:
                            valid.append(([rank, n - rank - 1], hits / len(signs)))
                    expected = valid[-1] if valid else (None, None)
                    result = paired_interval(data, 1, target)
                    self.assertEqual((result["interval"], result["achievedCoverage"]), expected)

    def test_extreme_confidences_and_large_binomial_counts(self):
        almost_one = math.nextafter(1., 0.)
        self.assertIsNone(paired_interval([[1]] * 53, 1, almost_one)["interval"])
        result = paired_interval([[1]] * 54, 1, almost_one)
        self.assertEqual(result["achievedCoverage"], almost_one)
        self.assertEqual(result["status"], "within")
        many = paired_interval([[0]] * 1200, 1, .95)
        self.assertGreaterEqual(many["achievedCoverage"], .95)
        self.assertEqual(many["estimate"], 0)
        self.assertEqual(many["interval"], [0, 0])

    def test_finite_scores_at_float_limits_have_json_results(self):
        for x in (sys.float_info.max, -sys.float_info.max, math.nextafter(0., 1.)):
            with self.subTest(x=x):
                result = paired_interval([[x, x], [x, x]], abs(x), .5)
                self.assertEqual(result["estimate"], x)
                self.assertEqual(result["interval"], [x, x])
                self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)
        x = sys.float_info.max
        self.assertEqual(paired_interval([[-x, x]], 1, .95)["estimate"], 0.)

    def test_empty_and_malformed_nesting(self):
        for data in (None, 0, True, "1", {}, [], (), ([1],), [1, 2], [[0], []],
                     [[0], None], [[0], (1,)], [[[]]], [False], [["0"]], [{}]):
            with self.subTest(data=data):
                with self.assertRaises(ValueError):
                    paired_interval(data, 1, .95)

    def test_refuses_bool_nonfinite_and_non_json_numbers_in_all_positions(self):
        for x in (None, True, False, "1", [1], {}, math.nan, math.inf, -math.inf, 10**400):
            for args in (([[0, x]], 1, .95), ([[0]], x, .95), ([[0]], 1, x)):
                with self.subTest(args=args):
                    with self.assertRaises(ValueError):
                        paired_interval(*args)

    def test_margin_and_confidence_domains(self):
        for margin, confidence in ((0, .5), (-1, .5), (-0., .5), (1, -.01),
                                   (1, 0), (1, 1), (1, 1.01)):
            with self.subTest(margin=margin, confidence=confidence):
                with self.assertRaises(ValueError):
                    paired_interval([[0]], margin, confidence)


if __name__ == "__main__":
    unittest.main()
