"""Inspect adjacent-key level changes and mono cancellation in a short stereo trace."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile

import numpy as np

from .attack_trial import db, energy

RATE = 48000
KEYS = range(21, 109)
VELOCITY = 80


def levels(x):
    if x.shape != (RATE // 8, 2) or not np.isfinite(x).all():
        raise ValueError("expected 125 ms of finite stereo samples")
    stereo = db(energy(x))
    mono = db(energy(x.mean(axis=1)))
    return dict(stereoDb=stereo, monoDb=mono, monoLossDb=stereo - mono,
                peak=float(np.max(np.abs(x))))


def strike(probe, pack, note):
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run([probe, "--radiation-trace", "--model", pack, str(RATE),
                        str(note), str(VELOCITY), folder], check=True)
        path = Path(folder)
        raw = (path / "stereo.f32le").read_bytes()
        motion = json.loads((path / "mechanics.json").read_bytes())
        x = np.frombuffer(raw, dtype="<f4").reshape(-1, 2).astype(float)
        return dict(midiNote=note, **levels(x), stereoF32Sha256=sha256(raw).hexdigest(),
                    maxSystemBalanceErrorJ=motion["maxSystemBalanceErrorJ"])


def summarize(rows, first, last):
    selected = [row for row in rows if first <= row["midiNote"] <= last]
    if [row["midiNote"] for row in selected] != list(range(first, last+1)) or first >= last:
        raise ValueError("incomplete key range")
    summary = {}
    for field in ("stereoDb", "monoDb"):
        steps = abs(np.diff([row[field] for row in selected]))
        worst = int(np.argmax(steps))
        summary[field] = dict(maxStepDb=float(steps[worst]), fromNote=first + worst,
                              meanStepDb=float(steps.mean()))
    worst = max(selected, key=lambda row: row["monoLossDb"])
    summary.update(maxMonoLossDb=worst["monoLossDb"], atNote=worst["midiNote"],
                   peak=max(row["peak"] for row in selected),
                   maxSystemBalanceErrorJ=max(row["maxSystemBalanceErrorJ"] for row in selected))
    return summary


def measure(probe, packs, jobs):
    models = {}
    with ThreadPoolExecutor(jobs) as pool:
        for name, pack in packs.items():
            rows = list(pool.map(lambda n: strike(probe, pack, n), KEYS))
            models[name] = dict(packSha256=sha256(pack.read_bytes()).hexdigest(),
                                allKeys=summarize(rows, 21, 108), central=summarize(rows, 30, 93),
                                rows=rows)
            print(name, models[name]["allKeys"], flush=True)
    return dict(probeSha256=sha256(probe.read_bytes()).hexdigest(), rateHz=RATE,
                velocity=VELOCITY, durationMs=125, centralRange=[30, 93], models=models)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", required=True, type=Path)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--trial", required=True, type=Path)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--output", required=True, type=Path)
    opts = parser.parse_args()
    report = measure(opts.probe, {"baseline": opts.baseline, "trial": opts.trial}, opts.jobs)
    with opts.output.open("x", encoding="utf8", newline="\n") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write("\n")
