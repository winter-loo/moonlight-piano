"""Measure synchronous bass, middle and treble key impact, bridge acceleration and binaural pressure."""
import argparse
import hashlib
import io
import json
from pathlib import Path

import numpy as np
import scipy

from .comparison import compare_microphones, cross_spectrum_features
from .disklavier import ROOT, verified_source
from .zip_member import read_member

SOURCE = "plath-concert-grand-c4"
REGISTER_SOURCE = "plath-concert-grand-registers"
MIDI_NOTES = {"c2": 36, "c4": 60, "c6": 84}
RATE = 50_000
TAKES = ("0000", "0001", "0002")
WINDOWS = {"background": (-0.27, -0.15), "early": (0.10, 0.25), "late": (1.80, 2.00)}
EAR_WINDOWS = {"early": (0.10, 0.35), "late": (1.75, 2.00)}
EAR_SHIFT_FRAMES = (-1250, 0, 1250)
EAR_LAG_LIMIT = .002
COLUMNS = "Time [s];Kistler 9722A500 [N];PCB 352C23 [m/s^2];HSU 3.2 left [Pa];HSU 3.2 right [Pa]"


def read_take(take, paths, note="c4"):
    if note in MIDI_NOTES:
        midi = MIDI_NOTES[note]
    elif note.startswith("n") and note[1:].isdigit() and 21 <= int(note[1:]) <= 108:
        midi = int(note[1:])
    else:
        raise ValueError("unknown measurement key")
    key = midi - 20
    stem = f"D1_PROD07_{key:02d}__0000_M{take}"
    header = read_member(paths[f"{note}-{take}-txt"], stem+".txt", 8192).decode("utf8")
    if any(value not in header for value in ("50.0 kHz", "262144 [4 channels each]", "286.72 ms",
                                              "Kistler 9722A500", "PCB 352C23", "HSU 3.2 left", "HSU 3.2 right")):
        raise ValueError("inconsistent instrument header")
    csv = io.BytesIO(read_member(paths[f"{note}-{take}-csv"], stem+".csv", 20_000_000))
    if csv.readline().decode("ascii").strip() != COLUMNS:
        raise ValueError("unrecognized measurement channels or units")
    data = np.loadtxt(csv, delimiter=";")
    expected = (np.arange(262144) - 14336) / RATE
    if (data.shape != (262144, 5) or not np.isfinite(data).all()
            or not np.allclose(data[:, 0], expected, rtol=0, atol=1e-9)):
        raise ValueError("inconsistent samples or time grid")
    return data


def measure_take(take, paths, note="c4"):
    data = read_take(take, paths, note)
    times = data[:, 0]
    means = {}
    for name, (start, stop) in WINDOWS.items():
        values = data[(times >= start) & (times < stop), 2:]
        means[name] = np.mean(values**2, axis=0)
    changes = 10*np.log10(means["late"]/means["early"])
    ears = {}
    for name, (start, stop) in EAR_WINDOWS.items():
        first, last = np.searchsorted(times, [start, stop])
        ears[name] = []
        for shift in EAR_SHIFT_FRAMES:
            bridge, left, right = data[first+shift:last+shift, 2:5].T
            comparison = compare_microphones(left, right, RATE, synchronized=True,
                                             max_delay_seconds=EAR_LAG_LIMIT)
            structural = {ear: cross_spectrum_features(bridge, pressure, RATE)
                          for ear, pressure in (("left", left), ("right", right))}
            ears[name].append(dict(shiftFrames=shift, **comparison, bridgeToPressure=structural))
    impulse_window = (times >= -.030) & (times < .030)
    peak = np.argmax(np.abs(data[impulse_window, 1]))
    return dict(take=take, timebaseHz=RATE, frames=len(times),
                peakAbsoluteKeyImpactN=float(abs(data[impulse_window, 1][peak])),
                keyImpactPeakTimeSeconds=float(times[impulse_window][peak]),
                rmsByWindow={k: np.sqrt(v).tolist() for k, v in means.items()},
                lateMinusEarlyDb=changes.tolist(), earComparisons=ears)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--note", choices=MIDI_NOTES, default="c4")
    parser.add_argument("--raw", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    source_id = SOURCE if args.note == "c4" else REGISTER_SOURCE
    raw = args.raw or ROOT/"work/acoustic-data/raw"/source_id
    output = args.output or ROOT/f"work/acoustic-analysis/reference-plath-{args.note}.json"
    selection = {"license"} | {f"{args.note}-{take}-{ext}" for take in TAKES for ext in ("txt", "csv")}
    source, assets, paths = verified_source(raw, source_id, selection)
    report = dict(source=source_id, attribution=source["license"]["attribution"],
                  deposit=source["origin"]["canonicalUrl"], role="calibration", midiNote=MIDI_NOTES[args.note],
                  timeOrigin="source acquisition trigger", rmsChannels=["bridge m/s^2", "left Pa", "right Pa"],
                  rmsWindowsSeconds=WINDOWS, peakKeyImpactWindowSeconds=[-.030, .030],
                  earComparison=dict(reference="HSU 3.2 left Pa", observation="HSU 3.2 right Pa",
                      windowsSeconds=EAR_WINDOWS, shiftsFrames=EAR_SHIFT_FRAMES,
                      maxLagSeconds=EAR_LAG_LIMIT, positiveLag="right follows left",
                      bridgeToPressureGainReference="1 Pa per (m/s^2) at the bridge sensor",
                      acquisition="pressure channels in the same four-channel instrument record",
                      limitation="the lag aligns waveforms and cannot independently identify a propagation time",
                      numpyVersion=np.__version__, scipyVersion=scipy.__version__,
                      estimatorSha256=hashlib.sha256(Path(__file__).with_name("comparison.py").read_bytes()).hexdigest()),
                  inputSha256={k:a["integrity"]["sha256"] for k,a in assets.items()},
                  scriptSha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  rows=[measure_take(take, paths, args.note) for take in TAKES])
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, allow_nan=False)+"\n", encoding="utf8")


if __name__ == "__main__":
    main()
