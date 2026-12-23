"""Compare a held note with independently recorded trigger-relative pressure envelopes."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean
from zipfile import ZipFile

import numpy as np

from . import bridge_decay as b
from .radiation_trial import render


RATE = 48000
DURATION = 5.25
REFERENCE = b.ROOT / "docs/audio/evidence/full-keyboard/bridge-decay.zip"
REGISTERS = ((21, 47), (48, 71), (72, 89), (90, 108))


def events(note):
    if note not in b.NOTES:
        raise ValueError("unknown pressure anchor")
    return f"0,sustain,0,0\n24000,note_on,{note},{96/127:.17g}\n"


def observe(x, note, digest):
    if (x.shape != (round(RATE*DURATION), 2) or np.any(x[:24000])
            or not np.isfinite(x).all() or not 0. < np.max(abs(x)) < .98):
        raise ValueError("expected silent lead-in and a bounded stereo render")
    result = b.trace(x, RATE, 24000, recorded=False)
    if not all(row["valid"][0] for row in result["levels"]):
        raise ValueError("no usable level at the normalization time")
    return dict(note=note, events=events(note), frames=len(x), floatWavSha256=digest,
                peak=float(np.max(abs(x))), pressure=result)


def comparison(recorded, rendered):
    if (recorded["note"] != rendered["note"]
            or recorded["pressure"] != b.envelopes(recorded["takes"], "pressure")):
        raise ValueError("recorded envelope mismatch")
    levels = rendered["pressure"]["levels"]
    if (rendered["events"] != events(recorded["note"])
            or rendered["frames"] != round(RATE*DURATION) or not 0. < rendered["peak"] < .98
            or tuple(x["shiftSeconds"] for x in levels) != b.SHIFTS
            or any(len(x["relativeDb"]) != len(b.CENTERS) for x in levels)
            or any(x["relativeDb"][0] != 0. for x in levels)
            or any(v is not None and not np.isfinite(v) for x in levels for v in x["relativeDb"])):
        raise ValueError("model alignment mismatch")
    rows = []
    for i, source in enumerate(recorded["pressure"]):
        if i == 0:
            continue
        model = [t["relativeDb"][i] for t in levels]
        observed = source["rangeDb"]
        gap = None
        if model[1] is not None and source["medianDb"] is not None:
            gap = model[1]-source["medianDb"]
        if observed is None or None in model:
            category = "unresolved"
        elif max(model) < observed[0]:
            category = "below"
        elif min(model) > observed[1]:
            category = "above"
        else:
            category = "overlap"
        rows.append(dict(seconds=source["seconds"], modelDb=model[1],
                         recordedMedianDb=source["medianDb"], modelMinusMedianDb=gap,
                         placement=category))
    return dict(note=recorded["note"], readings=rows)


def report(renders, pack_sha256, renderer_sha256):
    if [x["note"] for x in renders] != list(b.NOTES):
        raise ValueError("expected all 16 ordered register anchors")
    with ZipFile(REFERENCE) as archive:
        calibration = json.loads(archive.read("calibration.json"))
    if (calibration["role"] != "calibration" or calibration["centersSeconds"] != list(b.CENTERS)
            or calibration["shiftsSeconds"] != list(b.SHIFTS)):
        raise ValueError("unexpected calibration grid")
    rows = [comparison(ref, model) for ref, model in zip(calibration["rows"], renders, strict=True)]
    groups = []
    for lo, hi in REGISTERS:
        entries = [r for row in rows if lo <= row["note"] <= hi for r in row["readings"]]
        gaps = [r["modelMinusMedianDb"] for r in entries if r["modelMinusMedianDb"] is not None]
        groups.append(dict(notes=[lo, hi], centralCount=len(gaps),
                           meanAbsoluteDb=mean(abs(v) for v in gaps) if gaps else None,
                           meanSignedDb=mean(gaps) if gaps else None,
                           counts=dict(Counter(r["placement"] for r in entries))))
    return dict(role="calibration", sourceSha256=sha256(REFERENCE.read_bytes()).hexdigest(),
                rateHz=RATE, block=128, velocity=96, packSha256=pack_sha256,
                rendererSha256=renderer_sha256, renders=renders, comparisons=rows, groups=groups)


def measure(renderer, pack):
    identity = [sha256(path.read_bytes()).hexdigest() for path in (pack, renderer)]
    rendered = []
    for note in b.NOTES:
        x, digest = render(renderer, pack, events(note), RATE, DURATION, 128)
        rendered.append(observe(x, note, digest))
        print(f"measured {note}", flush=True)
    if identity != [sha256(path.read_bytes()).hexdigest() for path in (pack, renderer)]:
        raise ValueError("renderer or pack changed during the measurement")
    return report(rendered, *identity)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--renderer", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = measure(args.renderer, args.model)
    with args.output.open("x", encoding="utf8", newline="\n") as stream:
        json.dump(data, stream, indent=2, allow_nan=False)
        stream.write("\n")
