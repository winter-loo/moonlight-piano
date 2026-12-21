"""Replay a delayed half-pedal gesture and compare its decay against QMUL Disklavier."""

import argparse
from hashlib import sha256
from itertools import product
import json
import math
from pathlib import Path
from statistics import mean

import numpy as np

from .radiation_trial import render


REFERENCE = "e68b942ae951cd59ee450c9bb9dee971a1f8114ab77003388c84f853ffcd0302"
RATE = 44_100
SHIFTS = (-.025, 0., .025)
WINDOWS = ("afterPedalledKeyOff", "beforePedalLift")
ARMS = ("control", "candidate")
SCREEN = tuple((n, 96) for n in (36, 48, 60, 72, 84, 92, 96)) + ((60, 49), (60, 80))
GRID = tuple(product(range(24, 89, 4), (49, 80, 96)))
SUITES = {"screen": (SCREEN, (64, 96, 127)), "grid": (GRID, (64, 127))}


def events(note, velocity, depth):
    return (f"0,sustain,0,0\n26460,note_on,{note},{velocity/127:.17g}\n"
            f"48510,sustain,0,{depth/127:.17g}\n70560,note_off,{note},{85/127:.17g}\n"
            "114660,sustain,0,0\n")


def reference(raw):
    if sha256(raw).hexdigest() != REFERENCE:
        raise ValueError("expected the frozen QMUL pedalling analysis")
    return json.loads(raw)


def fingerprint(path):
    return sha256(path.read_bytes()).hexdigest()


def pcm(samples):
    return sha256(samples.astype("<f4", copy=False).tobytes()).hexdigest()


def observe(samples, windows):
    if samples.shape != (116865, 2) or not np.isfinite(samples).all() or np.any(samples[:26460]):
        raise ValueError("invalid delay or stereo signal")

    def level(a, b, shift):
        cut = samples[26460+round((a+shift)*RATE):26460+round((b+shift)*RATE)]
        return 10*math.log10(float(np.mean(cut*cut)))

    levels = {k: [level(a, b, t) for t in SHIFTS] for k, (a, b) in windows.items()}
    return dict(peak=float(np.max(abs(samples))), pcm=pcm(samples),
                beforePedal=pcm(samples[:48510]), beforeRelease=pcm(samples[:70560]), levels=levels)


def replay(exe, pack, arm, key, windows):
    score = events(*key)
    x, audio = render(exe, pack, score, RATE, 2.65, 128)
    return dict(arm=arm, key=list(key), events=sha256(score.encode()).hexdigest(),
                audio=audio, **observe(x, windows))


def index(rows, suite, windows):
    notes, depths = SUITES[suite]
    required = {(arm, n, v, d) for arm, (n, v), d in product(ARMS, notes, depths)}
    indexed = {(r["arm"], *r["key"]): r for r in rows}
    if len(indexed) != len(rows) or set(indexed) != required:
        raise ValueError("incomplete, duplicate or unexpected observation")
    for (_, n, v, d), row in indexed.items():
        if row["events"] != sha256(events(n, v, d).encode()).hexdigest():
            raise ValueError("input events changed")
        for field in ("audio", "pcm", "beforePedal", "beforeRelease"):
            digest = row[field]
            if len(digest) != 64 or len(bytes.fromhex(digest)) != 32:
                raise ValueError("missing render digest")
        if not math.isfinite(row["peak"]) or row["peak"] <= 0:
            raise ValueError("invalid peak")
        for w in windows:
            levels = row["levels"][w]
            if len(levels) != len(SHIFTS) or not all(map(math.isfinite, levels)):
                raise ValueError("invalid analysis window")
    return indexed


