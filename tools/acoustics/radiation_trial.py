"""Compare C4 spectral balance and key release against two QMUL recordings."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile

import numpy as np
import soundfile as sf

from . import disklavier_repetitions as repetitions
from .disklavier import RATE, ROOT, SOURCE, isolated_capture, selected_strikes, verified_source
from .disklavier_dynamics import VELOCITIES

BASE = ROOT / "fixtures/physical-keyboard/full-keyboard.mlpiano"
RATE_MODEL = 48000


def spectrum(samples, rate):
    x = samples[:round(0.4 * rate)]
    if x.shape != (round(0.4 * rate), 2) or not np.isfinite(x).all():
        raise ValueError("expected 400 ms of finite stereo audio")
    power = np.sum(abs(np.fft.rfft(x * np.hanning(len(x))[:, None], axis=0))**2, axis=1)
    hz = np.fft.rfftfreq(len(x), 1 / rate)
    if power.sum() <= 0:
        raise ValueError("silent strike")
    return dict(centroidHz=float(np.average(hz, weights=power)),
                above1kPercent=float(100 * power[hz >= 1000].sum() / power.sum()))


def render(exe, model, score, rate, duration, block):
    with tempfile.TemporaryDirectory() as folder:
        events = Path(folder) / "events.csv"
        events.write_bytes(score.encode("ascii"))
        subprocess.run([exe, "--model", model, "--events", events, "--duration", str(duration),
                        "--block-size", str(block), "--sample-rate", str(rate), "--float-reference",
                        "--output-dir", folder], check=True, stdout=subprocess.DEVNULL)
        wav = Path(folder) / "keyboard-float.wav"
        x, actual = sf.read(wav, always_2d=True)
        if actual != rate or x.shape != (round(rate * duration), 2) or not np.isfinite(x).all():
            raise ValueError("invalid keyboard render")
        return x, sha256(wav.read_bytes()).hexdigest()


def strike(exe, model, velocity, dry):
    on, off, v, release = dry["rows"][0]["eventsRelativeTicks"][0]
    frame = round(off * dry["midiSecondsPerTick"] * RATE_MODEL)
    if (on, frame, v, release) != (0, 19300, velocity, 85):
        raise ValueError("unexpected dry C4 timing")
    score = f"0,note_on,60,{v/127:.17g}\n{frame},note_off,60,{release/127:.17g}\n"
    x, digest = render(exe, model, score, RATE_MODEL, 0.75, 128)
    def power(window):
        a, b = dry["rmsWindowsAfterObservedAttackSeconds"][window]
        return np.mean(x[round(a * RATE_MODEL):round(b * RATE_MODEL)]**2)
    return dict(**spectrum(x, RATE_MODEL), releasedMinusHeldDb=float(10*np.log10(power("released") / power("held"))),
                events=score.splitlines(), floatWavSha256=digest)


def stress(exe, model, rate, spread):
    score = "0,sustain,0,1\n" + "".join(
        f"{i * spread // 88},note_on,{note},1\n" for i, note in enumerate(range(21, 109)))
    x, digest = render(exe, model, score, rate, 0.06, 256)
    return dict(rateHz=rate, spreadFrames=spread, peak=float(abs(x).max()), floatWavSha256=digest)


def check_use(source):
    if source["status"] != "product-eligible" or not all(
            source["permittedUse"][key] for key in ("commercial", "modelParameterFitting")):
        raise ValueError("calibration requires authorized recordings")


def measure(exe, trial, raw):
    ids = {"license", "dry-header", "dry-events", *(f"n60-v{v}-cc0" for v in VELOCITIES)}
    source, assets, paths = verified_source(raw / SOURCE, SOURCE, ids)
    check_use(source)
    check_use(verified_source(raw / repetitions.SOURCE, repetitions.SOURCE, {"license"})[0])
    inputs = {k: a["integrity"]["sha256"] for k, a in assets.items()}
    reports = []
    with tempfile.TemporaryDirectory() as folder:
        baseline = Path(folder) / BASE.name
        baseline.write_bytes(BASE.read_text(encoding="ascii").encode("ascii"))
        models = {"baseline": baseline, "trial": trial}
        for v in VELOCITIES:
            event = selected_strikes(paths["dry-events"], False, v, (60,))[(60, 0)]
            x, onset, _ = isolated_capture(event, assets["dry-header"], assets[f"n60-v{v}-cc0"], paths)
            dry = repetitions.measure(raw / repetitions.SOURCE, f"c4-v{v}")
            inputs.update(dry["inputSha256"])
            reference = spectrum(x[onset:], RATE)
            reference["releasedMinusHeldDb"] = dry["rows"][0]["releasedMinusHeldDb"][dry["shiftsSeconds"].index(0)]
            reports.append(dict(velocity=v, recorded=reference,
                                **{k: strike(exe, model, v, dry) for k, model in models.items()}))
        packs = {k: sha256(p.read_bytes()).hexdigest() for k, p in models.items()}
    bursts = [stress(exe, trial, rate, spread) for rate in (44100, 48000) for spread in (0, 8)]
    return dict(attribution=source["license"]["attribution"], sources=[SOURCE, repetitions.SOURCE],
                role="calibration", recordedRateHz=RATE, renderRateHz=RATE_MODEL, midiNote=60,
                inputSha256=inputs, packSha256=packs, rows=reports, trialBursts=bursts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--renderer", type=Path, required=True)
    parser.add_argument("--trial", type=Path, required=True)
    parser.add_argument("--raw", type=Path, default=ROOT / "work/acoustic-data/raw")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = measure(args.renderer, args.trial, args.raw)
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf8")
    if any(row["peak"] >= 0.98 for row in result["trialBursts"]):
        raise SystemExit("burst headroom failed")
