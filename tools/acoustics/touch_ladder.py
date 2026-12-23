"""Measure the registered C2, C4 and C6 touch sequence at one fixed gain."""

import argparse
import json
from pathlib import Path

import numpy as np
from scipy.signal import resample_poly
import soundfile as sf

from .attack_trial import SHIFTS_MS, db, energy, spectrum
from .listening_gain import file_hash, measure_anchor
from .listening_midi import DEFAULT_OUTPUT
from .listening_replay import translate


NOTES = (36, 60, 84)
VELOCITIES = (8, 16, 32, 48, 64, 80, 96, 112, 127)
RATE = 48000


def events():
    strikes = []
    for row in translate("touch.mid", RATE).splitlines():
        if row.startswith("#"):
            continue
        frame, kind, note, value = row.split(",")
        if kind == "note_on":
            strikes.append((int(frame), int(note), round(127*float(value))))
    if [(n, v) for _, n, v in strikes] != [(n, v) for n in NOTES for v in VELOCITIES]:
        raise ValueError("incompatible touch ladder")
    return strikes


def strike(x, frame, note, velocity, shift_ms):
    start = frame + 48*shift_ms
    if start < 0 or start + 12000 > len(x):
        raise ValueError("incomplete touch window")
    attack = x[start:start+2400]
    body = x[start+4800:start+12000]
    return dict(midiNote=note, velocity=velocity, frame=frame,
                attackDbfs=float(db(energy(attack))), bodyDbfs=float(db(energy(body))),
                attackCentroidHz=spectrum(attack, RATE, note)["centroidHz"])


def measure(anchor, touch):
    catalog = json.loads((DEFAULT_OUTPUT / "manifest.json").read_bytes())
    entries = {r["file"]: r for r in catalog["files"]}
    for name, path in (("gain-anchor.mid", anchor), ("touch.mid", touch)):
        info = sf.info(path)
        if (info.samplerate, info.channels, info.frames) != (RATE, 2, 48*entries[name]["durationMs"]):
            raise ValueError("recording does not match the paired stereo protocol")
    calibration = measure_anchor(anchor, -32)
    audio = sf.read(touch, always_2d=True)[0] * calibration["gainLinear"]
    if not np.isfinite(audio).all():
        raise ValueError("nonfinite touch recording")
    peak = float(abs(resample_poly(audio, 4, 1, axis=0)).max())
    onsets = events()
    readings = []
    for shift in SHIFTS_MS:
        rows = [strike(audio, *event, shift) for event in onsets]
        spacing = {}
        for note in NOTES:
            levels = [r["bodyDbfs"] for r in rows if r["midiNote"] == note]
            spacing[str(note)] = dict(minStepDb=float(np.min(np.diff(levels))),
                                      from32To48Db=levels[3]-levels[2])
        readings.append(dict(shiftMs=shift, rows=rows, spacing=spacing))
    return dict(rateHz=RATE, manifestSha256=file_hash(DEFAULT_OUTPUT / "manifest.json"),
                anchor=calibration, touchSha256=file_hash(touch), peak4x=peak,
                attackMs=[0, 50], bodyMs=[100, 250], readings=readings)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--anchor", required=True, type=Path)
    parser.add_argument("--touch", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    report = measure(args.anchor, args.touch)
    with args.output.open("x", encoding="utf8", newline="\n") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write("\n")
    if report["peak4x"] >= 1:
        raise SystemExit("touch sequence reaches full scale")
