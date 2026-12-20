"""Compare dry C4 sustain and the response to silently holding C5 on two keyboard packs."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import soundfile as sf

from .disklavier import ROOT, verified_source
from .radiation_trial import RATE_MODEL as RATE, check_use, render


CENTERS = (.2,) + tuple(i / 2 for i in range(1, 16))
SHIFTS = (-.005, 0., .005)
HOLD = "0,sustain,0,0\n24000,note_on,60,0.75590551181102361\n408000,note_off,60,0.50393700787401574\n"


def relative_levels(x, onset):
    """Stereo energy in 200 ms windows, relative to the first window in each alignment."""
    if x.ndim != 2 or x.shape[1] != 2 or not np.isfinite(x).all():
        raise ValueError("expected finite stereo samples")
    rows = []
    for shift in SHIFTS:
        powers = []
        for t in CENTERS:
            start = onset + round((t + shift - .1) * RATE)
            stop = start + RATE // 5
            if start < 0 or stop > len(x):
                raise ValueError("incomplete sustain window")
            powers.append(np.mean(x[start:stop] ** 2))
        if min(powers) <= 0:
            raise ValueError("silent sustain window")
        rows.append(10 * np.log10(np.asarray(powers) / powers[0]))
    return np.asarray(rows)


def library_layers(raw):
    sources = {"salamander-v3-flac": ("c4-v1", "c4-v16"),
               "bitklavier-grand-piano-bar": ("c4-v8",), "bitklavier-grand-house-ortf": ("c4-v8",)}
    layers = []
    for source_id, keys in sources.items():
        source, assets, paths = verified_source(raw / source_id, source_id, {"license-readme", *keys})
        check_use(source)
        for key in keys:
            x, rate = sf.read(paths[key], always_2d=True)
            if rate != RATE or len(x) < 8 * RATE:
                raise ValueError("expected a long 48 kHz library layer")
            block = RATE // 200
            power = np.mean(x[:len(x)//block*block].reshape(-1, block, 2)**2, axis=(1, 2))
            onset = int(np.argmax(power >= power.max()*1e-4)) * block
            levels = relative_levels(x, onset)
            layers.append(dict(source=source_id, asset=key, attribution=source["license"]["attribution"],
                               sha256=assets[key]["integrity"]["sha256"], onsetFrame=onset,
                               relativeDb=levels.round(4).tolist()))
    return layers


def receiver_delta(rest, held, connected):
    for x in (rest, held):
        if x.shape != (RATE*3//2, 2) or not np.isfinite(x).all():
            raise ValueError("expected 1.5 seconds of finite stereo samples")
    if not connected and not np.array_equal(rest, held):
        raise ValueError("disconnected receiver changed output")
    driver = np.mean(rest[round(.15*RATE):round(.30*RATE)]**2)
    if driver <= 0:
        raise ValueError("silent driver")
    differences = []
    for shift in SHIFTS:
        window = slice(round((.75+shift)*RATE), round((1.45+shift)*RATE))
        power = np.mean((held[window] - rest[window])**2)
        differences.append(None if power == 0 else round(float(10*np.log10(power/driver)), 4))
    return dict(identicalSamples=np.array_equal(rest, held), residualRelativeToDriverDb=differences)


def receiver(exe, pack, connected):
    signals, hashes = [], []
    for silent in (False, True):
        score = f"0,board_coupling,0,{int(connected)}\n0,sustain,0,0\n"
        if silent:
            score += "960,silent_key_down,72,0\n"
        score += "4800,note_on,60,0.78\n16800,note_off,60,0.7\n"
        samples, digest = render(exe, pack, score, RATE, 1.5, 128)
        signals.append(samples)
        hashes.append(digest)
    return dict(restSha256=hashes[0], heldSha256=hashes[1],
                **receiver_delta(*signals, connected))


def model(exe, pack):
    samples, digest = render(exe, pack, HOLD, RATE, 9.5, 128)
    levels = relative_levels(samples, RATE // 2)
    return dict(packSha256=sha256(pack.read_bytes()).hexdigest(),
                holdSha256=digest, relativeDb=levels.round(4).tolist(),
                disconnected=receiver(exe, pack, False), connected=receiver(exe, pack, True))


def measure(exe, baseline, trial, raw):
    report = dict(rate=RATE, shiftsSeconds=SHIFTS, centersSeconds=CENTERS,
                  rendererSha256=sha256(exe.read_bytes()).hexdigest(),
                  recordedLayers=library_layers(raw))
    with ThreadPoolExecutor(2) as pool:
        before = pool.submit(model, exe, baseline)
        after = pool.submit(model, exe, trial)
        report["models"] = dict(baseline=before.result(), trial=after.result())
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--renderer", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--trial", type=Path, required=True)
    parser.add_argument("--raw", type=Path, default=ROOT / "work/acoustic-data/raw")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = measure(args.renderer, args.baseline, args.trial, args.raw)
    with args.output.open("x", encoding="utf8", newline="\n") as out:
        json.dump(result, out, indent=2, allow_nan=False)
        out.write("\n")
