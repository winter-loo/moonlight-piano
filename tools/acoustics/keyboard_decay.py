"""Estimate a smooth, passive string-loss correction from dry calibration strikes."""
from dataclasses import dataclass
from hashlib import sha256
from itertools import product
from math import isfinite, log
from statistics import mean, median

from .disklavier import RATE, SOURCE
from .disklavier_scale import NOTES, VELOCITIES, WINDOWS
from .keyboard_replay import SHIFTS, START, STOP, score

ANCHORS = tuple(range(24, 81, 8))
FIT = tuple(product(ANCHORS, (49, 96)))
GRID = tuple(product(NOTES, VELOCITIES))
TUNING_CHECKS = tuple(k for k in GRID if k[0] <= 84 and k not in FIT)
GROUPS = {"fit": FIT, "check": TUNING_CHECKS, "upper": tuple(k for k in GRID if k[0] > 84), "all": GRID}
CENTER = (1, SHIFTS.index(0.))
ALIGNMENTS = {"central": (CENTER,), "narrow": tuple(product(range(3), (1, 2, 3))),
              "wide": tuple(product(range(3), (0, 2, 4)))}
SELECTION = tuple(product(range(3), range(len(SHIFTS))))
LATE = ("lateHold", "tail")
PACK_ID = "development-88-decay-v1"


@dataclass(frozen=True)
class Reading:
    recorded: float
    model: float
    centroid_ratio: float

    @property
    def error(self):
        return self.model - self.recorded


def _index(rows, field):
    bank = {(row[field], row["velocity"]): row for row in rows}
    if len(rows) != len(GRID) or set(bank) != set(GRID):
        raise ValueError("expected a complete grid of 63 unique strikes")
    return bank


def _reading(row, detector, slot, window):
    landmarks = row["detectorReadings"]
    expected = ((9, 46), (12, 40), (15, 34))
    if len(landmarks) != len(expected):
        raise ValueError("expected three sustained attack landmarks")
    item = landmarks[detector]
    if item["frame"] is None or (item["overBackgroundDb"], item["belowPeakDb"]) != expected[detector]:
        raise ValueError("missing or unexpected attack landmark")
    slots = item["windows"].get(window, ())
    if len(slots) != len(SHIFTS) or slots[slot] is None:
        raise ValueError(f"missing reading in {window}")
    rms, centroid = slots[slot]["rmsDbfs"], slots[slot]["centroidHz"]
    if not isfinite(rms) or not 20 <= centroid <= 10000:
        raise ValueError(f"invalid measurement in {window}")
    return rms, centroid


def measurements(reference, render):
    identity = render["identity"]
    if (reference["source"] != SOURCE or reference["role"] != "calibration"
            or reference["nativeRateHz"] != RATE or identity["rate"] != RATE
            or tuple(reference["shiftsSeconds"]) != SHIFTS or tuple(identity["shiftsSeconds"]) != SHIFTS
            or {k: tuple(v) for k, v in reference["windowsSecondsAfterAcousticAttack"].items()} != WINDOWS):
        raise ValueError("expected the registered dry scale, clocks and calibration role")
    recorded = _index(reference["strikes"], "midiNote")
    simulated = _index(render["strikes"], "note")
    result = {}
    for key in GRID:
        take, trial = recorded[key], simulated[key]
        if (take["cc64"] != 0 or take["releaseVelocity"] != 85
                or take["keyOffSeconds"] - take["keyOnSeconds"] != 2
                or (trial["keyOnFrame"], trial["keyOffFrame"]) != (START, STOP)
                or trial["scoreHash"] != sha256(score(*key)).hexdigest()):
            raise ValueError(f"mismatched score at {key}")
        for point, window in product(SELECTION, WINDOWS):
            level, centroid = _reading(take, *point, window)
            model, estimate = _reading(trial, *point, window)
            result[key, point, window] = Reading(level, model, estimate / centroid)
    return result


def _change(bank, key, point, window):
    return bank[key, point, window].error - bank[key, point, "earlyHold"].error


def _estimate(bank, point):
    early = mean(WINDOWS["earlyHold"])
    return {n: median(_change(bank, (n, v), point, window) / (mean(WINDOWS[window]) - early)
                      for v, window in product((49, 96), LATE))
            for n in ANCHORS}


def loss_profile(estimates, scales, t60):
    """Smooth and interpolate in dB/s. Never more than double fundamental loss."""
    nominal_loss = 60 / t60
    knots = {}
    for index, note in enumerate(ANCHORS):
        previous = ANCHORS[max(0, index-1)]
        next_note = ANCHORS[min(index+1, len(ANCHORS)-1)]
        value = (estimates[previous] + 2 * estimates[note] + estimates[next_note]) / 4
        knots[note] = min(nominal_loss / scales[note], max(0., value))
    knots[88] = 0.
    profile = {}
    for note, scale in scales.items():
        if note <= ANCHORS[0]:
            delta = knots[ANCHORS[0]]
        elif note >= 88:
            delta = 0.
        else:
            left = max(n for n in ANCHORS if n <= note)
            delta = knots[left] + (knots[left+8] - knots[left]) * ((note-left) / 8)
        profile[note] = min(delta, nominal_loss / scale)
    return profile


