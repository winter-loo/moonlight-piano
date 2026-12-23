"""Compare the contact and plate controls with licensed dry, single-key strikes."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import runpy
import tempfile

import numpy as np
import soundfile as sf

from . import disklavier_scale
from .disklavier import ROOT, RATE, SOURCE, verified_source
from .radiation_trial import BASE, RATE_MODEL, check_use, render


NOTES = {"development": (36, 44, 52, 60, 68, 76, 84),
         "interpolation": (40, 48, 56, 64, 72, 80),
         "ends": (24, 28, 32, 88, 92, 96, 100, 104)}
VELOCITIES = (49, 80, 96)
SHIFTS_MS = (-5, 0, 5)
BANDS = (20, 500, 1000, 2000, 4000, 10000)
WINDOWS = {"attack": (0, 50), "body": (100, 250), "late": (400, 600)}


def energy(samples):
    return float(np.mean(samples**2))


def db(power):
    if power <= 0 or not np.isfinite(power):
        raise ValueError("silent or invalid measurement")
    return 10 * np.log10(power)


def spectrum(y, rate, note):
    window = np.hanning(len(y))
    power = np.sum(abs(np.fft.rfft(y * window[:, None], axis=0))**2, axis=1)
    hz = np.fft.rfftfreq(len(y), 1/rate)
    use = (hz >= BANDS[0]) & (hz < BANDS[-1])
    power, hz = power[use], hz[use]
    if not np.isfinite(power).all() or power.sum() <= 0:
        raise ValueError("silent or invalid spectrum")
    power /= power.sum()

    def share(lo, hi):
        return float(power[(hz >= lo) & (hz < hi)].sum())

    f0 = 440 * 2**((note - 69)/12)
    bands = [share(a, b) for a, b in zip(BANDS, BANDS[1:])]
    return dict(centroidHz=float(power @ hz), bandShares=bands,
                fundamentalDb=db(share(.5*f0, 1.5*f0)), above1kDb=db(share(1000, 10000)),
                seventhEighthDb=[db(share((i-.5)*f0, (i+.5)*f0)) for i in (7, 8)
                                  if (i+.5)*f0 <= BANDS[-1]],
                firstFourDb=[db(share((i-.5)*f0, (i+.5)*f0)) for i in range(1, 5)
                             if (i+.5)*f0 <= BANDS[-1]])


def describe(samples, rate, onset, note, shift_ms):
    def section(start, end):
        i, j = (onset + round((v+shift_ms)*rate/1000) for v in (start, end))
        if i < 0 or j > len(samples) or j <= i:
            raise ValueError("incomplete analysis window")
        return samples[i:j]

    attack, body, late = (section(*times) for times in WINDOWS.values())
    # A 1 ms power envelope. Refer both crossings to the same 125 ms local peak.
    edges = np.rint((np.arange(126)+shift_ms)*rate/1000).astype(int)
    edges -= edges[0]
    envelope = section(0, 125)
    power = np.add.reduceat(np.mean(envelope**2, axis=1), edges[:-1]) / np.diff(edges)
    start, half = (int(np.argmax(power >= p*power.max())) for p in (.01, .5))
    side = energy(attack[:, 0] - attack[:, 1])
    mid = energy(attack[:, 0] + attack[:, 1])
    attack_db, body_db = db(energy(attack)), db(energy(body))
    return dict(attack=spectrum(attack, rate, note), body=spectrum(body, rate, note),
                bodyDb=body_db, attackToBodyDb=attack_db-body_db,
                lateToBodyDb=db(energy(late))-body_db, halfPowerMs=half,
                riseMs=half-start, crestDb=db(float(np.max(attack**2)))-attack_db,
                sideToMidDb=db(side)-db(mid))


def shifted(x, rate, onset, note):
    if x.ndim != 2 or x.shape[1] != 2 or not np.isfinite(x).all():
        raise ValueError("expected finite stereo samples")
    return [describe(x, rate, onset, note, shift) for shift in SHIFTS_MS]


def errors(ref, model):
    diff = {key: abs(model[key] - ref[key]) for key in (
        "riseMs", "crestDb", "attackToBodyDb", "lateToBodyDb", "sideToMidDb")}
    for name in ("attack", "body"):
        a, b = ref[name], model[name]
        for key in ("centroidHz", "fundamentalDb", "above1kDb"):
            diff[name+"."+key] = abs(a[key]-b[key])
        # Total variation = the fraction of spectral power in different bands.
        diff[name+".bandDistance"] = .5*float(np.sum(np.abs(
            np.subtract(a["bandShares"], b["bandShares"]))))
        diff[name+".partialDb"] = float(np.mean(np.abs(
            np.subtract(a["firstFourDb"], b["firstFourDb"]))))
    return diff


def references(raw):
    source, _, paths = verified_source(raw, SOURCE, {"license", "dry-master", "dry-events"})
    check_use(source)
    capture = disklavier_scale.measure(raw)
    readings = {}
    with sf.SoundFile(paths["dry-master"]) as stream:
        for row in capture["strikes"]:
            start, note, velocity = row["observedAttackFrame"], row["midiNote"], row["velocity"]
            frames = round(.62*RATE)
            if start is None or start < 441 or start+frames >= round(row["keyOffSeconds"]*RATE):
                raise ValueError(f"unresolved onset or release inside hold for {note}, {velocity}")
            stream.seek(start - 441)
            x = stream.read(frames + 441, always_2d=True)
            readings[note, velocity] = dict(onsetFrame=start, values=shifted(x, RATE, 441, note))
    return capture, readings


def replay(exe, model, note, velocity):
    score = f"0,note_on,{note},{velocity/127:.17g}\n"
    x, digest = render(exe, model, score, RATE_MODEL, .62, 128)
    # Silence before a model strike is known exactly. The recording uses its
    # measured pre-onset samples even for the negative window shift.
    values = shifted(np.pad(x, ((480, 0), (0, 0))), RATE_MODEL, 480, note)
    return dict(floatWavSha256=digest, values=values)


def summarize(rows, arm):
    means = []
    for i in range(len(SHIFTS_MS)):
        per_note = [errors(row["reference"]["values"][i], row[arm]["values"][i]) for row in rows]
        means.append({key: round(float(np.mean([x[key] for x in per_note])), 6)
                      for key in per_note[0]})
    return means


def measure(exe, raw, jobs, trial_pack=None):
    capture, observed = references(raw)
    if trial_pack is None:
        base = runpy.run_path(str(BASE.with_name("radiation_trial.py")))["build"](resonance=True)
        trial = runpy.run_path(str(BASE.with_name("attack_trial.py")))
        packs = {"resonance": base, **{v: trial["build"](v) for v in trial["VARIANTS"]}}
    else:
        packs = {"trial": trial_pack.read_bytes()}
    result = dict(role="calibration", attribution=capture["attribution"], inputSha256=capture["inputSha256"],
                  rendererSha256=sha256(exe.read_bytes()).hexdigest(),
                  source=SOURCE, nativeRateHz=RATE, modelRateHz=RATE_MODEL, shiftsMs=SHIFTS_MS,
                  bandsHz=BANDS, windowsMs=WINDOWS, packSha256={k: sha256(v).hexdigest() for k, v in packs.items()},
                  groups={})
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(jobs) as pool:
        models = {}
        for arm, blob in packs.items():
            models[arm] = Path(tmp) / (arm + ".mlpiano")
            models[arm].write_bytes(blob)
        for group, notes in NOTES.items():
            arms = list(packs)
            if trial_pack is None and group != "development":
                arms = ["resonance", "combined", "balanced"]
            tasks = {(n, v, arm): pool.submit(replay, exe, models[arm], n, v)
                     for n in notes for v in VELOCITIES for arm in arms}
            rows = []
            for n in notes:
                for v in VELOCITIES:
                    rows.append(dict(midiNote=n, velocity=v, reference=observed[n, v],
                                     **{a: tasks[n, v, a].result() for a in arms}))
                print(f"{group} {n}", flush=True)
            result["groups"][group] = dict(meanAbsoluteErrors={k: summarize(rows, k) for k in arms}, rows=rows)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--renderer", type=Path, required=True)
    parser.add_argument("--trial", type=Path, help="measure just this pack on the same 63 strikes")
    parser.add_argument("--raw", type=Path, default=ROOT / "work/acoustic-data/raw" / SOURCE)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = measure(args.renderer, args.raw, args.jobs, args.trial)
    with args.output.open("x", encoding="utf8", newline="\n") as output:
        json.dump(report, output, allow_nan=False, indent=2)
        output.write("\n")
