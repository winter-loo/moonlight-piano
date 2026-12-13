"""Scan the full physical engine. A repeated run resumes validated captures for the same binary."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import sys

import numpy as np
from scipy.signal import resample_poly

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "fixtures/physical-keyboard/full-keyboard.mlpiano"


def rms(x):
    return float(np.sqrt(np.mean(x*x)))


def save_json(path, value):
    with tempfile.NamedTemporaryFile(mode="w", encoding="ascii", dir=path.parent,
                                     prefix=path.name+".", delete=False) as temp:
        json.dump(value, temp, indent=2, allow_nan=False)
        temp.write("\n")
    Path(temp.name).replace(path)


def summarize(rows):
    pitch_outliers = []
    register_steps = []
    velocity_steps = []
    indexed = {(r["rate"],r["velocity"],r["note"]):r for r in rows}
    for (rate,velocity,note), row in sorted(indexed.items()):
        error = row["dominantFundamentalErrorCents"]
        if error is None or abs(error) > 1:
            pitch_outliers.append({"rate":rate,"velocity":velocity,"note":note,"errorCents":error})
        previous = indexed.get((rate,velocity,note-1))
        if previous and min(previous["heldRms"],row["heldRms"]) > 0:
            register_steps.append({"rate":rate,"velocity":velocity,"notes":[note-1,note],
                                   "heldDifferenceDb":20*math.log10(row["heldRms"]/previous["heldRms"])})
    for rate,note in sorted({(r["rate"],r["note"]) for r in rows}):
        velocities = sorted((r for r in rows if r["rate"] == rate and r["note"] == note),
                            key=lambda r:r["velocity"])
        for old,new in zip(velocities,velocities[1:]):
            if min(old["heldRms"],new["heldRms"]) > 0:
                velocity_steps.append({"rate":rate,"note":note,"velocities":[old["velocity"],new["velocity"]],
                                       "heldDifferenceDb":20*math.log10(new["heldRms"]/old["heldRms"])})
    return {"pitchOutsideOneCentOrUnresolved":pitch_outliers,
            "adjacentKeyStepsByMagnitude":sorted(register_steps,key=lambda r:-abs(r["heldDifferenceDb"])),
            "velocitySteps":velocity_steps}


def capture(probe, directory, rate, note, velocity, band_rate=None, *, model=None):
    folder = directory / str(rate) / str(note) / str(velocity)
    if band_rate is not None:
        folder = folder / f"model-band-{band_rate}"
    wav = folder / "stereo.f32le"
    marker = folder / "verified.json"
    frames = rate // 5 if rate > 48000 else rate
    valid = False
    if marker.is_file() and wav.is_file() and (folder/"mechanics.json").is_file():
        hashes = json.loads(marker.read_text())
        valid = all(hashlib.sha256((folder/name).read_bytes()).hexdigest() == hashes.get(name)
                    for name in ("stereo.f32le", "mechanics.json"))
    if not valid:
        args = [str(probe)]
        if model is not None:
            args.extend(["--model", str(model)])
        args.extend([str(rate), str(note), str(velocity), str(folder)])
        if band_rate is not None:
            args.append(str(band_rate))
        subprocess.run(args, check=True)
    x = np.fromfile(wav, dtype="<f4").astype(np.float64).reshape(-1, 2)
    if x.shape != (frames, 2) or not np.isfinite(x).all():
        raise ValueError(f"bad capture {folder}")
    mechanics = json.loads((folder/"mechanics.json").read_text())
    if not valid:
        hashes = {name: hashlib.sha256((folder/name).read_bytes()).hexdigest()
                  for name in ("stereo.f32le", "mechanics.json")}
        save_json(marker,hashes)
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
    parser.add_argument("--model", type=Path, help="Scan an explicit physical keyboard pack")
    parser.add_argument("--reference", action="store_true", help="Render the loudest requested strike at 4x rate")
    parser.add_argument("--matched-band", action="store_true",
                        help="Also run the 4x solver with the entire model compiled at the device bandwidth")
    args = parser.parse_args()
    if args.matched_band and not args.reference:
        parser.error("--matched-band requires --reference")
    source = args.model or MODEL
    model_text = source.read_text(encoding="utf-8").encode("utf-8")
    model_hash = hashlib.sha256(model_text).hexdigest()
    subprocess.run(["cargo","build","--release","-p","moonlight-dsp","--example","full_keyboard_probe"],
                   cwd=ROOT, check=True)
    target = Path(os.environ.get("CARGO_TARGET_DIR", ROOT/"target")).resolve()
    probe = target/"release/examples"/("full_keyboard_probe.exe" if sys.platform=="win32" else "full_keyboard_probe")
    binary_hash = hashlib.sha256(probe.read_bytes()).hexdigest()
    capture_hash = binary_hash
    if args.model is not None:
        capture_hash = hashlib.sha256(bytes.fromhex(binary_hash + model_hash)).hexdigest()
    directory = args.output.resolve() / capture_hash
    directory.mkdir(parents=True, exist_ok=True)
    if source.read_text(encoding="utf-8").encode("utf-8") != model_text:
        raise ValueError("Model changed during probe compilation")
    pinned = directory/probe.name
    if not pinned.exists():
        with tempfile.TemporaryDirectory(dir=directory) as staging:
            copy = Path(staging)/probe.name
            shutil.copy2(probe,copy)
            if hashlib.sha256(copy.read_bytes()).hexdigest() != binary_hash:
                raise ValueError("Probe changed before capture")
            copy.replace(pinned)
    if hashlib.sha256(pinned.read_bytes()).hexdigest() != binary_hash:
        raise ValueError("Cached probe hash mismatch")
    pack = None
    if args.model is not None:
        pack = directory / "model.mlpiano"
        if not pack.exists():
            with tempfile.TemporaryDirectory(dir=directory) as staging:
                snapshot = Path(staging) / pack.name
                snapshot.write_bytes(model_text)
                snapshot.replace(pack)
        if pack.read_bytes() != model_text:
            raise ValueError("Cached model hash mismatch")
    rows = []
    path = args.output/"report.json"
    report = {"modelSha256":model_hash, "probeSha256":binary_hash, "captureDirectory":capture_hash, "seed":17,
              "fundamentalWindowSeconds":[0.1,0.7], "releaseSeconds":0.75,
              "requestedRates":args.rates, "requestedNotes":args.notes,
              "requestedVelocities":sorted(set(args.velocities)), "fullBandReference":args.reference,
              "matchedBandReference":args.matched_band, "complete":False, "rows":rows}
    save_json(path,report)
    for rate in args.rates:
        for note in args.notes:
            for velocity in sorted(set(args.velocities)):
                x, mechanics = capture(pinned, directory, rate, note, velocity, model=pack)
                metrics = acoustic(x, rate, mechanics["targetHz"])
                row = {"rate":rate, "note":note, "velocity":velocity, **mechanics, **metrics}
                if args.reference and velocity == max(args.velocities):
                    high, _ = capture(pinned, directory, 4*rate, note, velocity, model=pack)
                    row["oversampling"] = high_rate_check(x, high, rate)
                    if args.matched_band:
                        limited, limited_mechanics = capture(pinned, directory, 4*rate, note, velocity, rate, model=pack)
                        row["matchedBandOversampling"] = high_rate_check(x, limited, rate)
                        row["matchedBandNominalPartials"] = limited_mechanics["nominalPartials"]
                rows.append(row)
            save_json(path,report)
            print(f"{rate} Hz, MIDI {note}", flush=True)
    report["summary"] = summarize(rows)
    report["complete"] = True
    save_json(path,report)
    print(path)


if __name__ == "__main__":
    main()
