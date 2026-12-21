"""Recheck unresolved Disklavier strings using a longer series on the same recording."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import soundfile as sf

from .analysis import AnalysisConfig, analyze_note
from .disklavier import RATE, ROOT, SOURCE, verified_source
from .partial_spacing import measure_series
from .radiation_trial import check_use

PREVIOUS = ROOT / "docs/audio/evidence/full-keyboard/recorded-dispersion-surface.zip"
MEASUREMENTS = "7e7382c37e9cc83659f3d9d28c38273b2badb878632e5bcff1895cfde47a2277"
REUSED = (28, 36, 52)
EXTENDED = (40, 44, 48)


def fit(samples, note):
    report = analyze_note(samples, RATE, {"note": note}, config=AnalysisConfig(max_partials=17))
    terms, curve = report["partials"], report["inharmonicity"]
    measured = report["fundamental"]["status"] == "measured"
    f = report["fundamental"].get("hz")
    offset = max((abs(p["hz"]/f - p["index"]) for p in terms), default=None) if measured else None
    eligible = (measured and len(terms) >= 4 and sum(p["index"] > 12 for p in terms) >= 3
                and curve.get("B", 0) > 0 and curve.get("rSquared", 0) >= .95 and offset < .39)
    return dict(eligible=eligible, orders=[p["index"] for p in terms],
                frequencies=[p["hz"] for p in terms], maxOffset=offset, fit=curve)


def qualify(rows):
    if len(rows) != 3 or {r["velocity"] for r in rows} != {49, 80, 96}:
        raise ValueError("need all three velocities for this note")
    if len({r["note"] for r in rows}) != 1 or any(len(r["readings"]) != 3 for r in rows):
        raise ValueError("need all three detector placements per strike of the same note")
    values = [p["fit"]["B"] for r in rows for p in r["readings"] if p["eligible"]]
    if len(values) != 9 or np.ptp(values) >= .1*np.median(values):
        return None
    return next(r["readings"][1]["fit"]["B"] for r in rows if r["velocity"] == 80)


def paired_priors(control, trial, anchors):
    def separate(blob):
        fields, values = [], {}
        for row in blob.decode("ascii").splitlines():
            if row.startswith("instrument_id="):
                continue
            if row.startswith("string="):
                cells = row[7:].split(",")
                values[int(cells[0])] = float(cells[2])
                cells[2] = ""
                row = "string=" + ",".join(cells)
            fields.append(row)
        return fields, values

    left, before = separate(control)
    right, after = separate(trial)
    if left != right or set(before) != set(range(21, 109)) or set(before) != set(after):
        raise ValueError("expected paired packs differing only in ID and dispersion")
    if any(before[n] != after[n] for n in before if n < 24 or n > 55):
        raise ValueError("unexpected changes outside the studied registers")
    for n in REUSED + EXTENDED:
        if abs(after[n] - anchors[n]) >= 1e-12:
            raise ValueError("trial does not use the qualified anchor")
    return {n: dict(reference=after[n], control=before[n], trial=after[n])
            for n in sorted(REUSED + EXTENDED)}


def spacing(renderer, control, trial, raw, measurement):
    if not measurement["complete"]:
        raise ValueError("incomplete register measurements")
    anchors = {int(n): value for n, value in measurement["accepted"].items()}
    inputs = dict(control=control.read_bytes(), trial=trial.read_bytes())
    priors = paired_priors(**inputs, anchors=anchors)
    limits = {n: 17 if n in EXTENDED else 12 for n in priors}
    report = measure_series(renderer, dict(control=control, trial=trial), raw, priors,
                            inputs=inputs, order_limits=limits)
    report["orderLimits"] = limits
    return report


def measure(raw):
    with ZipFile(PREVIOUS) as archive:
        data = archive.read("stretch-measurements.json")
    if sha256(data).hexdigest() != MEASUREMENTS:
        raise ValueError("expected the original 12-order screen")
    earlier = json.loads(data)
    source, catalog, files = verified_source(raw, SOURCE, {"license", "dry-master", "dry-events"})
    check_use(source)
    if catalog["dry-master"]["integrity"]["sha256"] != earlier["master"]:
        raise ValueError("recorded source changed")
    rows, accepted = [], {}
    with sf.SoundFile(files["dry-master"]) as master:
        if master.samplerate != RATE or master.channels != 2:
            raise ValueError("invalid recording format")
        for row in earlier["rows"]:
            n, velocity = row["note"], row["velocity"]
            if n in REUSED and velocity == 80:
                if len(row["readings"]) != 3 or not all(p["eligible"] for p in row["readings"]):
                    raise ValueError("ineligible 12-order anchor")
                accepted[n] = row["readings"][1]["fit"]["B"]
            if n not in EXTENDED:
                continue
            results, cache = [], {}
            for prior in row["readings"]:
                start, stop = prior["start"], prior["stop"]
                if prior["eligible"]:
                    raise ValueError("expected an unresolved original strike")
                if (start, stop) not in cache:
                    master.seek(start)
                    cache[start, stop] = fit(master.read(stop-start, always_2d=True), n)
                trial = cache[start, stop]
                common = [(i, hz) for i, hz in zip(trial["orders"], trial["frequencies"]) if i <= 12]
                if (len(common) != len(prior["partials"]) or
                        any(i != old["index"] or abs(hz-old["hz"]) >= 1e-5
                            for (i, hz), old in zip(common, prior["partials"]))):
                    raise ValueError("old observations changed")
                results.append(dict(start=start, stop=stop, earlierR2=prior["fit"]["rSquared"],
                                    **trial))
            rows.append(dict(note=n, velocity=velocity, readings=results))
    for n in EXTENDED:
        value = qualify([r for r in rows if r["note"] == n])
        if value is not None:
            accepted[n] = value
    return dict(role="calibration", attribution=earlier["sourceAttribution"],
                dryMasterSha256=earlier["master"], previousSha256=MEASUREMENTS,
                rows=rows, accepted=accepted, complete=set(accepted) == set(REUSED + EXTENDED))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=ROOT / "work/acoustic-data/raw" / SOURCE)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--renderer", type=Path)
    parser.add_argument("--control", type=Path)
    parser.add_argument("--trial", type=Path)
    args = parser.parse_args()
    models = (args.renderer, args.control, args.trial)
    if any(models) and not all(models):
        parser.error("supply --renderer, --control and --trial together")
    report = measure(args.raw)
    if all(models) and report["complete"]:
        report["spacing"] = spacing(*models, args.raw, report)
    with args.output.open("x", encoding="utf-8", newline="\n") as file:
        json.dump(report, file, allow_nan=False, indent=2)
        file.write("\n")
    if not report["complete"]:
        raise SystemExit(1)
