"""Compare held notes with three ordinal library layers at each recorded pitch."""

import argparse
from collections import Counter
from hashlib import sha256
from itertools import product
import json
import math
from pathlib import Path

import numpy as np
import soundfile as sf

from .attack_trial import spectrum
from .disklavier import ROOT, verified_source
from .radiation_trial import check_use, render
from .resonance_decay import HOLD, RATE, SHIFTS


SOURCE = "salamander-v3-flac"
NOTES = tuple(range(21, 109, 3))
LAYERS = (3, 8, 13)
THRESHOLDS = (-50, -40, -30)
CENTERS = (.2, .5, 1., 1.5, 2., 3., 4., 5., 6., 7.5)
BANDS = ((21, 47), (48, 71), (72, 89), (90, 108))
RELATIVE_FLOOR_DB = -50.
RECORDING_FLOOR_DBFS = -90.
TAIL_GUARD = RATE // 5


def score(note):
    return HOLD.replace(",60,", f",{note},")


def detect(samples):
    block = RATE // 200
    x = samples[:len(samples)//block*block].reshape(-1, block, 2)
    power = np.mean(x*x, axis=(1, 2))
    if not len(power) or power.max() <= 0:
        raise ValueError("no strike in recording")
    return [int(np.argmax(power >= power.max()*10**(db/10)))*block for db in THRESHOLDS]


def slice_at(x, start, a, b):
    i, j = start + round(a*RATE), start + round(b*RATE)
    if i < 0 or j > len(x):
        return None
    return x[i:j]


def colour(x, start, note, a, b):
    y = slice_at(x, start, a, b)
    if y is None or not np.any(y):
        return None
    metrics = spectrum(y, RATE, note)
    return {key: round(metrics[key], 4) for key in ("centroidHz", "fundamentalDb")}


def envelope(x, start, recorded):
    levels = []
    flags = []
    for t in CENTERS:
        y = slice_at(x, start, t-.1, t+.1)
        power = 0. if y is None else float(np.mean(y*y))
        db = 10*math.log10(power) if power else None
        levels.append(db)
        if db is None:
            state = "truncated" if y is None else "silent"
        elif recorded and start + round((t+.1)*RATE) + TAIL_GUARD > len(x):
            state = "near-end"
        elif recorded and db <= RECORDING_FLOOR_DBFS:
            state = "low-absolute"
        elif levels[0] is None or db - levels[0] <= RELATIVE_FLOOR_DB:
            state = "low-relative"
        else:
            state = "ok"
        flags.append(state)
    base = levels[0]
    return dict(anchorDbfs=base, flags=flags,
                relativeDb=[None if value is None or base is None else round(value-base, 4)
                            for value in levels])


def observe(x, note, digest, layer=None):
    if x.ndim != 2 or x.shape[1] != 2 or not len(x) or not np.isfinite(x).all():
        raise ValueError("expected finite stereo audio")
    recorded = layer is not None
    if not recorded and (len(x) != round(9.5*RATE) or np.any(x[:RATE//2])):
        raise ValueError("invalid render duration or pre-strike activity")
    peak = float(np.max(abs(x)))
    if not 0 < peak or (not recorded and peak >= .98):
        raise ValueError("invalid render peak")
    onsets = detect(x) if recorded else [RATE//2]
    windows = {}
    alignments = []
    for frame, shift in product(onsets, SHIFTS):
        start = frame + round(shift*RATE)
        if start not in windows:
            windows[start] = dict(start=start, attack=colour(x, start, note, 0., .05),
                                  body=colour(x, start, note, .1, .25),
                                  **envelope(x, start, recorded))
        alignments.append(windows[start])
    return dict(note=note, layer=layer, frames=len(x), sha256=digest, peak=peak,
                clipped=peak >= 1.-2.**-23, onsetFrames=onsets, alignments=alignments)


def library(raw):
    keys = {f"n{n}-v{v}" for n, v in product(NOTES, LAYERS)}
    source, assets, paths = verified_source(raw, SOURCE, keys | {"license-readme"})
    check_use(source)
    rows = []
    for n, v in product(NOTES, LAYERS):
        name = f"n{n}-v{v}"
        entry = assets[name]
        if entry["role"] != "development-validation" or sf.info(paths[name]).subtype != "PCM_24":
            raise ValueError("expected a development-validation 24-bit layer")
        x, rate = sf.read(paths[name], always_2d=True)
        if rate != RATE:
            raise ValueError("mismatched library rate")
        rows.append(dict(asset=name, **observe(x, n, entry["integrity"]["sha256"], v)))
    return dict(source=SOURCE, attribution=source["license"]["attribution"],
                distributionCommit=source["origin"]["distributionCommit"], rows=rows)


def value(row, alignment, column):
    window = row["alignments"][alignment]
    if row["clipped"] or window["flags"][0] != "ok" or window["flags"][column] != "ok":
        return None
    return window["relativeDb"][column]


def contrast(layers, model, column):
    """Separate the middle placement from decisions robust to all tested alignments."""
    spans = []
    for i in range(len(THRESHOLDS)*len(SHIFTS)):
        group = [value(row, i, column) for row in layers]
        spans.append(None if None in group else [min(group), max(group)])
    trial = [value(model, i, column) for i in range(len(SHIFTS))]
    center = spans[len(spans)//2]
    level = trial[len(trial)//2]
    distance = None
    if center is not None and level is not None:
        distance = round(level-min(max(center[0], level), center[1]), 4)
    if None in trial or None in spans:
        state = "unresolved"
    else:
        lower, upper = zip(*spans)
        if min(trial) > max(upper):
            state = "above"
        elif max(trial) < min(lower):
            state = "below"
        elif min(trial) >= max(lower) and max(trial) <= min(upper):
            state = "inside"
        else:
            state = "sensitive"
    return dict(seconds=CENTERS[column], rangeDb=center, modelDb=level, outsideDb=distance,
                placement=state)


def compare(reference, renders):
    def index(rows, expected):
        by_key = {(row["note"], row["layer"]): row for row in rows}
        if len(by_key) != len(rows) or set(by_key) != set(expected):
            raise ValueError("incomplete or duplicate pitch grid")
        return by_key

    samples = index(reference, product(NOTES, LAYERS))
    model = index(renders, product(NOTES, (None,)))
    results = []
    for n in NOTES:
        layers = [samples[n, v] for v in LAYERS]
        values = [contrast(layers, model[n, None], i) for i in range(1, len(CENTERS))]
        results.append(dict(note=n, readings=values))
    return results


def summary(results):
    groups = []
    for first, last in BANDS:
        rows = [entry["readings"] for entry in results if first <= entry["note"] <= last]
        for column in zip(*rows, strict=True):
            counts = Counter(value["placement"] for value in column)
            gaps = [abs(v["outsideDb"]) for v in column if v["outsideDb"] is not None]
            groups.append(dict(range=[first, last], seconds=column[0]["seconds"],
                               counts=dict(counts), centralCount=len(gaps),
                               medianGapDb=None if not gaps else round(float(np.median(gaps)), 4)))
    return groups


def report(reference, renders, pack_hash, renderer_hash):
    comparisons = compare(reference["rows"], renders)
    return dict(role="development-validation", sampleRateHz=RATE, blockSize=128,
                scoreTemplate=HOLD, modelVelocity=96, durationSeconds=9.5,
                packSha256=pack_hash, rendererSha256=renderer_hash,
                shiftsSeconds=SHIFTS, thresholdsDb=THRESHOLDS, centersSeconds=CENTERS,
                windowSeconds=.2, recordingFloorDbfs=RECORDING_FLOOR_DBFS,
                relativeFloorDb=RELATIVE_FLOOR_DB, recordingTailGuardFrames=TAIL_GUARD,
                reference=reference, renders=renders, comparisons=comparisons,
                byRegister=summary(comparisons))


def run(raw, renderer, model):
    def hashes():
        return [sha256(path.read_bytes()).hexdigest() for path in (model, renderer)]

    before = hashes()
    reference = library(raw)
    renders = []
    for note in NOTES:
        x, digest = render(renderer, model, score(note), RATE, 9.5, 128)
        renders.append(observe(x, note, digest))
    if before != hashes():
        raise ValueError("renderer or piano changed during sweep")
    return report(reference, renders, *before)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=ROOT / "work/acoustic-data/raw" / SOURCE)
    for field in ("renderer", "model", "output"):
        parser.add_argument("--"+field, type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("output already exists")
    data = run(args.raw, args.renderer, args.model)
    with args.output.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, indent=2, allow_nan=False)
        handle.write("\n")
