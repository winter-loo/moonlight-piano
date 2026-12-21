"""Check every adjacent velocity on fresh 120 ms full-keyboard strikes."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from .attack_trial import db, energy, spectrum
from .radiation_trial import render


RATE = 48_000
FRAMES = 5760
VELOCITIES = range(1, 128)


def observe(samples, note, velocity, digest):
    if (samples.shape != (FRAMES, 2) or not np.isfinite(samples).all()
            or np.max(np.abs(samples)) >= 1. or not np.any(samples)):
        raise ValueError("expected one finite, non-clipping stereo attack")
    return dict(velocity=velocity, note=note, levelDbfs=float(db(energy(samples))),
                centroidHz=spectrum(samples, RATE, note)["centroidHz"],
                peak=float(np.max(np.abs(samples))), floatWavSha256=digest)


def strike(renderer, model, note, velocity):
    if note not in range(21, 109) or velocity not in VELOCITIES:
        raise ValueError("invalid strike")
    score = f"0,note_on,{note},{velocity/127:.17g}\n"
    samples, digest = render(renderer, model, score, RATE, FRAMES/RATE, 128)
    return observe(samples, note, velocity, digest)


def steps(rows):
    if (len({r["note"] for r in rows}) != 1
            or [r["velocity"] for r in rows] != list(VELOCITIES)):
        raise ValueError("expected velocities 1 through 127 in order on one note")
    result = []
    for a, b in zip(rows, rows[1:]):
        level = b["levelDbfs"]-a["levelDbfs"]
        if min(a["centroidHz"], b["centroidHz"]) <= 0.:
            raise ValueError("invalid spectral centroid")
        centroid = 100*(b["centroidHz"]-a["centroidHz"])/a["centroidHz"]
        if not np.isfinite([level, centroid]).all():
            raise ValueError("nonfinite change")
        result.append(dict(fromVelocity=a["velocity"], db=level, percent=centroid))
    return dict(minimumDb=min(result, key=lambda x: x["db"]),
                largestDb=max(result, key=lambda x: abs(x["db"])),
                largestPercent=max(result, key=lambda x: abs(x["percent"])),
                flagged=[x for x in result if x["db"] <= 0. or abs(x["db"]) > .5
                         or abs(x["percent"]) > 3.])


def report(renderer, model, notes):
    if not notes or len(set(notes)) != len(notes):
        raise ValueError("choose distinct keys")
    result = dict(rendererSha256=sha256(renderer.read_bytes()).hexdigest(),
                  packSha256=sha256(model.read_bytes()).hexdigest(), rateHz=RATE,
                  frames=FRAMES, block=128, notes=[])
    for note in notes:
        rows = [strike(renderer, model, note, v) for v in VELOCITIES]
        result["notes"].append(dict(note=note, rows=rows, steps=steps(rows)))
        print(f"measured {note}", flush=True)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--renderer", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--notes", type=int, nargs="+", default=[36, 60, 84])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = report(args.renderer, args.model, args.notes)
    with args.output.open("x", encoding="utf8", newline="\n") as stream:
        json.dump(data, stream, indent=2, allow_nan=False)
        stream.write("\n")
