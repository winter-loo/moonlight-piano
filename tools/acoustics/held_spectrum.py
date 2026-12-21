"""Compare the evolution of held bass and middle-register band power."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
from scipy.fft import rfft, rfftfreq
from scipy.signal import resample_poly

from . import bridge_decay, held_pressure, plath
from .radiation_trial import render


NOTES = (36, 42, 48, 54, 60, 72)
CENTERS_MS = (75, 175, 375, 625, 875, 1125, 1375, 1625)
SHIFTS_MS = (-5, 0, 5)
EDGES = (18, 220, 600, 1250, 2500, 6300, 10000)
NOISE_MS = (-210, -140, -75)
WINDOW_MS = 120
RATE = held_pressure.RATE
MARGIN_DB = 10.


def band_power(samples, onset, centers):
    length = RATE * WINDOW_MS // 1000
    hz = rfftfreq(length, 1 / RATE)
    frames = []
    for center in centers:
        start = onset + round(center * RATE / 1000) - length // 2
        if start < 0 or start + length > len(samples):
            raise ValueError("incomplete spectral window")
        frames.append(samples[start:start+length])
    # Measure the ears before summing power. An inverted second channel
    # would disappear in a waveform downmix.
    windowed = np.asarray(frames) * np.hanning(length)[None, :, None]
    power = np.mean(abs(rfft(windowed, axis=1))**2, axis=2)
    return np.column_stack([power[:, (hz >= lo) & (hz < hi)].sum(axis=1)
                            for lo, hi in zip(EDGES, EDGES[1:])])


def spectrum(samples, onset, *, recorded):
    if (samples.ndim != 2 or samples.shape[1] != 2 or not np.isfinite(samples).all()
            or not isinstance(onset, int) or not 0 <= onset < len(samples)):
        raise ValueError("expected finite stereo data at the trigger")
    rows = []
    for shift in SHIFTS_MS:
        trigger = onset + round(shift * RATE / 1000)
        power = band_power(samples, trigger, CENTERS_MS)
        noise = band_power(samples, trigger, NOISE_MS).max(axis=0) if recorded else None
        threshold = 0. if noise is None else noise * 10**(MARGIN_DB / 10.)
        valid = power > threshold
        total = power.sum(axis=1, keepdims=True)
        if np.any(total <= 0.) or not np.isfinite(total).all():
            raise ValueError("empty or non-finite held note")
        # Invalid bands are still part of the denominator.
        shares = power / total
        result = [[float(10 * np.log10(p)) if ok else None
                   for p, ok in zip(s, mask, strict=True)]
                  for s, mask in zip(shares, valid, strict=True)]
        rows.append(dict(shiftMs=shift, shareDb=result))
    return rows


def matrix(rows):
    if tuple(r["shiftMs"] for r in rows) != SHIFTS_MS:
        raise ValueError("unexpected trigger offsets")
    values = np.asarray([r["shareDb"] for r in rows], dtype=float)
    if (values.shape != (len(SHIFTS_MS), len(CENTERS_MS), len(EDGES)-1)
            or np.isinf(values).any() or (values > 0.).any()
            or (np.nansum(10**(values / 10), axis=2) > 1. + 1e-10).any()):
        raise ValueError("invalid band power fractions")
    return values


def summarize(reference, trial):
    if (tuple(r["note"] for r in reference) != NOTES
            or tuple(r["note"] for r in trial) != NOTES):
        raise ValueError("incomplete note sequence")
    errors = []
    for ref, model in zip(reference, trial, strict=True):
        if tuple(t["take"] for t in ref["takes"]) != plath.TAKES:
            raise ValueError("expected all three takes in acquisition order")
        takes = np.stack([matrix(t["spectrum"]) for t in ref["takes"]])
        computed = matrix(model["spectrum"])
        # A missing take or offset makes that comparison unresolved.
        complete = np.isfinite(takes).all(axis=(0, 1)) & np.isfinite(computed).all(axis=0)
        delta = np.where(complete, computed[1] - np.median(takes[:, 1], axis=0), np.nan)
        bands = []
        for lo, hi, col in zip(EDGES[:-1], EDGES[1:], delta.T, strict=True):
            valid = col[np.isfinite(col)]
            bands.append(dict(hz=[lo, hi], count=len(valid),
                              maeDb=float(np.mean(abs(valid))) if len(valid) else None,
                              modelMinusMedianDb=[float(x) if np.isfinite(x) else None for x in col]))
        errors.append(dict(note=ref["note"], bands=bands))
    return errors


def recorded_spectra(raw):
    inputs, paths = bridge_decay.measurements(raw)
    reference = []
    for note in NOTES:
        source, key = bridge_decay.location(note)
        takes = []
        for number in plath.TAKES:
            data = plath.read_take(number, paths[source], key)
            onset = int(np.searchsorted(data[:, 0], 0.))
            if onset != 14336 or plath.RATE != 50000:
                raise ValueError("unexpected recording trigger or rate")
            x = resample_poly(data[:, 3:5], 24, 25, axis=0)
            takes.append(dict(take=number, spectrum=spectrum(x, round(onset*24/25), recorded=True)))
        reference.append(dict(note=note, source=source, key=key, takes=takes))
    return dict(inputs=inputs, notes=reference)


def observe(note, samples, digest):
    event = held_pressure.observe(samples, note, digest)
    return dict(note=note, events=event["events"], floatWavSha256=digest,
                spectrum=spectrum(samples, RATE // 2, recorded=False))


def report(reference, notes, pack, renderer):
    errors = summarize(reference["notes"], notes)
    return dict(role="calibration", packSha256=pack, rendererSha256=renderer,
                rateHz=RATE, block=128, velocity=96, windowMs=WINDOW_MS, centersMs=CENTERS_MS,
                shiftsMs=SHIFTS_MS, bandsHz=EDGES, noiseCentersMs=NOISE_MS, marginDb=MARGIN_DB,
                reference=reference, notes=notes, errors=errors)


def measure(renderer, model, raw):
    identity = [sha256(p.read_bytes()).hexdigest() for p in (model, renderer)]
    reference = recorded_spectra(raw)
    notes = []
    for note in NOTES:
        x, digest = render(renderer, model, held_pressure.events(note), RATE, held_pressure.DURATION, 128)
        notes.append(observe(note, x, digest))
    if identity != [sha256(p.read_bytes()).hexdigest() for p in (model, renderer)]:
        raise ValueError("model or renderer changed")
    return report(reference, notes, *identity)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--renderer", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--raw", type=Path, default=bridge_decay.ROOT / "work/acoustic-data/raw")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = measure(args.renderer, args.model, args.raw)
    with args.output.open("x", encoding="utf8", newline="\n") as stream:
        json.dump(data, stream, indent=2, allow_nan=False)
        stream.write("\n")
