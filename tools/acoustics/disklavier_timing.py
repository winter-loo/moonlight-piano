"""Compare an anticipatory, synchronous and delayed sustain command on the same note."""
import argparse
import hashlib
from importlib.metadata import version
from io import BytesIO
from itertools import product
import json
import math
from pathlib import Path
import platform
from statistics import median

import mido
import numpy as np
import soundfile as sf

from .disklavier import (DEPTHS, RATE, ROOT, SHIFTS, SOURCE, WINDOWS, attack_time,
                         payload_offset, verified_source)
from .disklavier_scale import NOTES, VELOCITIES, onset_landmarks


CLOCK = .500
OFFSETS = (-.5, 0., .5)
WET_DEPTHS = DEPTHS[1:]
FRAME_BYTES = 6
MASTER_MD5 = "1bf4be47db45ff2ba56aaa0c6bf8e0c8"
MASTER_SHA256 = "379348e5681db0c5bab95264cdef85b724200afa7dd634109565cf8454d81695"
MIDI_MD5 = "b7d632a66e1eeeccfcb416b2f877b1b9"


def parse_events(events):
    """Group a key and a pedal by their shared lift, including the key-first cases."""
    active = pedal = release = None
    time = 0.
    result, seen = [], set()
    for event in events:
        time += event.time
        if event.type == "end_of_track":
            continue
        if event.channel != 0:
            raise ValueError("unexpected MIDI channel")
        if event.type == "note_on":
            if active or event.velocity not in VELOCITIES or event.note not in NOTES:
                raise ValueError("unexpected or overlapping strike")
            if pedal and pedal[0] >= time:
                raise ValueError("synchronous pedal must follow the note at the same tick")
            active = (time, event.note, event.velocity)
        elif event.type == "note_off":
            if (not active or release or not pedal or event.note != active[1]
                    or event.velocity != 85 or time != active[0]+1):
                raise ValueError("inconsistent key release")
            release = time
        elif event.type == "control_change" and event.control == 64:
            if event.value:
                if pedal or event.value not in WET_DEPTHS:
                    raise ValueError("unexpected sustain command")
                pedal = (time, event.value)
            elif not active and not pedal:
                # A redundant pedal-up resets the beginning of each anticipatory sweep.
                continue
            else:
                if not (active and pedal and release) or time != active[0]+2:
                    raise ValueError("missing or mistimed pedal lift")
                on, note, velocity = active
                down, depth = pedal
                offset = down-on
                key = (note, velocity, depth, offset)
                if offset not in OFFSETS or key in seen:
                    raise ValueError("unexpected or duplicate timing condition")
                result.append(dict(midiNote=note, velocity=velocity, cc64=depth,
                                   pedalOffsetSeconds=offset, releaseVelocity=85,
                                   keyOnSeconds=on, keyOffSeconds=release,
                                   pedalDownSeconds=down, pedalUpSeconds=time))
                seen.add(key)
                active = pedal = release = None
        else:
            raise ValueError("unexpected MIDI event")
    if active or pedal:
        raise ValueError("unfinished gesture")
    return result


class Segments:
    """Read adjacent registered byte ranges without making a second copy of the recording."""

    def __init__(self, parts, size):
        self.parts = parts
        self.size = size
        end = 0
        for start, length, path in parts:
            if start != end or length <= 0 or path.stat().st_size != length:
                raise ValueError("gap, overlap or truncated segment")
            end += length
        if end != size:
            raise ValueError("incomplete AIFF master")

    def verify(self, expected_md5, expected_sha256):
        md5, sha = hashlib.md5(), hashlib.sha256()
        for _, _, path in self.parts:
            with path.open("rb") as stream:
                while block := stream.read(1024**2):
                    md5.update(block)
                    sha.update(block)
        if md5.hexdigest() != expected_md5 or sha.hexdigest() != expected_sha256:
            raise ValueError("assembled recording differs from the Zenodo deposit")

    def read(self, offset, length):
        if offset < 0 or length < 0 or offset+length > self.size:
            raise ValueError("read outside the master")
        data = bytearray()
        for start, size, path in self.parts:
            lo, hi = max(offset, start), min(offset+length, start+size)
            if lo < hi:
                with path.open("rb") as stream:
                    stream.seek(lo-start)
                    data.extend(stream.read(hi-lo))
        if len(data) != length:
            raise ValueError("incomplete read")
        return data


def clock_levels(audio, origin):
    result = {}
    for name, (start, end) in WINDOWS.items():
        triplet = []
        for shift in SHIFTS:
            lo, hi = (origin + round((t + shift) * RATE) for t in (start, end))
            power = np.mean(audio[lo:hi]**2) if 0 <= lo < hi <= len(audio) else None
            triplet.append(10 * math.log10(power) if power and power > 0 and math.isfinite(power) else None)
        result[name] = triplet
    return result


