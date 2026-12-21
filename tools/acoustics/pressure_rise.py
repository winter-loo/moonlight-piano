"""Measure sub-fundamental pressure without changing the strike or the pickup."""
import argparse
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from statistics import mean

import numpy as np
from scipy.signal import resample_poly
import soundfile as sf

from .attack_trial import VELOCITIES, SHIFTS_MS, references
from .disklavier import ROOT, RATE, SOURCE, verified_source
from .radiation_trial import RATE_MODEL, check_use, render


GROUPS = ((52, 76), (80, 88), (92, 104))
CASES = tuple(product(range(52, 105, 4), VELOCITIES))
CENTERS = (24, 62, 95, 150, 225)
BACKGROUND = (-750, -550, -350, -150)
HANN = np.hanning(48 * 48)
NFFT = 8192
FREQUENCIES = np.fft.rfftfreq(NFFT, 1/RATE_MODEL)


def ceiling(note):
    f0 = 440 * 2**((note-69)/12)
    return min(195., .68*f0, f0-62.)


def power(samples, mid, note):
    """Stereo mean square over a Hann window, restricted to positive interior bins."""
    if mid < len(HANN)//2:
        raise ValueError("window predates recording")
    y = samples[mid-len(HANN)//2:mid+len(HANN)//2]
    band = (FREQUENCIES >= 30) & (FREQUENCIES < ceiling(note))
    if y.shape != (len(HANN), 2) or not np.any(band):
        raise ValueError("missing window or empty frequency band")
    spectrum = np.fft.rfft(y*HANN[:, None], n=NFFT, axis=0)
    # Doubling non-DC positive bins and averaging the two channels cancel.
    return float(np.sum(abs(spectrum[band])**2) / (NFFT * (HANN @ HANN)))


def observe(x, start, note, recorded):
    if (x.ndim != 2 or x.shape[1] != 2 or not np.isfinite(x).all()
            or start < 48 * (774 if recorded else 5) or len(x)-start < 48*255):
        raise ValueError("incomplete stereo strike")
    noise = [power(x, start+48*t, note) for t in BACKGROUND] if recorded else []
    rows = []
    for shift in SHIFTS_MS:
        onset = start + shift*48
        body = float(np.mean(x[onset+4800:onset+12000]**2))
        signal = [power(x, onset+t*48, note) for t in CENTERS]
        if min(body, *signal) <= 0:
            raise ValueError("silent strike or body")
        margin = max(noise, default=0.) * 10**.6
        rows.append(dict(shiftMs=shift, levelsDb=[10*np.log10(s/body) for s in signal],
                         aboveBackground=[s > margin for s in signal] if recorded else None))
    return dict(backgroundPowers=noise, windows=rows)


def summarize(rows):
    index = {(r["note"], r["velocity"]): r for r in rows}
    if set(index) != set(CASES) or len(rows) != len(CASES):
        raise ValueError("expected 42 unique strikes")
    for row in rows:
        for field in ("recorded", "model"):
            windows = row[field]["windows"]
            if tuple(w["shiftMs"] for w in windows) != SHIFTS_MS:
                raise ValueError("mismatched time shifts")
            for w in windows:
                if len(w["levelsDb"]) != len(CENTERS) or not np.isfinite(w["levelsDb"]).all():
                    raise ValueError("expected five finite pressure readings")
    result = []
    for lo, hi in GROUPS:
        for j, shift in enumerate(SHIFTS_MS):
            data = []
            for (note, _), row in index.items():
                if lo <= note <= hi:
                    ref, trial = (row[k]["windows"][j] for k in ("recorded", "model"))
                    pairs = zip(ref["levelsDb"], trial["levelsDb"], ref["aboveBackground"], strict=True)
                    data.extend((abs(a-b), ok) for a, b, ok in pairs)
            good = [x for x, ok in data if ok]
            result.append(dict(notes=[lo, hi], shiftMs=shift, count=len(data),
                               maeDb=mean(x for x, _ in data), aboveBackgroundCount=len(good),
                               aboveBackgroundMaeDb=mean(good) if good else None))
    return result


def measure(raw, exe, model):
    def ids():
        return [sha256(p.read_bytes()).hexdigest() for p in (exe, model)]

    before = ids()
    source, _, paths = verified_source(raw, SOURCE, {"license", "dry-master", "dry-events"})
    check_use(source)
    capture, strikes = references(raw)
    rows = []
    with sf.SoundFile(paths["dry-master"]) as master:
        for note, velocity in CASES:
            first = strikes[note, velocity]["onsetFrame"]
            if first < RATE or master.samplerate != RATE or master.seek(first-RATE) != first-RATE:
                raise ValueError("missing one-second lead-in")
            samples = master.read(RATE + round(.64*RATE), always_2d=True)
            recording = resample_poly(samples, 160, 147, axis=0)
            score = f"0,note_on,{note},{velocity/127:.17g}\n"
            x, wav = render(exe, model, score, RATE_MODEL, .62, 128)
            if x.shape != (29760, 2) or not np.max(abs(x)) < .98:
                raise ValueError("invalid or overloaded strike")
            rows.append(dict(note=note, velocity=velocity, referenceOnsetFrame=first,
                             upperHz=ceiling(note), floatWavSha256=wav,
                             recorded=observe(recording, RATE_MODEL, note, True),
                             model=observe(np.pad(x, ((240, 0), (0, 0))), 240, note, False)))
    if before != ids():
        raise ValueError("renderer or model changed during sweep")
    return dict(role="calibration", rendererSha256=before[0], packSha256=before[1],
                attribution=capture["attribution"], inputSha256=capture["inputSha256"],
                referenceRateHz=RATE, rateHz=RATE_MODEL, blockSize=128,
                centersMs=CENTERS, windowMs=48, backgroundMs=BACKGROUND,
                backgroundMarginDb=6, nfft=NFFT, bodyMs=[100, 250],
                shiftsMs=SHIFTS_MS, lowerHz=30, rows=rows, summary=summarize(rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=ROOT / "work/acoustic-data/raw" / SOURCE)
    for field in ("renderer", "model", "output"):
        parser.add_argument("--"+field, type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("output already exists")
    result = measure(args.raw, args.renderer, args.model)
    with args.output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
        stream.write("\n")
