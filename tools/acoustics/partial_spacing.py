"""Measure the spacing of resolvable partials in a paired bridge-loading experiment."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
from scipy.signal import find_peaks, resample_poly
import soundfile as sf

from . import disklavier_scale
from .disklavier import RATE, ROOT, SOURCE, verified_source
from .radiation_trial import RATE_MODEL, check_use, render


NOTES = tuple(range(24, 85, 4))
VELOCITY = 80
WINDOW = (.10, .50)
SHIFTS = (-.005, 0., .005)
FFT_SIZE = 131072
LAW = "bridge_compensation=partial-stiffness-v1"


def paired_dispersions(uniform, loaded):
    def lines(data):
        return [s for s in data.decode("ascii").splitlines() if not s.startswith("instrument_id=")]

    first, second = lines(uniform), lines(loaded)
    if any(s.startswith("bridge_compensation=") for s in first) or second != first + [LAW]:
        raise ValueError("expected identical packs apart from ID and appended spring compensation")
    strings = [s.partition("=")[2].split(",") for s in first if s.startswith("string=")]
    return {int(c[0]): float(c[2]) for c in strings}


def peaks(samples, note, dispersion, shift=0.):
    """Return strongest local maxima near the nominal stiff-string series."""
    a, b = [round((t + shift)*RATE_MODEL) for t in WINDOW]
    x = samples[a:b]
    if a < 0 or x.shape != (b - a, 2) or not np.isfinite(x).all():
        raise ValueError("expected a complete finite stereo window")
    w = np.hanning(len(x))
    power = np.sum(np.abs(np.fft.rfft(w[:, None]*x, n=FFT_SIZE, axis=0))**2, axis=1)
    maximum = np.max(power)
    if not maximum > 0 or not np.isfinite(maximum):
        raise ValueError("no finite spectral peak")
    candidates = find_peaks(power)[0]
    freq = candidates*(RATE_MODEL/FFT_SIZE)
    f0 = 440.*2**((note-69)/12)
    found = {}
    for order in range(1, 33):
        target = f0*order*np.sqrt((1 + dispersion*order**2)/(1 + dispersion))
        if target > 10500:
            break
        radius = min(.29*f0, max(.024*target, 5.))
        ids = candidates[np.abs(freq-target) < radius]
        if not len(ids):
            continue
        k = ids[np.argmax(power[ids])]
        if power[k] < 1e-4*maximum or np.min(power[k-1:k+2]) <= 0:
            continue
        left, center, right = np.log(power[k-1:k+2])
        curvature = 2*center - left - right
        if curvature <= 0:
            continue
        hz = (k + .5*(right-left)/curvature)*RATE_MODEL/FFT_SIZE
        cents = 1200*np.log2(hz/target)
        if abs(cents) <= 45:
            found[str(order)] = dict(hz=hz, cents=cents, relativeDb=10*np.log10(power[k]/maximum))
    return found


def summarize(rows, arms=("uniform", "loaded"), *, from_hz=False):
    if len(arms) != 2 or len(set(arms)) != 2 or "reference" in arms:
        raise ValueError("two distinct comparison arms required")
    errors = []
    per_note = []
    no_fundamental = []
    missing = {k: 0 for k in arms}
    for row in rows:
        reference = row["reference"]
        for arm in missing:
            missing[arm] += len(reference.keys() - row[arm].keys())
        orders = reference.keys() & row[arms[0]].keys() & row[arms[1]].keys()
        if "1" not in orders:
            no_fundamental.append(row["note"])
            continue
        common = sorted(orders - {"1"}, key=int)
        if not common:
            continue

        def relative(arm, order):
            if from_hz:
                # Different B priors center the search on different frequencies.
                # Compare measured intervals without subtracting either prior.
                return 1200*np.log2(arm[order]["hz"]/arm["1"]["hz"]/int(order))
            return arm[order]["cents"] - arm["1"]["cents"]

        diffs = [[relative(row[key], order) - relative(reference, order)
                  for key in arms] for order in common]
        errors.extend(diffs)
        per_note.append(dict(note=row["note"], orders=list(map(int, common)),
                             meanAbsoluteCents=np.mean(np.abs(diffs), axis=0).tolist()))
    if not errors:
        raise ValueError("no paired partials above a common fundamental")
    absolute = np.abs(errors)
    return dict(arms=list(arms), commonOrders=len(errors), notes=per_note,
                missingFundamental=no_fundamental, missingReferencePeaks=missing,
                meanAbsoluteCents=absolute.mean(axis=0).tolist(),
                medianAbsoluteCents=np.median(absolute, axis=0).tolist(),
                countAtLeastTen=(absolute >= 10).sum(axis=0).tolist(),
                countAtLeastTwentyFive=(absolute >= 25).sum(axis=0).tolist())


def measure(renderer, uniform, loaded, raw):
    packs = dict(uniform=uniform, loaded=loaded)
    blobs = {k: path.read_bytes() for k, path in packs.items()}
    dispersion = paired_dispersions(**blobs)
    return measure_series(renderer, packs, raw, {n: dispersion[n] for n in NOTES}, inputs=blobs)


def measure_series(renderer, packs, raw, dispersion, *, inputs, order_limits=None):
    """Compare two renders. A common B uses cents, per-arm priors require absolute intervals."""
    distinct = [isinstance(prior, dict) for prior in dispersion.values()]
    if (len(packs) != 2 or {"reference", "midpoint"}.intersection(packs)
            or not distinct or any(distinct) != all(distinct)):
        raise ValueError("expected two packs and consistent search priors")
    from_hz = all(distinct)
    if from_hz and any(set(p) != {"reference", *packs} for p in dispersion.values()):
        raise ValueError("missing or unknown search arm")
    if {k: path.read_bytes() for k, path in packs.items()} != inputs:
        raise ValueError("packs changed since validation")
    renderer_hash = sha256(renderer.read_bytes()).hexdigest()
    source, _, paths = verified_source(raw, SOURCE, {"license", "dry-events", "dry-master"})
    check_use(source)
    capture = disklavier_scale.measure(raw)
    strikes = {r["midiNote"]: r for r in capture["strikes"] if r["velocity"] == VELOCITY}
    windows = [dict(shiftSeconds=t, rows=[]) for t in SHIFTS]
    if from_hz:
        for window in windows:
            window["sharedSearch"] = {key: dict(rows=[]) for key in (*packs, "midpoint")}
    files = []
    with sf.SoundFile(paths["dry-master"]) as master:
        for n, prior in dispersion.items():
            row = strikes[n]
            onset = row["observedAttackFrame"]
            frames = round(.62*RATE)
            if onset is None or onset < 4410 or onset + frames >= round(RATE*row["keyOffSeconds"]):
                raise ValueError(f"invalid dry strike for MIDI {n}")
            master.seek(onset - 4410)
            # Filter with real pre-onset samples and align both sources to a 48 kHz grid.
            audio = dict(reference=resample_poly(master.read(frames + 4410, always_2d=True),
                                                 160, 147, axis=0)[4800:])
            event = f"0,note_on,{n},{VELOCITY/127:.17g}\n"
            record = dict(note=n, observedAttackFrame=onset, event=event, floatWavSha256={})
            for key, pack in packs.items():
                audio[key], record["floatWavSha256"][key] = render(
                    renderer, pack, event, RATE_MODEL, .62, 128)
            files.append(record)
            for window in windows:
                def series(arm, b):
                    partials = peaks(audio[arm], n, b, window["shiftSeconds"])
                    if order_limits is None:
                        return partials
                    return {j: p for j, p in partials.items() if int(j) <= order_limits[n]}

                found = {arm: series(arm, prior[arm] if from_hz else prior) for arm in audio}
                window["rows"].append(dict(note=n, dispersion=prior, **found))
                if from_hz:
                    # A moving search window can select a different local maximum.
                    # Re-score both extremes and their midpoint with identical searches.
                    midpoint = sum(prior[k] for k in packs)/2
                    for name, test in window["sharedSearch"].items():
                        b = midpoint if name == "midpoint" else prior[name]
                        shared = {arm: series(arm, b) for arm in audio}
                        test["rows"].append(dict(note=n, dispersion=b, **shared))
            print("partial spacing", n, flush=True)
    if (any(path.read_bytes() != inputs[k] for k, path in packs.items())
            or sha256(renderer.read_bytes()).hexdigest() != renderer_hash):
        raise ValueError("pack or renderer changed during render")
    for window in windows:
        window["summary"] = summarize(window["rows"], tuple(packs), from_hz=from_hz)
        for test in window.get("sharedSearch", {}).values():
            test["summary"] = summarize(test["rows"], tuple(packs), from_hz=True)
    return dict(role="calibration", attribution=capture["attribution"], source=SOURCE,
                inputSha256=capture["inputSha256"], rendererSha256=renderer_hash,
                packSha256={k: sha256(data).hexdigest() for k, data in inputs.items()},
                windowSeconds=WINDOW, recordedRateHz=RATE, renderRateHz=RATE_MODEL, files=files,
                fftSize=FFT_SIZE, velocity=VELOCITY, alignments=windows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--renderer", type=Path, required=True)
    parser.add_argument("--uniform", type=Path, required=True)
    parser.add_argument("--loaded", type=Path, required=True)
    parser.add_argument("--raw", type=Path, default=ROOT / "work/acoustic-data/raw" / SOURCE)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = measure(args.renderer, args.uniform, args.loaded, args.raw)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, allow_nan=False, indent=2)
        stream.write("\n")
