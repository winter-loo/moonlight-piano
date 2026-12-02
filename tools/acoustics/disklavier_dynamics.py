"""Compare the dynamics of three isolated dry C4 strikes recorded on one stereo pair."""
import argparse
import hashlib
import json
import platform
from importlib.metadata import version
from pathlib import Path

import numpy as np

from .disklavier import RATE, ROOT, SOURCE, isolated_capture, selected_strikes, verified_source

VELOCITIES = (49, 80, 96)
WINDOWS = {"attackBody": (0.020, 0.100), "earlyHold": (0.100, 0.250)}
SHIFTS = (-0.005, 0.0, 0.005)


def window_features(samples, minimum_hz=100):
    rms_power = np.mean(samples**2)
    tapered = samples * np.hanning(len(samples))[:, None]
    powers = np.sum(np.abs(np.fft.rfft(tapered, axis=0))**2, axis=1)
    frequencies = np.fft.rfftfreq(len(samples), 1 / RATE)
    band = (frequencies >= minimum_hz) & (frequencies <= 10000)
    if rms_power <= 0 or np.sum(powers[band]) <= 0:
        raise ValueError("empty strike window")
    return dict(rmsDbfs=float(10*np.log10(rms_power)),
                centroidHz=float(np.average(frequencies[band], weights=powers[band])))


def measure(raw):
    required = {"license", "dry-header", "dry-events", *(f"n60-v{v}-cc0" for v in VELOCITIES)}
    source, assets, paths = verified_source(raw, SOURCE, required)
    rows = []
    for velocity in VELOCITIES:
        strike = selected_strikes(paths["dry-events"], False, velocity, (60,))[(60, 0)]
        samples, onset, row = isolated_capture(strike, assets["dry-header"], assets[f"n60-v{velocity}-cc0"], paths)
        row["windows"] = {}
        for window, (left, right) in WINDOWS.items():
            measurements = []
            for offset in SHIFTS:
                a, b = (onset + round((t + offset)*RATE) for t in (left, right))
                if not 0 <= a < b <= len(samples):
                    raise ValueError("incomplete dynamics window")
                measurements.append(window_features(samples[a:b]))
            row["windows"][window] = measurements
        rows.append(row)
    intervals = []
    for low, high in zip(rows, rows[1:]):
        for window in WINDOWS:
            for offset, a, b in zip(SHIFTS, low["windows"][window], high["windows"][window]):
                intervals.append(dict(low=low["velocity"], high=high["velocity"], window=window,
                                      offsetSeconds=offset, gainDb=b["rmsDbfs"]-a["rmsDbfs"],
                                      centroidRatio=b["centroidHz"]/a["centroidHz"]))
    return dict(source=SOURCE, deposit=source["origin"]["canonicalUrl"], attribution=source["license"]["attribution"],
                role="calibration", nativeRateHz=RATE, windowsSecondsAfterObservedAttack=WINDOWS,
                shiftsSeconds=SHIFTS, centroidBandHz=[100,10000], strikes=rows, intervals=intervals,
                analysis="Stereo mean-square level and symmetric Hann power centroid, summed channel powers, fixed source gain.",
                limitations=["One isolated strike at each commanded MIDI velocity on one piano.",
                             "Window offsets measure onset sensitivity. Hammer speed was not independently measured."],
                python=platform.python_version(), tools={k:version(k) for k in ("mido","numpy","soundfile")},
                analysisSha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest()
                                for p in (Path(__file__), Path(__file__).with_name("disklavier.py"))},
                inputSha256={k:a["integrity"]["sha256"] for k,a in assets.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=ROOT/"work/acoustic-data/raw"/SOURCE)
    parser.add_argument("--output", type=Path, default=ROOT/"work/acoustic-analysis/reference-disklavier-dynamics.json")
    args = parser.parse_args()
    report = measure(args.raw)
    report["command"] = ["python", "-m", "tools.acoustics.disklavier_dynamics", "--raw", str(args.raw),
                         "--output", str(args.output)]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False)+"\n", encoding="utf8")


if __name__ == "__main__":
    main()
