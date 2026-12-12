"""Inspect CC64 lift/return pairs in a verified cross-piano performance."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
from statistics import median

import soundfile as sf

from . import vienna

THRESHOLDS = (48, 64, 80)
ROLE = "crossPianoValidation"


def crossings(pedal, threshold):
    """Indices preserve the ordering of distinct messages logged on the same tick."""
    return [i for i in range(1, len(pedal))
            if (pedal[i - 1][1] >= threshold) != (pedal[i][1] >= threshold)]


def levels(audio, rate, lift, returned, radius):
    rows = []
    for shift in (-radius, 0., radius):
        row = dict(shiftSeconds=shift)
        for name, start, stop in [("before", lift - .100, lift - .050),
                                  ("after", returned + .050, returned + .100)]:
            lo, hi = round((start + shift)*rate), round((stop + shift)*rate)
            value = None
            if 0 <= lo < hi <= len(audio):
                value = vienna.stereo_level(audio, rate, start + shift, stop + shift)
                status = "silent" if value is None else "measured"
            else:
                status = "outside"
            row[name] = dict(firstFrame=lo, stopFrame=hi, rmsDbfs=value, status=status)
        a, b = row["before"]["rmsDbfs"], row["after"]["rmsDbfs"]
        row["changeDb"] = None if a is None or b is None else b - a
        rows.append(row)
    return rows


def inspect(keys, controls, threshold, anchor, tick_seconds, wav_origin, wav_step, radius, audio, rate):
    pedal = controls[64]
    edges = crossings(pedal, threshold)
    soft = [t for (_, a), (t, b) in zip(controls[67], controls[67][1:]) if a != b]
    notes = sorted((on, off, pitch, v, release)
                   for pitch, strikes in keys.items() for on, off, v, release in strikes)

    def time(tick):
        return wav_origin + tick * wav_step

    def held(tick):
        return sorted(pitch for on, off, pitch, _, _ in notes if on <= tick < off)

    gestures = []
    for k, i in enumerate(edges):
        start, value = pedal[i]
        if value >= threshold:
            continue
        gesture = dict(liftIndex=i, liftTick=start, cc64AtLift=value, liftWavSeconds=time(start),
                       preroll=start < anchor, heldAtLift=held(start), returnTick=None)
        gestures.append(gesture)
        if k + 1 == len(edges):
            gesture.update(minimum=min(v for _, v in pedal[i:]), strict=False, exclusions=["noReturn"])
            continue
        j = edges[k+1]
        stop, depth = pedal[j]
        gap = (stop - start) * tick_seconds
        short = 0 < gap <= .250
        previous = pedal[edges[k-1] if k else 0][0]
        releases = []
        for on, off, pitch, velocity, released in notes:
            if (start - off) * tick_seconds > .500 or off > stop:
                continue
            releases.append(dict(pitch=pitch, onsetTick=on, releaseTick=off, velocity=velocity,
                                 releaseVelocity=released, priorSustained=previous < off < start,
                                 restruckThroughReturn=any(off <= t <= stop and n == pitch and t > on
                                                           for t, _, n, _, _ in notes)))
        rows = levels(audio, rate, time(start), time(stop), radius)
        left, right = time(start) - .100 - radius, time(stop) + .100 + radius

        def inside(tick):
            return left <= time(tick) <= right

        key_edges = [dict(tick=t, pitch=n, edge=kind) for on, off, n, _, _ in notes
                     for t, kind in [(on, "on"), (off, "off")] if inside(t)]
        soft_changes = [t for t in soft if inside(t)]
        other = [pedal[m][0] for m in edges if m not in (i, j) and inside(pedal[m][0])]
        flags = {
            "zeroGap": stop == start, "longGap": gap > .250,
            "noPriorSustainedRelease": not any(r["priorSustained"] for r in releases),
            "keysHeld": bool(gesture["heldAtLift"] or held(stop)), "keyEdges": bool(key_edges),
            "softChanges": bool(soft_changes), "otherCrossings": bool(other),
            "missingLevel": any(r["changeDb"] is None for r in rows),
        }
        gesture.update(returnIndex=j, returnTick=stop, cc64AtReturn=depth, returnWavSeconds=time(stop),
                       minimum=min(v for _, v in pedal[i:j]), gapSeconds=gap, short=short,
                       heldAtReturn=held(stop), releases=releases, levels=rows,
                       guardedIntervalSeconds=[left, right], keyEdges=key_edges,
                       softChangeTicks=soft_changes, otherCrossingTicks=other,
                       strict=not any(flags.values()), exclusions=[name for name, flag in flags.items() if flag])
    summary = {}
    for name, subset in [("all", gestures), ("short", [g for g in gestures if g.get("short")]),
                         ("strict", [g for g in gestures if g["strict"]])]:
        complete = [g for g in subset if g.get("levels") and all(r["changeDb"] is not None for r in g["levels"])]
        summary[name] = dict(count=len(subset), completeLevels=len(complete),
                             medianChangesDb=[median(g["levels"][idx]["changeDb"] for g in complete)
                                              for idx in range(3)] if complete else None,
                             exclusions=dict(Counter(flag for g in subset for flag in g["exclusions"])))
    return dict(threshold=threshold, crossings=len(edges), gestures=gestures, summary=summary)


def require_role(roles):
    for name in ("events", "recording", "original-midi", "onset-anchors"):
        asset = f"{vienna.SOURCE}:{name}"
        if roles[ROLE].count(asset) != 1 or any(asset in roles[r] for r in ("calibration", "developmentValidation")):
            raise ValueError(f"expected cross-piano validation source for {asset}")


def measure(raw):
    data = vienna.ROOT / "data/acoustic"
    require_role(json.loads((data/"development-splits.json").read_bytes())["roles"])
    source = next(s for s in json.loads((data/"registry.json").read_bytes())["sources"] if s["id"] == vienna.SOURCE)
    if not source["permittedUse"]["researchEvaluation"]:
        raise ValueError("research evaluation is not permitted")
    base = vienna.measure(raw)
    paths = vienna.verified_paths(raw, source)
    _, tick_seconds, keys, controls = vienna.original_events(paths["original-midi"])
    audio, rate = sf.read(paths["recording"], always_2d=True)
    midi, clock = base["originalMidi"], base["clock"]
    anchor = midi["firstNoteTick"]
    scale = 1 + clock["driftSecondsPerSecond"]
    origin = clock["offsetSeconds"] + scale * (midi["matchAnchorTick"] * base["secondsPerTick"] - anchor * tick_seconds)
    step = tick_seconds * scale
    radius = midi["wavAlignmentSensitivitySeconds"]
    return dict(schemaVersion=1, source=base["source"], role=ROLE, attribution=base["attribution"],
                sourceUrls=base["sourceUrls"], tools=base["tools"], clock=clock, rateHz=rate,
                scripts={name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
                         for name in ("vienna.py", "vienna_repedal.py")},
                firstNoteTick=anchor, secondsPerTick=tick_seconds, wavOriginSeconds=origin, wavSecondsPerTick=step,
                shiftsSeconds=[-radius, 0., radius], loggedSustainEvents=len(controls[64]),
                criteria=dict(shortMaximumSeconds=.250, priorReleaseSeconds=.500,
                              beforeLiftSeconds=[-.100, -.050], afterReturnSeconds=[.050, .100],
                              sustained="Key released strictly inside the preceding uninterrupted high interval.",
                              strict="Short with a sustained release, empty at both edges, no key edges, CC67 changes "
                                     "or extra CC64 crossings in the guarded interval and three level differences."),
                uncertainty="Window sensitivity from the two-clock Vienna alignment and MIDI edition residual. "
                            "One performance with no matched omission. CC64 does not measure damper travel. "
                            "Changes in the stereo mixture cannot demonstrate a catch or identify isolated resonance.",
                groups=[inspect(keys, controls, t, anchor, tick_seconds, origin, step, radius, audio, rate)
                        for t in THRESHOLDS])


def markdown(report):
    lines = ["# Sustain returns in the Vienna performance", "", report["attribution"], "",
             "Each row counts downward CC64 crossings. A short return follows within 250 ms. "
             "Thresholds describe the same performance and their counts overlap.", "",
             "| CC64 threshold | Set | Lifts | Complete levels | Median after − before (dB), early / center / late |",
             "| ---: | --- | ---: | ---: | --- |"]
    for group in report["groups"]:
        for name, row in group["summary"].items():
            medians = row["medianChangesDb"]
            text = "unavailable" if medians is None else " / ".join(f"{v:+.3f}" for v in medians)
            lines.append(f"| {group['threshold']} | {name} | {row['count']} | {row['completeLevels']} | {text} |")
    lines.extend(["", "Strict subset requirements", "", report["criteria"]["strict"], "",
                  f"Window shifts are ±{report['shiftsSeconds'][2]*1000:.3f} ms. "
                  "Only complete triplets contribute to a median. The JSON retains partial observations, "
                  "key edges, released notes, overlapping exclusions and unreturned lifts.", "",
                  report["uncertainty"], "", "Run `python -m tools.acoustics.vienna_repedal` after registry ingestion.", ""])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=vienna.ROOT/"work/acoustic-data/raw"/vienna.SOURCE)
    parser.add_argument("--output", type=Path, default=vienna.ROOT/"work/acoustic-analysis/reference-vienna-repedal.json")
    args = parser.parse_args()
    if args.output.suffix != ".json":
        parser.error("expected a .json output path")
    result = measure(args.raw)
    def portable(path):
        path = path.resolve()
        return path.relative_to(vienna.ROOT).as_posix() if path.is_relative_to(vienna.ROOT) else str(path)

    result["reproduceCommand"] = ["python", "-m", "tools.acoustics.vienna_repedal",
                                  "--raw", portable(args.raw), "--output", portable(args.output)]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes((json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False)+"\n").encode())
    args.output.with_suffix(".md").write_bytes(markdown(result).encode())


if __name__ == "__main__":
    main()
