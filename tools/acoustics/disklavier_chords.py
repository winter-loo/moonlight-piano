"""Measure the reserved dry triads without admitting them to calibration."""
import argparse
from hashlib import sha256
from importlib.metadata import version
from itertools import product
import json
from pathlib import Path
import platform

import mido
import numpy as np
import soundfile as sf

from .disklavier import RATE, ROOT, verified_source
from .disklavier_scale import WINDOWS, held_windows, onset_landmarks


SOURCE = "qmul-disklavier-chords"
SHIFTS = (-.025, -.005, 0., .005, .025)
KINDS = {"major": (0, 4, 7), "minor": (0, 3, 7), "diminished": (0, 3, 6), "augmented": (0, 4, 8)}
GRID = tuple(product((96, 80, 49), range(24, 97, 12), KINDS))


def score_rows():
    for i, (velocity, root, kind) in enumerate(GRID):
        yield dict(index=i, root=root, kind=kind, notes=[root + n for n in KINDS[kind]], velocity=velocity,
                   releaseVelocities=[85, velocity, velocity], keyOnFrame=(2 + 6*i)*RATE, keyOffFrame=(4 + 6*i)*RATE)


def read_score(path):
    midi = mido.MidiFile(path)
    if midi.type != 1 or midi.ticks_per_beat != 480 or len(midi.tracks) != 1:
        raise ValueError("unexpected chord MIDI clock")
    events, tick = [], 0
    for m in midi.tracks[0]:
        tick += m.time
        if m.type == "end_of_track":
            continue
        if getattr(m, "channel", None) != 0:
            raise ValueError("unexpected chord tempo, channel or metadata")
        if m.type == "control_change":
            events.append((tick, m.type, m.control, m.value))
        elif m.type in ("note_on", "note_off"):
            events.append((tick, m.type, m.note, m.velocity))
        else:
            raise ValueError("unexpected event in dry chords")
    expected = [(1440, "control_change", 64, 0)]
    rows = list(score_rows())
    for row in rows:
        start = (2 + 6*row["index"])*960
        expected.extend((start, "note_on", n, row["velocity"]) for n in row["notes"])
        expected.extend((start+1920, "note_off", n, v)
                        for n, v in zip(row["notes"], row["releaseVelocities"], strict=True))
    if expected != events:
        raise ValueError("unexpected chord notes, timing, releases or pedal")
    return rows


def check_split(source, roles):
    if (source["id"] != SOURCE or source["status"] != "product-eligible"
            or not source["permittedUse"]["commercial"] or not source["permittedUse"]["researchEvaluation"]
            or source["license"]["evidenceAssetId"] != "license"):
        raise ValueError("expected the eligible research deposit")
    by_id = {a["id"]: a["role"] for a in source["assets"]}
    if by_id != {"license": "license-evidence", "chord-events": "development-validation",
                 "chord-master": "development-validation"}:
        raise ValueError("unexpected validation asset roles")
    for asset in ("chord-events", "chord-master"):
        name = f"{SOURCE}:{asset}"
        if (roles["developmentValidation"].count(name) != 1
                or any(name in roles[r] for r in ("calibration", "crossPianoValidation"))):
            raise ValueError("expected reserved development validation only")


def observe(audio, command, key_off, origin=0):
    if (command < RATE//4 or command + RATE > len(audio) or audio.shape[1:] != (2,)
            or not np.isfinite(audio).all()):
        raise ValueError("incomplete stereo attack search")
    readings = onset_landmarks(audio, command)
    for r in readings:
        onset = r["frame"]
        r["windows"] = held_windows(audio, onset, min(key_off, len(audio)+1), shifts=SHIFTS)
        if onset is not None:
            r["frame"] += origin
    center = readings[1]["frame"]
    return dict(detectorReadings=readings, timingFlag=center is None or abs(center-command-origin) > .050*RATE,
                complete=all(r["frame"] is not None and all(value is not None for window in r["windows"].values()
                                                            for value in window) for r in readings))


def measure(raw):
    directory = ROOT/"data/acoustic"
    registry = json.loads((directory/"registry.json").read_bytes())["sources"]
    source = next(s for s in registry if s["id"] == SOURCE)
    check_split(source, json.loads((directory/"development-splits.json").read_bytes())["roles"])
    source, assets, paths = verified_source(raw, SOURCE)
    rows = read_score(paths["chord-events"])
    with sf.SoundFile(paths["chord-master"]) as stream:
        if (stream.format, stream.subtype, stream.samplerate, stream.channels) != ("AIFF", "PCM_24", RATE, 2):
            raise ValueError("expected 44.1 kHz stereo PCM24 AIFF")
        for row in rows:
            start = row["keyOnFrame"] - RATE
            stream.seek(start)
            audio = stream.read(3*RATE, always_2d=True)
            row.update(observe(audio, RATE, row["keyOffFrame"] - start, start))
        frames = len(stream)
    return dict(schemaVersion=1, source=SOURCE, role="development-validation", rate=RATE, frames=frames,
                attribution=source["license"]["attribution"], url=source["origin"]["canonicalUrl"],
                inputSha256={k: a["integrity"]["sha256"] for k, a in assets.items()},
                shiftsSeconds=SHIFTS, windowsSeconds=WINDOWS, rows=rows,
                scripts={f: sha256(Path(__file__).with_name(f).read_bytes()).hexdigest() for f in
                         ("disklavier_chords.py", "disklavier_scale.py", "disklavier_dynamics.py", "disklavier.py")},
                tools=dict(python=platform.python_version(), numpy=np.__version__, soundfile=sf.__version__,
                           libsndfile=sf.__libsndfile_version__, mido=version("mido")),
                uncertainty="One performance per chord on the same Disklavier. Attack detector and time-shift "
                            "sensitivity only. Pitch-specific decay and between-take variation are unidentified.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=ROOT/"work/acoustic-data/raw"/SOURCE)
    parser.add_argument("--output", type=Path, default=ROOT/"work/acoustic-analysis/reference-dry-triads.json")
    args = parser.parse_args()
    data = measure(args.raw)
    data["command"] = ["python", "-m", "tools.acoustics.disklavier_chords",
                       "--raw", args.raw.as_posix(), "--output", args.output.as_posix()]
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_bytes((json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode())


if __name__ == "__main__":
    main()