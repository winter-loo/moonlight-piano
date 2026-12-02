"""Measure the production octave at two device rates against its authored tuning and 4x renders."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys

import numpy as np
import scipy
from scipy.signal import resample_poly

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.acoustics.analysis import AnalysisConfig, analyze_note

MODEL = ROOT / "fixtures/physical-octave/middle-octave.mlpiano"


def rms(x):
    return float(np.sqrt(np.mean(np.square(x))))


def pcm(path, frames):
    x = np.fromfile(path, dtype="<f4").astype(np.float64)
    if len(x) != frames or not np.all(np.isfinite(x)):
        raise ValueError(f"Unexpected PCM length or sample at {path}")
    return x


def velocity_ladder(path, rate):
    note_frames = rate // 2
    ladder = pcm(path, 127 * note_frames).reshape(127, note_frames)
    levels = 10 * np.log10(np.mean(ladder**2, axis=1))
    # Same Hann window and magnitude-weighted centroid as the single-C4 review.
    held = ladder[:, round(.02*rate):round(.4*rate)]
    frequency = np.fft.rfftfreq(65536, 1/rate)
    centroids = []
    for row in held:
        spectrum = np.abs(np.fft.rfft(row * np.hanning(len(row)), 65536))
        centroids.append(float(np.dot(frequency, spectrum) / np.sum(spectrum)))
    change_db = np.abs(np.diff(levels))
    change_color = np.abs(np.diff(centroids)) / centroids[:-1]
    return {
        "rmsDbfsMidi1Through127": levels.tolist(), "centroidHzMidi1Through127": centroids,
        "maxAdjacentRmsDb": float(max(change_db)), "maxAdjacentCentroidFraction": float(max(change_color)),
        "rmsMonotone": bool(np.all(np.diff(levels)>0)),
        "aboveRmsLimitMidiPairs": [[i+1, i+2] for i in range(126) if change_db[i] > .5],
        "aboveCentroidLimitMidiPairs": [[i+1, i+2] for i in range(126) if change_color[i] > .03],
    }


def convergence(held, high, rate):
    # Both outputs are end-of-step samples. Include t=0 before antialias filtering and decimation.
    limit = round(.4 * rate)
    down = resample_poly(np.r_[0.0, high], 1, 4, window=("kaiser", 8.6))[1:limit+1]
    direct = held[:limit]
    # Taper only the end to retain the attack while avoiding a truncated-tail spectral edge.
    segment = high[:4*limit].copy()
    fade = max(2, len(segment)//10)
    segment[-fade:] *= .5+.5*np.cos(np.linspace(0, math.pi, fade))
    power = np.abs(np.fft.rfft(segment))**2
    frequency = np.fft.rfftfreq(len(segment), 1/(4*rate))
    return {"referenceRateHz": 4*rate, "unscaledCommonBandRelativeRmsDifference": rms(direct-down)/rms(down),
            "referenceEnergyFractionAboveDeviceNyquist": float(np.sum(power[frequency >= rate/2])/np.sum(power)),
            "filter": "4:1 polyphase FIR Kaiser beta 8.6", "comparisonSeconds": .4}


def analyze(root):
    rows = [line.split("=",1)[1].split(",") for line in MODEL.read_text().splitlines() if line.startswith("string=")]
    report = {"modelSha256": hashlib.sha256(MODEL.read_bytes()).hexdigest(),
              "numpy": np.__version__, "scipy": scipy.__version__, "seed": 17, "rates": {},
              "limits": {"fundamentalCents": 1, "adjacentVelocityRmsDb": .5, "adjacentVelocityCentroidFraction": .03},
              "scope": "Synthetic isolated strikes. The 4x residual includes integration and sampling differences. It is not an alias-only error estimate. RMS is unweighted; partials below the measurement floor remain unresolved."}
    for rate in (44100, 48000):
        keys = []
        previous_levels = None
        for values in rows:
            note, cents, stiffness = int(values[0]), float(values[1]), float(values[2])
            held = pcm(root/str(rate)/f"held-{note}.f32le", 2*rate)
            measured = analyze_note(held, rate, {"note":note, "midiVelocity":127},
                                    config=AnalysisConfig(max_partials=8, peak_floor_db=-80))
            target = 440*2**((note-69+cents/100)/12)
            measured_f0 = measured["fundamental"]["hz"]
            partials = []
            for i in range(1,9):
                expected = i*target*math.sqrt((1+stiffness*i*i)/(1+stiffness))
                observed = next((x for x in measured["partials"] if x["index"]==i), None)
                partials.append({"index":i, "expectedHz":expected, "observedHz":observed["hz"] if observed else None,
                                 "resolutionHz":observed["resolutionHz"] if observed else None})
            velocity = velocity_ladder(root/str(rate)/f"velocity-{note}.f32le", rate)
            levels = np.array(velocity["rmsDbfsMidi1Through127"])
            keys.append({"note":note, "targetHz":target, "measuredHz":measured_f0,
                         "centsError":1200*math.log2(measured_f0/target) if measured_f0 else None,
                         "partials":partials, "decay":measured["decay"], "velocity":velocity,
                         "maxSameVelocityDbDifferenceFromPreviousKey":float(max(abs(levels-previous_levels))) if previous_levels is not None else None,
                         "oversampling":convergence(held,pcm(root/str(4*rate)/f"held-{note}.f32le",2*rate),rate)})
            previous_levels = levels
        report["rates"][str(rate)] = keys
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT/"work/octave-review")
    parser.add_argument("--analyze-existing", action="store_true", help="Analyze a previously rendered complete corpus")
    args = parser.parse_args()
    root = args.output.resolve()
    if not args.analyze_existing:
        subprocess.run(["cargo","run","--release","-p","moonlight-dsp","--example","octave_review","--",str(root)],cwd=ROOT,check=True)
    report = analyze(root)
    path = root/"octave-review.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    fail = []
    for rate, keys in report["rates"].items():
        for key in keys:
            v = key["velocity"]
            if key["centsError"] is None or abs(key["centsError"]) > 1 or v["aboveRmsLimitMidiPairs"] or v["aboveCentroidLimitMidiPairs"] or not v["rmsMonotone"]:
                fail.append((rate,key["note"]))
    print(f"{path}: 26 note/rate cases, {len(fail)} outside tuning or velocity gates: {fail}")
    return int(bool(fail))


if __name__ == "__main__":
    raise SystemExit(main())