def inspect_attack(audio, on):
    landmarks = onset_landmarks(audio, on)
    flags = []
    if any(row["frame"] is None for row in landmarks):
        flags.append("missingSustained")
    central = landmarks[1]["frame"]
    offset = (central-on)/RATE if central is not None else None
    if offset is not None and abs(offset-CLOCK) > .050:
        flags.append("sustainedOffClock")
    try:
        strongest = (attack_time(audio, on/RATE)-on)/RATE
    except ValueError:
        strongest = None
        flags.append("missingStrongest")
    return dict(flags=flags, sustainedMinusMidiSeconds=offset, strongestMinusMidiSeconds=strongest,
                sustainedResidualSeconds=offset-CLOCK if offset is not None else None,
                strongestResidualSeconds=strongest-CLOCK if strongest is not None else None,
                detectorReadings=landmarks)


def contrast(current, reference):
    def subtract(x, y):
        return [a-b if a is not None and b is not None else None for a, b in zip(x, y, strict=True)]
    early = subtract(current["early"], reference["early"])
    result = {}
    for name in current:
        raw = subtract(current[name], reference[name])
        result[name] = dict(rawDb=raw, relativeDb=subtract(raw, early))
    return result


def summarize(rows, window, metric):
    values = [r["changes"][window][metric] for r in rows]
    central = [(m[1], r["midiNote"], r["velocity"]) for m, r in zip(values, rows) if m[1] is not None]
    complete = [v for v in values if None not in v]

    def extreme(op):
        if central:
            db, note, velocity = op(central)
            return dict(db=db, midiNote=note, velocity=velocity)

    return dict(expected=len(rows), flagged=sum(bool(r["flags"]) for r in rows),
                centralCount=len(central), centralMedianDb=median(x[0] for x in central) if central else None,
                minimum=extreme(min), maximum=extreme(max),
                availableByShift=[sum(x[j] is not None for x in values) for j in range(len(SHIFTS))],
                completeTriplets=len(complete), signChanges=sum(min(x)<0<max(x) for x in complete),
                largestSpanDb=max((max(x)-min(x) for x in complete), default=None))


def verified_recording(raw):
    existing = {f"n{n}-v96-cc{depth}" for n, depth in product((36, 60, 96), WET_DEPTHS)}
    names = [f"wet-segment-{i:02d}" for i in range(18)]
    required = existing | {"license", "wet-events", "wet-header"} | set(names)
    source, assets, paths = verified_source(raw, SOURCE, required)
    header = assets["wet-header"]
    size = header["byteRange"]["totalBytes"]
    url = header["url"].partition("?")[0]
    parts = []
    for name in names:
        asset = assets[name]
        start = asset["byteRange"]["start"]
        end = start + asset["expectedBytes"] - 1
        if (asset["role"] != "calibration" or asset["byteRange"]["totalBytes"] != size
                or asset["url"] != f"{url}?bytes={start}-{end}"):
            raise ValueError("unexpected wet master range")
        parts.append((start, asset["expectedBytes"], paths[name]))
    master = Segments(parts, size)
    master.verify(MASTER_MD5, MASTER_SHA256)
    if hashlib.md5(paths["wet-events"].read_bytes()).hexdigest() != MIDI_MD5:
        raise ValueError("MIDI differs from the Zenodo deposit")
    for name in sorted(existing | {"wet-header"}):
        asset = assets[name]
        extent = asset["byteRange"]
        data = master.read(extent["start"], asset["expectedBytes"])
        if (extent["totalBytes"] != size or asset["url"].partition("?")[0] != url
                or hashlib.sha256(data).hexdigest() != asset["integrity"]["sha256"]):
            raise ValueError(f"earlier range disagrees with the master for {name}")
    offset = payload_offset(paths["wet-header"].read_bytes(), size)
    strikes = parse_events(mido.MidiFile(paths["wet-events"]))
    metadata = dict(source=SOURCE, sourceUrl=source["origin"]["canonicalUrl"],
                    attribution=source["license"]["attribution"], role="calibration",
                    midiMd5=MIDI_MD5,
                    master=dict(url=url, bytes=size, md5=MASTER_MD5, sha256=MASTER_SHA256,
                                matchedEarlierClips=sorted(existing)),
                    inputSha256={name: asset["integrity"]["sha256"] for name, asset in assets.items()})
    return master, offset, strikes, metadata


def measure_strike(master, offset, event):
    start = round((event["keyOnSeconds"]-1) * RATE)
    data = master.read(offset + start * FRAME_BYTES, 4 * RATE * FRAME_BYTES)
    audio, rate = sf.read(BytesIO(data), format="RAW", endian="BIG", subtype="PCM_24",
                          samplerate=RATE, channels=2, always_2d=True)
    if rate != RATE or audio.shape != (4*RATE, 2) or not np.isfinite(audio).all():
        raise ValueError("invalid isolated-note excerpt")
    attack = inspect_attack(audio, RATE)
    for landmark in attack["detectorReadings"]:
        if landmark["frame"] is not None:
            landmark["frame"] += start
    return dict(**event, attack=attack, startFrame=start,
                correctedDbfs=clock_levels(audio, RATE+round(CLOCK*RATE)),
                rawMidiDbfs=clock_levels(audio, RATE))


