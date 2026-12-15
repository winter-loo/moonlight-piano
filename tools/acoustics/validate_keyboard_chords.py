"""Evaluate the frozen dry loss trial on reserved, same-piano triads."""
import argparse
from hashlib import sha256
from itertools import product
import json
from math import isfinite, log
from statistics import mean
from pathlib import Path
import re

from . import keyboard_decay as decay
from .disklavier_chords import RATE, ROOT, SHIFTS, SOURCE, WINDOWS, check_split, score_rows
from .keyboard_chords import check_prefix
from .keyboard_replay import BASE_PACK, DURATION, digest, write_report


def read(path):
    return json.loads(path.read_bytes())


def verify_reference(reference):
    directory = ROOT / "data/acoustic"
    sources = read(directory / "registry.json")["sources"]
    source = next(s for s in sources if s["id"] == SOURCE)
    check_split(source, read(directory / "development-splits.json")["roles"])
    expected = {a["id"]: a["integrity"]["sha256"] for a in source["assets"]}
    if (reference["source"] != SOURCE or reference["role"] != "development-validation"
            or reference["inputSha256"] != expected or reference["rate"] != RATE
            or tuple(reference["shiftsSeconds"]) != SHIFTS
            or {k: tuple(v) for k, v in reference["windowsSeconds"].items()} != WINDOWS):
        raise ValueError("unregistered triad reference or timing")
    for row, expected in zip(reference["rows"], score_rows(), strict=True):
        if any(row[k] != v for k, v in expected.items()):
            raise ValueError("reference differs from the registered chord schedule")


def verify_fit(folder):
    fit = read(folder / "fit.json")
    scale, original = read(folder / "scale.json"), read(folder / "control.json")
    control = original["identity"]
    base = BASE_PACK.read_text(encoding="ascii")
    if (fit["compiler"] != "keyboard-decay-v1" or fit["role"] != "calibration"
            or fit["inputSha256"] != scale["inputSha256"]
            or fit["referenceSha256"] != digest(folder / "scale.json")
            or fit["controlSha256"] != digest(folder / "control.json")
            or fit["renderer"] != control["renderer"] or fit["baselineSha256"] != control["pack"]
            or sha256(base.encode("ascii")).hexdigest() != control["pack"]):
        raise ValueError("frozen isolated-note fit or control changed")
    bank = decay.measurements(scale, original)
    fitted, _ = decay.compile_pack(base, bank)
    if fit["modelSha256"] != sha256(fitted.encode("ascii")).hexdigest():
        raise ValueError("trial does not reproduce from the isolated calibration")
    return control, fit["modelSha256"], -bank[(60, 80), decay.CENTER, "earlyHold"].error


def verify_replay(reference, before, after, isolated, fitted):
    identity = before["identity"]
    if (after["identity"] != dict(identity, pack=fitted)
            or identity["seed"] != 0x4d4f4f4e or identity["block"] != 128
            or identity["durationSeconds"] != DURATION or identity["rate"] != RATE
            or tuple(identity["shiftsSeconds"]) != SHIFTS
            or any(identity[k] != v for k, v in isolated.items() if k != "analysis")):
        raise ValueError("chord pack, renderer or replay settings differ from the isolated trial")
    for name in ("disklavier_chords.py", "disklavier_dynamics.py", "disklavier_scale.py"):
        if identity["analysis"][name] != reference["scripts"][name]:
            raise ValueError("reference and model estimators differ")
    for name, value in isolated["analysis"].items():
        if identity["analysis"][name] != value:
            raise ValueError("isolated-note estimator changed")
    for render in (before, after):
        check_prefix(render["rows"])
        if len(render["rows"]) != len(reference["rows"]):
            raise ValueError("incomplete chord renders")
        for row in render["rows"]:
            if not re.fullmatch("[a-f0-9]{64}", row["audioHash"]) or not isfinite(row["peak"]):
                raise ValueError("invalid rendered waveform metadata")


