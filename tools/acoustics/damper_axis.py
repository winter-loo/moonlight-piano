"""Measure the freely decaying pressure after key or pedal release on a fresh engine."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import tempfile

import numpy as np
from scipy.signal import butter, sosfilt

from tools.acoustics import radiation_trial


FIXTURE = Path(__file__).resolve().parents[2] / "fixtures/physical-keyboard/damper_axis_trial.py"
RATE = 48_000
BLOCK = 128
TIMES_MS = (50, 120, 200, 300, 400, 550, 700, 900)


def score(pedal):
    notes = (48, 55, 64)
    events = (
        f"0,sustain,0,{int(pedal)}\n"
        + "".join(f"4800,note_on,{n},{82/127:.17g}\n" for n in notes)
        + "".join(f"28800,note_off,{n},{64/127:.17g}\n" for n in notes)
    )
    if pedal:
        events += "38400,sustain,0,0\n"
    return events, 800 if pedal else 600


def pressure(samples, release_ms):
    if samples.shape != (48 * (release_ms + 1100), 2) or not np.isfinite(samples).all():
        raise ValueError("expected one complete 48 kHz stereo take")
    x = sosfilt(butter(4, 18, fs=RATE, btype="highpass", output="sos"), samples, axis=0)

    def level(offset_ms, half_ms):
        center = (release_ms + offset_ms) * 48
        width = half_ms * 48
        power = np.mean(x[center-width:center+width] ** 2)
        if not np.isfinite(power) or power <= 0:
            raise ValueError("silence or invalid level in comparison window")
        return float(10 * np.log10(power))

    body = level(-80, 50)
    return {"bodyDbfs": body, "afterDb": [level(t, 20) - body for t in TIMES_MS]}


def compare(take):
    build = runpy.run_path(str(FIXTURE))["build"]
    models = {name: build(name == "trial") for name in ("control", "trial")}
    rows = []
    for pedal in (False, True):
        events, release = score(pedal)
        row = dict(pedal=pedal, releaseMs=release, events=events.splitlines())
        for name, data in models.items():
            x, digest = take(name, data, events, (release + 1100) / 1000)
            row[name] = dict(floatWavSha256=digest, **pressure(x, release))
        rows.append(row)
    return dict(sampleRate=RATE, blockSize=BLOCK, timesMs=TIMES_MS, rows=rows,
                modelSha256={k: sha256(raw).hexdigest() for k, raw in models.items()})


def measure(renderer, raw):
    with tempfile.TemporaryDirectory() as tmp:
        def take(name, data, events, seconds):
            model = Path(tmp) / (name + ".mlpiano")
            model.write_bytes(data)
            return radiation_trial.render(renderer, model, events, RATE, seconds, BLOCK)

        report = {"chord": compare(take)}
        if raw is not None:
            report["c4"] = {
                name: radiation_trial.measure(renderer, Path(tmp) / (name + ".mlpiano"), raw)
                for name in ("control", "trial")
            }
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--renderer", type=Path, required=True)
    parser.add_argument("--raw", type=Path, help="Include the existing authorized C4 calibration")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = measure(args.renderer, args.raw)
    with args.output.open("x", encoding="utf8", newline="\n") as handle:
        json.dump(result, handle, indent=2, allow_nan=False)
        handle.write("\n")
    if any(r["peak"] >= .98 for arm in result.get("c4", {}).values() for r in arm["trialBursts"]):
        raise SystemExit("burst headroom failed")
