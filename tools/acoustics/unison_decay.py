"""Compare relative partial-band decay of two keyboard packs with dry Disklavier strikes."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import soundfile as sf

from . import disklavier_scale as scale
from .disklavier import ROOT, SOURCE, RATE, verified_source
from .radiation_trial import RATE_MODEL, check_use, render


GROUPS = {
    "selection": [(n, 96) for n in (52, 60, 72)],
    "heldOutNotes": [(n, 96) for n in (56, 64, 68, 76, 80, 84)],
    "heldOutVelocities": [(60, 49), (60, 80)],
}
WINDOWS = ((.10, .25), (.40, .60), (.70, .90), (1., 1.20), (1.25, 1.40))
BANDS = ((.5, 10.5), (3.5, 10.5))
SHIFTS = (-.005, 0., .005)


def envelope(samples, rate, note, shift=0.0):
    f0 = 440 * 2 ** ((note - 69) / 12)
    if samples.ndim != 2 or samples.shape[1] != 2 or rate / 2 <= BANDS[0][1] * f0:
        raise ValueError("expected stereo audio with complete frequency bands")
    levels = []
    for start, stop in WINDOWS:
        a, b = (round((t + shift) * rate) for t in (start, stop))
        if not 0 <= a < b <= len(samples):
            raise ValueError("incomplete decay window")
        w = np.hanning(b - a)
        fft = np.fft.rfft(samples[a:b] * w[:, None], axis=0)
        f = np.fft.rfftfreq(b - a, 1 / rate)
        # One-sided spectrum and two-channel mean cancel each other's factors of two.
        power = np.sum(abs(fft)**2, axis=1) / ((b - a) * (w @ w))
        levels.append([power[(f >= lo * f0) & (f < hi * f0)].sum() for lo, hi in BANDS])
    p = np.asarray(levels)
    if not np.isfinite(p).all() or np.any(p <= 0):
        raise ValueError("silent or invalid band")
    return 10 * np.log10(p[1:] / p[0])


def aligned(samples, rate, note):
    return np.stack([envelope(samples, rate, note, shift) for shift in SHIFTS])


def references(raw):
    source, _, paths = verified_source(raw, SOURCE, {"license", "dry-events", "dry-master"})
    check_use(source)
    capture = scale.measure(raw)
    strikes = {(row["midiNote"], row["velocity"]): row for row in capture["strikes"]}
    measured = {}
    with sf.SoundFile(paths["dry-master"]) as master:
        for pairs in GROUPS.values():
            for key in pairs:
                row = strikes[key]
                start = row["observedAttackFrame"]
                frames = round((WINDOWS[-1][1] + max(SHIFTS)) * RATE)
                if start is None or start + frames >= round(row["keyOffSeconds"] * RATE):
                    raise ValueError(f"unresolved onset or release inside hold for {key}")
                master.seek(start)
                measured[key] = aligned(master.read(frames, always_2d=True), RATE, key[0])
    return capture, measured


def replay(exe, pack, note, velocity):
    score = f"0,note_on,{note},{velocity / 127:.17g}\n"
    samples, digest = render(exe, pack, score, RATE_MODEL, 1.46, 128)
    return aligned(samples, RATE_MODEL, note), digest


def summarize(errors):
    # Average across notes and late windows. Keep each alignment and band independent.
    return np.mean(np.abs(errors), axis=(0, 2))


def measure(exe, baseline, trial, raw, jobs):
    capture, recorded = references(raw)
    packs = {"baseline": baseline, "trial": trial}
    rows = []
    means = {}
    with ThreadPoolExecutor(jobs) as pool:
        tasks = {(key, arm): pool.submit(replay, exe, path, *key)
                 for key in recorded for arm, path in packs.items()}
        for group, keys in GROUPS.items():
            errors = {arm: [] for arm in packs}
            for key in keys:
                ref = recorded[key]
                row = dict(group=group, note=key[0], velocity=key[1], recordedDb=ref[1].round(4).tolist())
                for arm in packs:
                    values, digest = tasks[key, arm].result()
                    errors[arm].append(values - ref)
                    row[arm] = dict(decayDb=values[1].round(4).tolist(), floatWavSha256=digest)
                rows.append(row)
            means[group] = {arm: summarize(data) for arm, data in errors.items()}
    held = means["heldOutNotes"]
    return dict(source=SOURCE, attribution=capture["attribution"], inputSha256=capture["inputSha256"],
                packSha256={k: sha256(p.read_bytes()).hexdigest() for k, p in packs.items()},
                rendererSha256=sha256(exe.read_bytes()).hexdigest(),
                windowSeconds=WINDOWS, bandMultiples=BANDS, shiftsSeconds=SHIFTS,
                recordedRateHz=RATE, renderRateHz=RATE_MODEL,
                heldOutNotesImprovedBothBandsAtAllShifts=bool(np.all(held["trial"] < held["baseline"])),
                meanAbsoluteErrorDb={g: {arm: m.round(4).tolist() for arm, m in arms.items()}
                                     for g, arms in means.items()},
                centralDecayDb=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--renderer", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--trial", type=Path, required=True)
    parser.add_argument("--raw", type=Path, default=ROOT / "work/acoustic-data/raw" / SOURCE)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = measure(args.renderer, args.baseline, args.trial, args.raw, args.jobs)
    with args.output.open("x", encoding="utf8", newline="\n") as f:
        json.dump(report, f, indent=2, allow_nan=False)
        f.write("\n")
