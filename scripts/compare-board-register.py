"""Compare fixed-gain stereo strikes across the octave for two physical model packs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import wave

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "fixtures/physical-octave/board-octave.mlpiano"


def measure(directory, renderer, model, rate, note):
    directory.mkdir(parents=True, exist_ok=True)
    score = directory / "strike.events.csv"
    score.write_text(f"0,note_on,{note},0.78\n", encoding="utf8")
    subprocess.run([str(renderer), "--model", str(model), "--events", str(score),
                    "--sample-rate", str(rate), "--duration", "0.8", "--seed", "17",
                    "--block-size", "128", "--output-dir", str(directory)],
                   check=True, stdout=subprocess.DEVNULL)
    wav = directory / "octave-reference.wav"
    return analyze_strike(wav, rate, note)


def analyze_strike(wav, rate, note):
    with wave.open(str(wav)) as audio:
        if (audio.getframerate(), audio.getnchannels(), audio.getsampwidth(),
                audio.getnframes()) != (rate, 2, 2, round(0.8 * rate)):
            raise ValueError(f"Unexpected PCM format for {wav}")
        x = np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2").reshape(-1, 2) / 32767.0
    segment = x[round(0.10 * rate):round(0.70 * rate)]
    rms = np.sqrt(np.mean(segment**2))
    peak = np.max(np.abs(x))
    if rms <= 0 or peak >= 1:
        raise ValueError(f"Silent or clipped {wav}")
    # Sum channel powers to keep opposite pickup polarities from cancelling.
    nfft = 4 * len(segment)
    power = np.sum(abs(np.fft.rfft(segment * np.hanning(len(segment))[:, None], nfft, axis=0))**2, axis=1)
    target = 440 * 2**((note - 69) / 12)
    low = round(target * 0.94 * nfft / rate)
    high = round(target * 1.06 * nfft / rate)
    k = low + int(np.argmax(power[low:high + 1]))
    if k in (low, high):
        raise ValueError(f"Unresolved fundamental near {target} Hz")
    a, b, c = np.log(power[k - 1:k + 2])
    hz = (k + 0.5 * (a - c) / (a - 2*b + c)) * rate / nfft
    frequencies = np.fft.rfftfreq(nfft, 1 / rate)
    band = np.flatnonzero((frequencies >= target * 2**(-24/1200)) &
                          (frequencies <= target * 2**(24/1200)))
    cents = 1200 * np.log2(frequencies[band] / target)
    center = np.average(cents, weights=power[band])
    band_peak = np.max(power[band])
    peaks = [{"hz": float(frequencies[i]), "relativeDb": float(10*np.log10(power[i]/band_peak))}
             for i in band if power[i] > max(power[i-1], power[i+1]) and power[i] >= 0.05*band_peak]
    return {"peak": float(peak), "heldRms": float(rms), "dominantFundamentalHz": float(hz),
            "fundamentalBandCenterCents": float(center), "fundamentalBandPeaks": peaks}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, default=MODEL)
    parser.add_argument("--output", type=Path, default=ROOT/"work/board-register")
    args = parser.parse_args()
    subprocess.run(["cargo", "build", "--release", "-p", "moonlight-offline"], cwd=ROOT, check=True)
    target = Path(os.environ.get("CARGO_TARGET_DIR", ROOT/"target")).resolve()
    renderer = target/"release"/("moonlight-render.exe" if sys.platform == "win32" else "moonlight-render")
    models = {"baseline": args.baseline.resolve(), "candidate": args.candidate.resolve()}
    report = {"modelSha256": {name: hashlib.sha256(path.read_text().encode()).hexdigest()
                              for name, path in models.items()}, "seed": 17, "velocity": 0.78,
              "heldWindowSeconds": [0.10, 0.70], "fundamentalBandHalfWidthCents": 24, "rates": {}}
    for rate in (44100, 48000):
        rows = []
        for note in range(60, 73):
            pair = {name: measure(args.output/str(rate)/str(note)/name, renderer, model, rate, note)
                    for name, model in models.items()}
            old, new = pair["baseline"], pair["candidate"]
            rows.append({"note": note, **pair,
                         "levelChangeDb": float(20*np.log10(new["heldRms"]/old["heldRms"])),
                         "pitchChangeCents": float(1200*np.log2(new["dominantFundamentalHz"] /
                                                               old["dominantFundamentalHz"]))})
        report["rates"][str(rate)] = rows
    path = args.output/"register-comparison.json"
    path.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf8")
    print(path)


if __name__ == "__main__":
    main()
