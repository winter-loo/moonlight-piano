"""Measure free decay before key-off in six isolated upper-register Disklavier strikes."""
import argparse
import hashlib
import json
import platform
from importlib.metadata import version
from pathlib import Path

import numpy as np

from .disklavier import RATE, ROOT, SHIFTS, SOURCE, isolated_capture, selected_strikes, verified_source

NOTES = (84, 88, 92, 96, 100, 104)
WINDOWS = {"preroll": (-0.15, -0.03), "attack": (0.10, 0.25), "middle": (0.30, 0.45),
           "late": (0.54, 0.72), "oneSecond": (0.82, 0.97), "tail": (1.25, 1.40)}


def window_levels(samples, fundamental_hz):
    taper = np.hanning(len(samples))
    power = np.sum(np.abs(np.fft.rfft(samples*taper[:, None], axis=0))**2, axis=1)
    hz = np.fft.rfftfreq(len(samples), 1/RATE)
    band = (hz >= 0.96*fundamental_hz) & (hz <= 1.04*fundamental_hz)
    # The positive-frequency band excludes DC and Nyquist. Average the two channel powers.
    band_power = 2*power[band].sum() / (samples.size * np.dot(taper, taper))
    full_power = np.mean(samples**2)
    if min(band_power, full_power) <= 0:
        raise ValueError("unresolved level in the registered recording")
    return dict(rmsDbfs=float(10*np.log10(full_power)), fundamentalBandDbfs=float(10*np.log10(band_power)))


def measure(raw):
    required = {"license", "dry-header", "dry-events", *(f"n{n}-v96-cc0" for n in NOTES)}
    source, assets, paths = verified_source(raw, SOURCE, required)
    strikes = selected_strikes(paths["dry-events"], False, 96, NOTES)
    rows = []
    for note in NOTES:
        strike = strikes[(note, 0)]
        key = f"n{note}-v96-cc0"
        samples, onset, row = isolated_capture(strike, assets["dry-header"], assets[key], paths)
        fundamental = 440*2**((note-69)/12)
        row["bandCenterHz"] = fundamental
        row["windows"] = {}
        for name, (begin, end) in WINDOWS.items():
            readings = []
            for shift in SHIFTS:
                left, right = (onset+round((t+shift)*RATE) for t in (begin,end))
                if not 0 <= left < right <= len(samples):
                    raise ValueError("incomplete treble window")
                if row["observedAttackSeconds"] + end + shift >= strike["keyOffSeconds"]:
                    raise ValueError("treble measurement crosses the MIDI key-off")
                readings.append(window_levels(samples[left:right], fundamental))
            row["windows"][name] = readings
        rows.append(row)
    return dict(source=SOURCE, role="calibration", attribution=source["license"]["attribution"],
                deposit=source["origin"]["canonicalUrl"], nativeRateHz=RATE, shiftsSeconds=SHIFTS,
                windowsSecondsAfterObservedAttack=WINDOWS, bandRelativeToEqualTemperedFundamental=[0.96,1.04],
                strikes=rows, tools={k:version(k) for k in ("mido","numpy","soundfile")},
                python=platform.python_version(), inputSha256={k:a["integrity"]["sha256"] for k,a in assets.items()},
                analysisSha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest()
                                for p in (Path(__file__),Path(__file__).with_name("disklavier.py"))},
                limitations=["One dry strike per note on this instrument, with no calibrated physical hammer speed.",
                             "Measurements near the preroll level include background. The broad and fundamental-band levels retain it."])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=ROOT/"work/acoustic-data/raw"/SOURCE)
    parser.add_argument("--output", type=Path, default=ROOT/"work/acoustic-analysis/reference-disklavier-treble.json")
    args = parser.parse_args()
    report = measure(args.raw)
    report["command"] = ["python", "-m", "tools.acoustics.disklavier_treble", "--raw", str(args.raw),
                         "--output", str(args.output)]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False)+"\n", encoding="utf8")


if __name__ == "__main__":
    main()
