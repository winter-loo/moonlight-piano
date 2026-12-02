"""Scan the full physical engine. A repeated run resumes validated captures for the same binary."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys

import numpy as np
from scipy.signal import resample_poly

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "fixtures/physical-keyboard/full-keyboard.mlpiano"


def rms(x):
    return float(np.sqrt(np.mean(x*x)))


def capture(probe, directory, rate, note, velocity):
    folder = directory / str(rate) / str(note) / str(velocity)
    wav = folder / "stereo.f32le"
    marker = folder / "verified.json"
    frames = rate // 5 if rate > 48000 else rate
    valid = False
    if marker.is_file() and wav.is_file() and (folder/"mechanics.json").is_file():
        hashes = json.loads(marker.read_text())
        valid = all(hashlib.sha256((folder/name).read_bytes()).hexdigest() == hashes.get(name)
                    for name in ("stereo.f32le", "mechanics.json"))
    if not valid:
        subprocess.run([str(probe), str(rate), str(note), str(velocity), str(folder)], check=True)
    x = np.fromfile(wav, dtype="<f4").astype(np.float64).reshape(-1, 2)
    if x.shape != (frames, 2) or not np.isfinite(x).all():
        raise ValueError(f"bad capture {folder}")
    mechanics = json.loads((folder/"mechanics.json").read_text())
    if not valid:
        hashes = {name: hashlib.sha256((folder/name).read_bytes()).hexdigest()
                  for name in ("stereo.f32le", "mechanics.json")}
        marker.write_text(json.dumps(hashes), encoding="ascii")
    return x, mechanics


def acoustic(x, rate, target):
    held = x[round(0.10*rate):round(0.70*rate)]
    nfft = 8*len(held)
    freq = np.fft.rfftfreq(nfft, 1/rate)
    power = np.sum(abs(np.fft.rfft(held*np.hanning(len(held))[:, None], nfft, axis=0))**2, axis=1)
    band = np.flatnonzero((freq >= target*0.94) & (freq <= target*1.06))
    k = int(band[np.argmax(power[band])])
    hz = None
    if k not in (band[0], band[-1]) and min(power[k-1:k+2]) > 0:
        a,b,c = np.log(power[k-1:k+2])
        if a-2*b+c != 0:
            hz = float((k+0.5*(a-c)/(a-2*b+c))*rate/nfft)
    def level(t0, t1):
        return rms(x[round(rate*t0):round(rate*t1)])
    initial, late, release = level(0.10,0.25), level(0.55,0.70), level(0.85,1.0)
    return {"peak": float(np.max(abs(x))), "heldRms": rms(held), "earlyHeldRms": initial,
            "lateHeldRms": late, "releaseRms": release, "dominantFundamentalHz": hz,
            "dominantFundamentalErrorCents": 1200*math.log2(hz/target) if hz else None,
            "heldChangeDb": 20*math.log10(late/initial) if min(initial,late)>0 else None}


def high_rate_check(x, reference, rate):
    aligned = resample_poly(np.vstack((np.zeros((1,2)), reference)), 1, 4, axis=0,
                            window=("kaiser",8.6))[1:]
    # Both renderers emit end-of-step samples. Exclude the FIR end transient.
    count = min(len(aligned), len(x))-32
    error = rms(x[:count]-aligned[:count])/rms(aligned[:count])
    power = np.sum(abs(np.fft.rfft(reference*np.hanning(len(reference))[:,None], axis=0))**2, axis=1)
    freq = np.fft.rfftfreq(len(reference), 1/(4*rate))
    return {"referenceRateHz": 4*rate, "commonBandRelativeRmsError": error,
            "referencePowerFractionAboveDeviceNyquist": float(np.sum(power[freq>=rate/2])/np.sum(power))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--notes", nargs="+", type=int, choices=range(21,109), default=list(range(21,109)))
    parser.add_argument("--rates", nargs="+", type=int, choices=[44100,48000], default=[44100,48000])
    parser.add_argument("--velocities", nargs="+", type=int, choices=range(1,128), default=[24,80,120])
    parser.add_argument("--output", type=Path, default=ROOT/"work/full-scan")
    parser.add_argument("--reference", action="store_true", help="Render the loudest requested strike at 4x rate")
    args = parser.parse_args()
    subprocess.run(["cargo","build","--release","-p","moonlight-dsp","--example","full_keyboard_probe"],
                   cwd=ROOT, check=True)
    target = Path(os.environ.get("CARGO_TARGET_DIR", ROOT/"target")).resolve()
    probe = target/"release/examples"/("full_keyboard_probe.exe" if sys.platform=="win32" else "full_keyboard_probe")
    binary_hash = hashlib.sha256(probe.read_bytes()).hexdigest()
    directory = args.output.resolve() / binary_hash
    rows = []
    for rate in args.rates:
        for note in args.notes:
            for velocity in sorted(set(args.velocities)):
                x, mechanics = capture(probe, directory, rate, note, velocity)
                metrics = acoustic(x, rate, mechanics["targetHz"])
                row = {"rate":rate, "note":note, "velocity":velocity, **mechanics, **metrics}
                if args.reference and velocity == max(args.velocities):
                    high, _ = capture(probe, directory, 4*rate, note, velocity)
                    row["oversampling"] = high_rate_check(x, high, rate)
                rows.append(row)
            print(f"{rate} Hz, MIDI {note}", flush=True)
    report = {"modelSha256":hashlib.sha256(MODEL.read_text().encode()).hexdigest(),
              "probeSha256":binary_hash, "seed":17, "fundamentalWindowSeconds":[0.1,0.7],
              "releaseSeconds":0.75, "rows":rows}
    path = args.output/"report.json"
    path.write_text(json.dumps(report, indent=2, allow_nan=False)+"\n", encoding="ascii")
    print(path)


if __name__ == "__main__":
    main()