def observations(rows, frames):
    available, missing, flagged = {}, [], []
    for row in rows:
        note = (row["root"], row["kind"])
        key = (note, row["velocity"])
        command = row["keyOnFrame"]
        center = row["detectorReadings"][1]["frame"]
        if center is None or abs(center-command) > RATE * .050:
            flagged.append(dict(index=row["index"], offsetFrames=None if center is None else center-command))
        try:
            for point, window in product(decay.SELECTION, WINDOWS):
                level, centroid = decay._reading(row, *point, window)
                frame = row["detectorReadings"][point[0]]["frame"]
                start, stop = (frame + round((s + SHIFTS[point[1]]) * RATE) for s in WINDOWS[window])
                if not (command - RATE//4 <= frame < command + RATE and 0 <= start < stop <= frames
                        and stop < row["keyOffFrame"]):
                    raise ValueError(f"out-of-range {window} window")
                available[key, point, window] = level, centroid
            if not row["complete"]:
                raise ValueError("reported incomplete chord")
        except ValueError as error:
            missing.append(dict(index=row["index"], key=key, error=str(error)))
    return available, dict(missing=missing, flagged=flagged)


def arm_metrics(bank, keys, points, window, gain):
    samples = list(product(keys, points))
    readings = [bank[key, p, window] for key, p in samples]
    changes = [decay._change(bank, key, p, window) for key, p in samples]
    steps, pairs = [], 0
    for chord, (low, high), point in product(sorted({k[0] for k in keys}), ((49, 80), (80, 96)), points):
        if (chord, low) not in keys or (chord, high) not in keys:
            continue
        pairs += 1
        a, b = (bank[(chord, velocity), point, window] for velocity in (low, high))
        if b.model <= a.model:
            steps.append(dict(note=chord, velocities=[low, high], detector=point[0], offset=SHIFTS[point[1]],
                              measuredDb=b.recorded-a.recorded, renderedDb=b.model-a.model))
    return dict(count=len(samples), levelMaeDb=mean(abs(r.error + gain) for r in readings),
                decayMaeDb=mean(map(abs, changes)), centroidLogMae=mean(abs(log(r.centroid_ratio)) for r in readings),
                adjacentSteps=pairs, reversals=len(steps), reversedSteps=steps)


def summary(before, after, keys, points, gain, window):
    arms = [arm_metrics(arm, keys, points, window, gain) for arm in (before, after)]
    worst = decay._largest_regression(before, after, keys, points, window, gain)
    return dict(before=arms[0], after=arms[1], worstChanges=worst)


def guards(label, window, row):
    a, b = row["before"], row["after"]
    failures = []
    if window in decay.LATE and b["decayMaeDb"] >= a["decayMaeDb"]:
        failures.append(label + "/decay")
    if window == "earlyHold" and b["levelMaeDb"] > a["levelMaeDb"]:
        failures.append(label + "/level")
    if b["centroidLogMae"] > a["centroidLogMae"]:
        failures.append(label + "/centroid")
    if b["reversals"] > a["reversals"]:
        failures.append(label + "/reversals")
    return failures


def compare(reference, control, trial, gain):
    frames = round(RATE * DURATION)
    ref, raw = observations(reference["rows"], reference["frames"])
    first, base = observations(control["rows"], frames)
    second, candidate = observations(trial["rows"], frames)
    coverage = dict(reference=raw, control=base, candidate=candidate)
    excluded = {x["index"] for arm in coverage.values() for x in arm["missing"]}
    groups, cases, failures = [], [], []
    keys, before, after = [], {}, {}
    for row in score_rows():
        key = ((row["root"], row["kind"]), row["velocity"])
        if row["index"] in excluded:
            failures.append(f"chord/{row['index']}/incomplete")
            continue
        keys.append(key)
        for point, window in product(decay.SELECTION, WINDOWS):
            slot = (key, point, window)
            level, centroid = ref[slot]
            for model, bank in ((first, before), (second, after)):
                rms, hz = model[slot]
                bank[slot] = decay.Reading(level, rms, hz / centroid)
        errors = {}
        for window in WINDOWS:
            errors[window] = [dict(levelDb=b[key, decay.CENTER, window].error + gain,
                                   decayDb=decay._change(b, key, decay.CENTER, window),
                                   logCentroid=log(b[key, decay.CENTER, window].centroid_ratio))
                              for b in (before, after)]
        cases.append(dict(index=row["index"], key=key, notes=row["notes"], signedBeforeAfter=errors))

    def breakdown(index):
        groups = {}
        for key in keys:
            groups.setdefault(str(key[0][index]), []).append(key)
        return {name: {w: summary(before, after, subset, (decay.CENTER,), gain, w) for w in WINDOWS}
                for name, subset in groups.items()}

    for name, augmented in (("offGrid", False), ("onGrid", True)):
        subset = [k for k in keys if (k[0][1] == "augmented") == augmented]
        for alignment, points in decay.ALIGNMENTS.items():
            results = {}
            if subset:
                for window in WINDOWS:
                    row = summary(before, after, subset, points, gain, window)
                    results[window] = row
                    failures.extend(guards(f"{name}/{alignment}/{window}", window, row))
            groups.append(dict(group=name, sensitivity=alignment, cases=len(subset), expected=21 if augmented else 63,
                               windows=results))
    return dict(schemaVersion=1, fixedGainDb=gain, coverage=coverage, cases=cases, byRoot=breakdown(0), byKind=breakdown(1),
                groups=groups, failures=failures, passed=not failures)


