"""Screen adjacent-order predictions on the frozen dry Disklavier calibration strikes."""
import argparse
from collections import Counter
from hashlib import sha256
import json
import math
from pathlib import Path
import platform
import subprocess
from zipfile import ZipFile

import numpy as np
import soundfile as sf

from .disklavier import RATE, ROOT, SOURCE, selected_strikes, verified_source
from .disklavier_scale import SHIFTS, VELOCITIES, verify_ranges

EVIDENCE = ROOT / "docs/audio/evidence/full-keyboard"
REFERENCE = "a17eb4e5702fbfb857243ec24a651c47fd2be0bd78f2c5e0c1a244f7dda29ce2"
FIT = "7e7382c37e9cc83659f3d9d28c38273b2badb878632e5bcff1895cfde47a2277"
NOTES = (24, 28)
ORDERS = range(3, 12)
TYPES = ("sum", "difference")
FRAMES = round(1.2 * RATE)
BIN = RATE / FRAMES


def archived(archive, name, digest):
    with ZipFile(EVIDENCE / archive) as z:
        data = z.read(name)
    if sha256(data).hexdigest() != digest:
        raise ValueError(f"changed calibration input {name}")
    return json.loads(data)


def spectrum(audio):
    """One-sided power, including both channels. Pad the shorter background to the signal grid."""
    frames = len(audio)
    if frames not in (FRAMES, FRAMES // 2) or audio.shape != (frames, 2) or not np.isfinite(audio).all():
        raise ValueError("incomplete or invalid stereo window")
    w = np.hanning(frames)
    transformed = np.fft.rfft(audio*w[:, None], n=FRAMES, axis=0)
    power = np.sum(abs(transformed)**2, axis=1) / (FRAMES * np.sum(w*w))
    power[1:-1] *= 2
    return power


def window(stream, start, frames, end):
    if start < 0 or start + frames > min(end, len(stream)):
        raise ValueError("incomplete window or release overlap")
    stream.seek(start)
    audio = stream.read(frames, always_2d=True)
    if len(audio) != frames:
        raise ValueError("truncated audio")
    return spectrum(audio)


def db(value, reference):
    return 10*math.log10(value/reference) if min(value, reference) > 0 else None


def band(signal, background, hz):
    first, last = math.ceil(hz/BIN - 2), math.floor(hz/BIN + 2)
    if first < 1 or last >= len(signal)-1:
        raise ValueError("target band crosses DC or Nyquist")
    peaks = [i for i in range(first, last+1) if signal[i-1] < signal[i] > signal[i+1]]
    peak = max(peaks, key=signal.__getitem__) if peaks else None
    level = float(signal[first:last+1].sum())
    noise = float(background[first:last+1].sum())
    return dict(centerHz=hz, peakHz=peak*BIN if peak is not None else None,
                power=level, backgroundPower=noise, overBackgroundDb=db(level, noise))


def predictions(reading):
    parents = {p["index"]: p["hz"] for p in reading["partials"] if p.get("hz") is not None}
    fundamental, stiffness = reading["fundamental"]["hz"], reading["fit"]["B"]
    targets = {}
    for order in ORDERS:
        if order in parents and order+1 in parents:
            low, high = parents[order], parents[order+1]
            if not 0 < low < high:
                raise ValueError("unordered measured partials")
            targets[order, "sum"] = high + low
            targets[order, "difference"] = high - low
    transverse = {f"measured-{i}": f for i, f in parents.items()}
    transverse.update({f"fit-{i}": fundamental*i*math.sqrt((1 + stiffness*i*i)/(1 + stiffness))
                       for i in range(1, 33)})
    return parents, targets, transverse


def nearest(hz, competitors):
    name = min(competitors, key=lambda key: abs(competitors[key]-hz))
    return dict(name=name, centerHz=competitors[name], gapHz=abs(competitors[name]-hz))


def screen(signal, background, reading):
    parents, targets, transverse = predictions(reading)
    measured = {i: band(signal, background, f) for i, f in parents.items()}
    shift = reading["fundamental"]["hz"] / 2
    lines = []
    for order in ORDERS:
        for kind in TYPES:
            fail = []
            row = dict(order=order, kind=kind, failures=fail)
            lines.append(row)
            if (order, kind) not in targets:
                fail.append("missing-parent")
                continue
            hz = targets[order, kind]
            target = band(signal, background, hz)
            other = {f"{k}-{n}": f for (n, k), f in targets.items() if (n, k) != (order, kind)}
            neighbors = [band(signal, background, hz+offset) for offset in (-shift, shift)]
            margins = [db(target["power"], b["power"]) for b in neighbors]
            row.update(target=target, transverse=nearest(hz, transverse),
                       combination=nearest(hz, other), shifted=neighbors, advantagesDb=margins)
            for competitor in ("transverse", "combination"):
                if row[competitor]["gapHz"] <= 4*BIN:
                    fail.append(competitor + "-overlap")
            for label, item in [("target", target), ("lower", measured[order]), ("upper", measured[order+1])]:
                if item["peakHz"] is None:
                    fail.append(label + "-no-peak")
                if item["overBackgroundDb"] is None or item["overBackgroundDb"] < 20:
                    fail.append(label + "-low-contrast")
            if any(value is None or value < 10 for value in margins):
                fail.append("shifted-control")
    return dict(parents=measured, lines=lines)


def summarize(windows):
    counts = Counter()
    hits = Counter()
    seen = set()
    for entry in windows:
        key = (entry["note"], entry["velocity"], entry["detector"], entry["shiftSeconds"])
        if key in seen or key[0] not in NOTES or key[1] not in VELOCITIES or key[2] not in range(3) or key[3] not in SHIFTS:
            raise ValueError("unexpected or duplicate strike window")
        seen.add(key)
        if [(row["order"], row["kind"]) for row in entry["lines"]] != [(n, k) for n in ORDERS for k in TYPES]:
            raise ValueError("incomplete set of predictions")
        for line in entry["lines"]:
            counts.update(line["failures"])
            if not line["failures"]:
                hits[entry["note"], line["order"], line["kind"], entry["velocity"]] += 1
    if len(seen) != len(NOTES)*len(VELOCITIES)*3*len(SHIFTS):
        raise ValueError("missing strike window")
    groups = []
    for note in NOTES:
        for order in ORDERS:
            for kind in TYPES:
                passes = {v: hits[note, order, kind, v] for v in VELOCITIES}
                support = [v for v, count in passes.items() if count == 3*len(SHIFTS)]
                groups.append(dict(note=note, order=order, kind=kind, passingWindows=passes,
                                   supportedVelocities=support, followUp=len(support) >= 2))
    return dict(passingWindows=sum(hits.values()), failureCounts=counts, groups=groups)


def measure(raw):
    subprocess.run(["node", "scripts/acoustic-data-registry.mjs", "validate"], cwd=ROOT, check=True)
    source, assets, paths = verified_source(raw, SOURCE, {"license", "dry-master", "dry-events"})
    if (source["status"] != "product-eligible" or source["permittedUse"]["commercial"] is not True
            or source["permittedUse"]["modelParameterFitting"] is not True
            or source["license"]["spdx"] != "CC-BY-4.0" or source["license"]["evidenceAssetId"] != "license"
            or assets["license"]["role"] != "license-evidence"
            or any(assets[name]["role"] != "calibration" for name in ("dry-events", "dry-master"))):
        raise ValueError("dry calibration use is not permitted")
    hashes = {key: asset["integrity"]["sha256"] for key, asset in assets.items()}
    matched = verify_ranges(paths["dry-master"], source, assets["dry-master"])
    ref = archived("felt-transition-scan.zip", "reference-disklavier-scale.json", REFERENCE)
    fit = archived("recorded-dispersion-surface.zip", "stretch-measurements.json", FIT)
    if (fit["master"] != hashes["dry-master"] or fit["reference"] != REFERENCE
            or ref["attribution"] != source["license"]["attribution"]
            or ref["inputSha256"] != hashes or ref["matchedDryRanges"] != matched
            or ref["source"] != SOURCE or ref["role"] != "calibration" or fit["role"] != "calibration"
            or tuple(ref["shiftsSeconds"]) != SHIFTS or ref["nativeRateHz"] != RATE):
        raise ValueError("inconsistent calibration inputs")
    rows = {(r["note"], r["velocity"]): r["readings"] for r in fit["rows"]}
    strikes = {(s["midiNote"], s["velocity"]): s for s in ref["strikes"]}
    windows = []
    with sf.SoundFile(paths["dry-master"]) as audio:
        if (audio.format, audio.subtype, audio.samplerate, audio.channels) != ("AIFF", "PCM_24", RATE, 2):
            raise ValueError("unexpected recording format")
        for velocity in VELOCITIES:
            midi = selected_strikes(paths["dry-events"], False, velocity, NOTES)
            for note in NOTES:
                strike = strikes[note, velocity]
                detectors, readings = strike["detectorReadings"], rows[note, velocity]
                if (len(detectors) != 3 or len(readings) != 3
                        or any(strike[k] != v for k, v in midi[note, 0].items())):
                    raise ValueError("strike or detector mismatch")
                pre = round((strike["keyOnSeconds"] - .65)*RATE)
                release = round(strike["keyOffSeconds"]*RATE)
                background = window(audio, pre, FRAMES//2, round(strike["keyOnSeconds"]*RATE))
                for i, (detector, reading) in enumerate(zip(detectors, readings)):
                    if not reading["eligible"] or reading["frame"] != detector["frame"]:
                        raise ValueError("unavailable or inconsistent partial fit")
                    for shift in SHIFTS:
                        start = detector["frame"] + round((.1+shift)*RATE)
                        signal = window(audio, start, FRAMES, release)
                        windows.append(dict(note=note, velocity=velocity, detector=i, shiftSeconds=shift,
                                            startFrame=start, backgroundFrame=pre, releaseFrame=release,
                                            **screen(signal, background, reading)))
    return dict(source=SOURCE, role="calibration", url=ref["sourceUrl"], attribution=source["license"]["attribution"],
                inputs=hashes, matchedDryRanges=matched, referenceSha256=REFERENCE, fitSha256=FIT,
                toolSha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                versions=dict(python=platform.python_version(), numpy=np.__version__, soundfile=sf.__version__,
                              libsndfile=sf.__libsndfile_version__),
                nativeRateHz=RATE, signalFrames=FRAMES, backgroundFrames=FRAMES//2, binHz=BIN,
                thresholds=dict(halfWidthHz=2*BIN, minExclusiveGapHz=4*BIN, minContrastDb=20,
                                minShiftAdvantageDb=10, minimumVelocities=2),
                uncertainty="Six strikes. Detector and timing perturbations are repeated measurements of the same data. "
                            "Fitted partials are extrapolations. The source of a spectral line is not identifiable here.",
                summary=summarize(windows), windows=windows)


def markdown(report):
    summary = report["summary"]
    rows = ["# Adjacent-order screen on dry Disklavier strikes", "", report["attribution"], "",
            f"[Recording source]({report['url']}). {report['uncertainty']}", "",
            "Each entry counts passing windows out of nine in velocity order 49 / 80 / 96. "
            "Follow-up requires all nine at each of at least two velocities.", "",
            "| MIDI | Pair | Target | Passing windows | Follow up |", "| ---: | --- | --- | --- | --- |"]
    for group in summary["groups"]:
        n = group["order"]
        counts = " / ".join(str(v) for v in group["passingWindows"].values())
        rows.append(f"| {group['note']} | {n}, {n+1} | {group['kind']} | {counts} | "
                    f"{'yes' if group['followUp'] else 'no'} |")
    rows += ["", "## Overlapping reasons for exclusion", ""]
    rows += [f"- {key} ({count})" for key, count in sorted(summary["failureCounts"].items())]
    return "\n".join(rows)+"\n"


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--raw", type=Path, default=ROOT / "work/acoustic-data/raw" / SOURCE)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    result = measure(args.raw)
    if args.output.suffix != ".json":
        cli.error("expected .json output")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes((json.dumps(result, indent=2, allow_nan=False)+"\n").encode())
    args.output.with_suffix(".md").write_bytes(markdown(result).encode())