def compare(strikes):
    keys = ("midiNote", "velocity", "cc64", "pedalOffsetSeconds")
    index = {tuple(r[k] for k in keys): r for r in strikes}
    if len(index) != len(strikes) or set(index) != set(product(NOTES, VELOCITIES, WET_DEPTHS, OFFSETS)):
        raise ValueError("expected one isolated performance per pitch, velocity, depth and timing")
    pairs, summaries = [], []
    for depth, offset in product(WET_DEPTHS, OFFSETS[1:]):
        group = []
        for note, velocity in product(NOTES, VELOCITIES):
            reference = index[note, velocity, depth, OFFSETS[0]]
            selected = index[note, velocity, depth, offset]
            flags = [f"{name}.{f}" for name, arm in (("reference", reference), ("selected", selected))
                     for f in arm["attack"]["flags"]]
            group.append(dict(midiNote=note, velocity=velocity, cc64=depth, pedalOffsetSeconds=offset,
                              flags=flags, changes=contrast(selected["correctedDbfs"], reference["correctedDbfs"])))
        pairs.extend(group)
        for window in WINDOWS:
            summaries.append(dict(cc64=depth, pedalOffsetSeconds=offset, window=window,
                                  raw=summarize(group, window, "rawDb"),
                                  relative=summarize(group, window, "relativeDb")))
    return pairs, summaries


def measure(raw):
    master, offset, events, metadata = verified_recording(raw)
    strikes = [measure_strike(master, offset, event) for event in events]
    pairs, summaries = compare(strikes)
    scripts = ("disklavier_timing.py", "disklavier.py", "disklavier_scale.py", "disklavier_dynamics.py")
    return dict(**metadata, nativeRateHz=RATE, shiftsSeconds=SHIFTS, midiOriginCorrectionSeconds=CLOCK,
                windowsSeconds=WINDOWS, referencePedalOffsetSeconds=OFFSETS[0],
                tools=dict(python=platform.python_version(), numpy=np.__version__, soundfile=sf.__version__,
                           libsndfile=sf.__libsndfile_version__, mido=version("mido")),
                analysisSha256={name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
                                for name in scripts},
                method="Measure stereo mean power around MIDI key down plus one fixed 500 ms correction. "
                       "Subtract the anticipatory condition. Relative change also subtracts the early contrast. "
                       "Raw MIDI levels omit the clock correction. No detector is used for realignment.",
                detector="First of three consecutive 5 ms blocks in the original MIDI search interval "
                         "[-250, 1000] ms. The central threshold uses +12 dB over background and −40 dB "
                         "from peak. Flag missing detections and central offsets beyond ±50 ms. "
                         "Strongest rise is the earlier independent 5 ms block estimator.",
                uncertainty="One take per condition. The three shifts describe timing sensitivity. "
                            "Commands do not establish physical pedal travel, hammer speed, isolated "
                            "sympathetic transfer or repedal behavior.",
                strikes=strikes, pairs=pairs, summaries=summaries)


def markdown(report):
    flagged = [r for r in report["strikes"] if r["attack"]["flags"]]
    lines = ["# Sustain timing on isolated Disklavier notes", "", report["attribution"], "",
             f'The {len(report["strikes"])} strikes give {len(report["pairs"])} matched contrasts. '
             f'{len(flagged)} strikes carry a timing flag and remain in the comparison.', "",
             report["method"], "", "The table reports medians at the central window. The span is the largest "
             "within-pair difference over the three shifts. A dash marks an unavailable reading.", "",
             "| CC64 | Command offset, s | Window | Pairs | Raw, dB | Relative, dB | Relative span, dB |",
             "| ---: | ---: | --- | ---: | ---: | ---: | ---: |"]

    def show(value):
        return f"{value:.3f}" if value is not None else "—"

    for row in report["summaries"]:
        relative, raw = row["relative"], row["raw"]
        lines.append(f'| {row["cc64"]} | {row["pedalOffsetSeconds"]:+.1f} | {row["window"]} | '
                     f'{relative["centralCount"]}/{relative["expected"]} | {show(raw["centralMedianDb"])} | '
                     f'{show(relative["centralMedianDb"])} | {show(relative["largestSpanDb"])} |')
    lines.extend(["", report["uncertainty"], "", f'[Original deposit]({report["sourceUrl"]})', ""])
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=ROOT / "work/acoustic-data/raw" / SOURCE)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "work/acoustic-analysis")
    args = parser.parse_args()
    result = measure(args.raw)
    result["command"] = ["python", "-m", "tools.acoustics.disklavier_timing", "--raw", str(args.raw),
                         "--output-dir", str(args.output_dir)]
    args.output_dir.mkdir(parents=True, exist_ok=True)
    output = args.output_dir / "reference-disklavier-timing"
    output.with_suffix(".json").write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf8")
    output.with_suffix(".md").write_text(markdown(result), encoding="utf8")