def markdown(report):
    verdict = "passed" if report["passed"] else "failed"
    lines = ["# Dry triad transfer", "", report["attribution"], "",
             f"The registered development check **{verdict}**. Both arms use the isolated C4/80 gain "
             f"of {report['fixedGainDb']:+.6f} dB. This is a same-session check.", "",
             "The off-grid group includes major, minor and diminished triads. Augmented chords are on-grid. "
             "Each chord counts once. Sensitivity readings share the same recording. A missing reading excludes "
             "the paired chord from descriptive means and blocks a pass. No adjacent step bridges a gap.", ""]
    for name, arm in report["coverage"].items():
        lines.append(f"- {name} has {len(arm['flagged'])} timing flags and {len(arm['missing'])} incomplete chords.")
        lines.extend(f"  - Index {r['index']} {r['key']} — {r['error']}" for r in arm["missing"])
    lines.extend(["", "Original → trial errors are mean absolute values. Level and decay use dB. Centroid uses "
                  "the natural logarithm of the frequency ratio. The reversal denominator counts measured steps.",
                  "", "| Group | Alignment | Chords | Window | Level | Decay | Centroid | Reversals |",
                  "| --- | --- | ---: | --- | ---: | ---: | ---: | ---: |"])
    for group in report["groups"]:
        for window, row in group["windows"].items():
            def pair(metric, spec=".4f"):
                return " → ".join(format(row[arm][metric], spec) for arm in ("before", "after"))
            lines.append(f"| {group['group']} | {group['sensitivity']} | {group['cases']}/{group['expected']} "
                         f"| {window} | {pair('levelMaeDb')} | {pair('decayMaeDb')} | {pair('centroidLogMae')} "
                         f"| {pair('reversals', 'd')} of {row['before']['adjacentSteps']} |")
    if report["failures"]:
        lines.extend(["", "## Failed checks", ""] + ["- " + reason for reason in report["failures"]])
    lines.extend(["", "The JSON includes signed case errors, register summaries, the largest regressions, "
                  "timing flags and all reversed steps. No listening or cross-piano claim follows.", ""])
    return "\n".join(lines)


def run(fit_dir, reference_path, folder):
    reference = read(reference_path)
    verify_reference(reference)
    isolated, model, gain = verify_fit(fit_dir)
    control, trial = (read(folder / name) for name in ("control.json", "candidate.json"))
    verify_replay(reference, control, trial, isolated, model)
    report = compare(reference, control, trial, gain)
    report.update(source=SOURCE, role=reference["role"], attribution=reference["attribution"], url=reference["url"],
                  uncertainty=reference["uncertainty"], renderer=isolated["renderer"], baseline=isolated["pack"],
                  candidate=model, referenceSha256=digest(reference_path), fitSha256=digest(fit_dir / "fit.json"),
                  controlSha256=digest(folder / "control.json"), candidateSha256=digest(folder / "candidate.json"),
                  analysisSha256=digest(Path(__file__)), alignments=decay.ALIGNMENTS)
    write_report(folder / "comparison.json", report)
    (folder / "comparison.md").write_bytes(markdown(report).encode())
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fit-dir", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--render-dir", type=Path, required=True)
    args = parser.parse_args()
    if not run(args.fit_dir, args.reference, args.render_dir)["passed"]:
        raise SystemExit("Development guards failed. See comparison.md and comparison.json.")