def compare(rows, suite, ref):
    notes, depths = SUITES[suite]
    measured = {(r["midiNote"], r["velocity"], r["cc64"]): r
                for r in ref["strikes"] if r["pedalOffsetSeconds"] == .5}
    records = index(rows, suite, ref["windowsSeconds"])
    checks, comparisons, summary, failures = [], [], [], []
    for n, v in notes:
        for depth in depths:
            a, b = [records[arm, n, v, depth] for arm in ARMS]
            equal = {f: a[f] == b[f] for f in ("beforePedal", "beforeRelease", "pcm")}
            checks.append(dict(note=n, velocity=v, depth=depth, **equal))
            for field, match in equal.items():
                if not match and (field != "pcm" or depth != 64 or n >= 90):
                    failures.append(dict(note=n, velocity=v, depth=depth, check=field))
            for arm, row in zip(ARMS, (a, b)):
                if row["peak"] >= .98:
                    failures.append(dict(note=n, velocity=v, depth=depth, arm=arm, check="peak"))
        for window, i in product(WINDOWS, range(3)):
            def contrast(half, full):
                def level(x):
                    return x[window][i] - x["held"][i]
                return level(half) - level(full)

            recording = contrast(*(measured[n, v, d]["correctedDbfs"] for d in (64, 127)))
            model = {arm: contrast(*(records[arm, n, v, d]["levels"] for d in (64, 127)))
                     for arm in ARMS}
            errors = {arm: x-recording for arm, x in model.items()}
            comparisons.append(dict(note=n, velocity=v, damped=n < 90, window=window,
                                    shift=SHIFTS[i], recorded=recording, model=model, errors=errors,
                                    flags={str(d): measured[n, v, d]["attack"]["flags"]
                                           for d in (64, 127)},
                                    regressed=abs(errors["candidate"]) > abs(errors["control"])))
    for damped, window, shift in product((True, False), WINDOWS, SHIFTS):
        selected = [r for r in comparisons if (r["damped"], r["window"], r["shift"])
                    == (damped, window, shift)]
        if not selected:
            continue
        mae = {arm: mean(abs(r["errors"][arm]) for r in selected) for arm in ARMS}
        summary.append(dict(damped=damped, window=window, shift=shift, count=len(selected),
                            mae=mae, regressions=sum(r["regressed"] for r in selected)))
        if damped and mae["candidate"] >= mae["control"]:
            failures.append(dict(window=window, shift=shift, check="mean absolute error"))
    return dict(referenceSha256=REFERENCE, source=ref["sourceUrl"], attribution=ref["attribution"],
                role="calibration", windowsSeconds=ref["windowsSeconds"], shifts=SHIFTS,
                contrast="(post-release minus held) at CC64=64 minus CC64=127, dB",
                error="model minus recording", checks=checks, comparisons=comparisons,
                summary=summary, failures=failures, screeningPassed=not failures)


def identity(exe, control, candidate):
    return dict(renderer=fingerprint(exe), control=fingerprint(control), candidate=fingerprint(candidate))


def run(exe, control, candidate, ref, suite):
    models = dict(control=control, candidate=candidate)
    ids = identity(exe, control, candidate)
    notes, depths = SUITES[suite]
    rows = []
    for (n, v), d, arm in product(notes, depths, ARMS):
        rows.append(replay(exe, models[arm], arm, (n, v, d), ref["windowsSeconds"]))
        print(arm, n, v, d, flush=True)
    if identity(exe, control, candidate) != ids:
        raise ValueError("renderer or pack changed during replay")
    return dict(suite=suite, identity=ids, rows=rows, result=compare(rows, suite, ref))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("renderer", "control", "candidate", "reference", "output"):
        parser.add_argument("--"+option, type=Path, required=True)
    parser.add_argument("--suite", choices=SUITES, default="screen")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("output exists")
    report = run(args.renderer, args.control, args.candidate, reference(args.reference.read_bytes()),
                 args.suite)
    with args.output.open("x", encoding="utf-8", newline="\n") as file:
        json.dump(report, file, allow_nan=False, indent=2)
        file.write("\n")
    if report["result"]["failures"]:
        raise SystemExit(1)
