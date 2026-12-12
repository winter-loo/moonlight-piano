"""Optional paired-participant-median-sign-v1 procedure for preregistered comparisons."""

import math
from fractions import Fraction


def _number(value, field):
    if type(value) not in (int, float):
        raise ValueError(f"{field} must be a finite number")
    try:
        number = float(value)
    except OverflowError as exc:
        raise ValueError(f"{field} is outside the finite float range") from exc
    if not math.isfinite(number):
        raise ValueError(f"{field} must be a finite number")
    return number


def _middle(ordered):
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    lo, hi = ordered[mid - 1], ordered[mid]
    return (lo + hi) / 2


def _difference(x):
    if isinstance(x, Fraction):
        return x
    return Fraction(str(_number(x, "difference")))


def paired_interval(differences: list[list[float]], margin: float, confidence: float) -> dict:
    """Estimate the population median of independent participant medians.

    Each inner list contains one person's repeated Moonlight minus Pianoteq
    scores. The interval uses the innermost symmetric order statistics attaining
    the requested two-sided sign coverage. Equal values keep their ranks.
    Coverage is exact for continuous sampling and conservative with median ties.
    """
    margin = _number(margin, "margin")
    confidence = _number(confidence, "confidence")
    if margin <= 0:
        raise ValueError("margin must be positive")
    if not 0 < confidence < 1:
        raise ValueError("confidence must be strictly between zero and one")
    if not isinstance(differences, list) or not differences:
        raise ValueError("expected a nonempty list of participants")

    margin = Fraction(str(margin))
    scores = []
    for i, repeats in enumerate(differences):
        if not isinstance(repeats, list) or not repeats:
            raise ValueError(f"participant {i} needs a nonempty score list")
        scores.append(_middle(sorted(_difference(x) for x in repeats)))
    scores.sort()
    n = len(scores)
    result = dict(participants=n, estimate=float(_middle(scores)))

    # Each excluded tail contains sum(C(n, j), j=0..rank) of 2**n sign patterns.
    # Integer counts keep the decision exact even at a coverage boundary.
    total = 1 << n
    numerator, denominator = confidence.as_integer_ratio()
    budget = total * (denominator - numerator) // (2 * denominator)
    if budget == 0:
        return dict(**result, status="inconclusive", interval=None, achievedCoverage=None,
                    reason="insufficient-coverage", maxCoverage=(total - 2) / total)

    rank = 0
    tail = term = 1
    while rank < (n - 1) // 2:
        term = term * (n - rank) // (rank + 1)
        if tail + term > budget:
            break
        tail += term
        rank += 1

    low, high = scores[rank], scores[-rank - 1]
    if -margin <= low and high <= margin:
        status = "within"
    elif high < -margin or low > margin:
        status = "outside"
    else:
        status = "inconclusive"
    return dict(**result, status=status, interval=[float(low), float(high)],
                achievedCoverage=(total - 2 * tail) / total)