def compile_pack(base, bank):
    lines = base.splitlines()
    if lines[:2] != ["MOONLIGHT_PHYSICAL_KEYBOARD_V1", "instrument_id=development-88-v2"]:
        raise ValueError("expected the unmodified development-88-v2 keyboard")
    t60 = float(next(line for line in lines if line.startswith("partial="))[8:].split(",")[0])
    if not .001 <= t60 <= 120:
        raise ValueError("invalid fundamental decay")
    strings = [(i, line[7:].split(",")) for i, line in enumerate(lines) if line.startswith("string=")]
    if [int(fields[0]) for _, fields in strings] != list(range(21, 109)):
        raise ValueError("expected the 88 string scales in order")
    scales = {int(f[0]): float(f[3]) for _, f in strings}
    if any(not .01 <= scale <= 10. for scale in scales.values()):
        raise ValueError("invalid input decay multiplier")
    estimates = {p: _estimate(bank, p) for p in SELECTION}
    profiles = {p: loss_profile(raw, scales, t60) for p, raw in estimates.items()}
    lines[1] = f"instrument_id={PACK_ID}"
    keys = []
    for i, fields in strings:
        note = int(fields[0])
        scale = scales[note]
        loss = profiles[CENTER][note]
        # T60 has reciprocal units to the exponential loss rate.
        if loss:
            fields[3] = format(scale / (1. + loss * scale / (60 / t60)), ".15g")
            lines[i] = "string=" + ",".join(fields)
        trial = float(fields[3])
        if not max(.01, .5*scale - 1.e-12) <= trial <= scale + 1.e-12:
            raise ValueError(f"invalid fitted decay at note {note}")
        ranges = {}
        for group in ("narrow", "wide"):
            values = [profiles[p][note] for p in ALIGNMENTS[group]]
            ranges[group + "Range"] = [min(values), max(values)]
        keys.append(dict(note=note, originalScale=scale, fittedScale=trial, addedDbPerSecond=loss, **ranges))
    anchors = [dict(note=n, estimatedDbPerSecond=estimates[CENTER][n],
                    byAlignment=[dict(detector=d, shiftSeconds=SHIFTS[j], value=estimates[d, j][n])
                                 for d, j in SELECTION]) for n in ANCHORS]
    return "\n".join(lines)+"\n", dict(instrumentId=PACK_ID, firstPartialT60=t60,
                                       anchors=anchors, keys=keys)


def _summary(bank, keys, points, window, gain, group):
    samples = list(product(keys, points))
    levels = [bank[key, p, window].error + gain for key, p in samples]
    decay = [_change(bank, key, p, window) for key, p in samples]
    ratios = [bank[key, p, window].centroid_ratio for key, p in samples]
    steps = []
    # Both adjacent steps at an anchor include its excluded velocity 80.
    intervals = ((49, 96),) if group == "fit" else ((49, 80), (80, 96))
    for n, (v1, v2), p in product(sorted({n for n, _ in keys}), intervals, points):
        lo, hi = (bank[(n, v), p, window] for v in (v1, v2))
        if hi.model <= lo.model:
            steps.append(dict(note=n, velocities=[v1, v2], detector=p[0], offset=SHIFTS[p[1]],
                              measuredDb=hi.recorded-lo.recorded, renderedDb=hi.model-lo.model))
    return dict(count=len(samples), levelMaeDb=mean(map(abs, levels)), decayMaeDb=mean(map(abs, decay)),
                centroidLogMae=mean(abs(log(r)) for r in ratios), medianCentroidRatio=median(ratios),
                reversals=len(steps), reversedSteps=steps)


def _largest_regression(before, after, keys, points, window, gain):
    worst = {}
    for key, p in product(keys, points):
        for metric, values in (
            ("levelDb", [b[key, p, window].error + gain for b in (before, after)]),
            ("decayDb", [_change(b, key, p, window) for b in (before, after)]),
            ("logCentroid", [log(b[key, p, window].centroid_ratio) for b in (before, after)]),
        ):
            increase = abs(values[1]) - abs(values[0])
            if metric not in worst or increase > worst[metric]["increase"]:
                worst[metric] = dict(note=key[0], velocity=key[1], detector=p[0],
                                     offset=SHIFTS[p[1]], before=values[0], after=values[1],
                                     increase=increase)
    return worst


def compare(before, after):
    gain = -before[(60, 80), CENTER, "earlyHold"].error
    groups, failures = [], []
    for (group, keys), (sensitivity, points) in product(GROUPS.items(), ALIGNMENTS.items()):
        results = {}
        for window in WINDOWS:
            a, b = (_summary(arm, keys, points, window, gain, group) for arm in (before, after))
            results[window] = dict(before=a, after=b, worstChanges=_largest_regression(
                before, after, keys, points, window, gain))
            if group == "check":
                prefix = f"{sensitivity}/{window}"
                if window in LATE and b["decayMaeDb"] >= a["decayMaeDb"]:
                    failures.append(f"{prefix}/decay")
                if window == "earlyHold" and b["levelMaeDb"] > a["levelMaeDb"]:
                    failures.append(f"{prefix}/level")
                if b["centroidLogMae"] > a["centroidLogMae"]:
                    failures.append(f"{prefix}/centroid")
                if b["reversals"] > a["reversals"]:
                    failures.append(f"{prefix}/reversals")
        groups.append(dict(group=group, sensitivity=sensitivity, strikes=len(keys), windows=results))
    return dict(fixedGainDb=gain, groups=groups, passed=not failures, failures=failures)
