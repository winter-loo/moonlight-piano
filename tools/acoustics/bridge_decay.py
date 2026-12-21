"""Measure bridge and stereo decay at the same trigger on one concert grand."""
import argparse
import json
from pathlib import Path

import numpy as np

from . import plath
from .disklavier import ROOT, verified_source
from .radiation_trial import check_use


OCTAVES = "plath-concert-grand-octaves"
NOTES = (21, *range(24, 109, 6))
CENTERS = (.2, *(i/2 for i in range(1, 10)))
SHIFTS = (-.025, 0., .025)
BACKGROUND = (-.27, -.15)
MARGIN_DB = 6.
WINDOW = .2


def location(note):
    if note not in NOTES:
        raise ValueError("unexpected measurement note")
    if note in plath.MIDI_NOTES.values():
        slug = next(k for k, v in plath.MIDI_NOTES.items() if v == note)
        return (plath.SOURCE if slug == "c4" else plath.REGISTER_SOURCE), slug
    return OCTAVES, f"n{note}"


def measurements(raw):
    selected = {}
    for note in NOTES:
        source, key = location(note)
        selected.setdefault(source, {"license"}).update(
            f"{key}-{t}-{ext}" for t in plath.TAKES for ext in ("txt", "csv"))
    split = json.loads((ROOT / "data/acoustic/development-splits.json").read_bytes())
    calibration = set(split["roles"]["calibration"])
    inputs, paths = {}, {}
    for name, ids in selected.items():
        source, assets, paths[name] = verified_source(raw / name, name, ids)
        check_use(source)
        if any(f"{name}:{k}" not in calibration for k in ids - {"license"}):
            raise ValueError("unexpected asset split")
        inputs[name] = dict(attribution=source["license"]["attribution"],
                            deposit=source["origin"]["canonicalUrl"],
                            sha256={k: a["integrity"]["sha256"] for k, a in assets.items()})
    return inputs, paths


def trace(samples, rate, onset, *, recorded):
    """Combine channels in the power domain. Keep raw levels even near the floor."""
    if (samples.ndim != 2 or samples.shape[1] not in (1, 2)
            or rate <= 0 or not np.isfinite(samples).all()):
        raise ValueError("expected finite bridge or stereo samples")
    power = np.mean(samples.astype(np.float64)**2, axis=1)

    def measure(start, stop):
        a, b = onset + round(rate*start), onset + round(rate*stop)
        if a < 0 or b > len(power) or a >= b:
            return None
        return float(np.mean(power[a:b])**.5)

    background = measure(*BACKGROUND) if recorded else None
    if recorded and background is None:
        raise ValueError("missing pre-trigger background")
    limit = 0. if background is None else background * 10**(MARGIN_DB/20)
    early = [measure(i*.01, (i+1)*.01) for i in range(10)]
    if None in early:
        raise ValueError("incomplete first 100 ms")
    peaks = int(np.argmax(early))
    levels = []
    for shift in SHIFTS:
        rms = [measure(c+shift-WINDOW/2, c+shift+WINDOW/2) for c in CENTERS]
        valid = [value is not None and value > limit for value in rms]
        db = [float(20*np.log10(value/rms[0])) if valid[0] and good else None
              for value, good in zip(rms, valid, strict=True)]
        levels.append(dict(shiftSeconds=shift, rms=rms, valid=valid, relativeDb=db))
    return dict(backgroundRms=background, first100msRmsBy10ms=early,
                strongestEarlyBinMs=[10*peaks, 10*(peaks+1)], levels=levels)


def take(note, number, files):
    source, key = location(note)
    data = plath.read_take(number, files[source], key)
    onset = int(np.searchsorted(data[:, 0], 0.))
    if onset != 14336:
        raise ValueError("missing acquisition trigger")
    return dict(note=note, take=number, source=source, key=key,
                bridge=trace(data[:, 2:3], plath.RATE, onset, recorded=True),
                pressure=trace(data[:, 3:5], plath.RATE, onset, recorded=True))


def envelopes(rows, channel):
    """Summarize all three takes and all alignments. Never drop a quiet strike."""
    if (len(rows) != len(plath.TAKES) or {r["take"] for r in rows} != set(plath.TAKES)
            or len({r["note"] for r in rows}) != 1):
        raise ValueError("expected three distinct strikes of one note")
    levels = [r[channel]["levels"] for r in rows]
    for values in levels:
        if (tuple(v["shiftSeconds"] for v in values) != SHIFTS
                or any(len(v["relativeDb"]) != len(CENTERS) for v in values)):
            raise ValueError("incomplete measurement grid")
    result = []
    for i, center in enumerate(CENTERS):
        all_db = [v["relativeDb"][i] for group in levels for v in group]
        central = [group[1]["relativeDb"][i] for group in levels]
        result.append(dict(seconds=center, available=sum(v is not None for v in all_db),
                           medianDb=None if None in central else float(np.median(central)),
                           rangeDb=None if None in all_db else [min(all_db), max(all_db)]))
    return result


def report(raw):
    inputs, files = measurements(raw)
    rows = []
    for note in NOTES:
        takes = [take(note, t, files) for t in plath.TAKES]
        rows.append(dict(note=note, takes=takes, pressure=envelopes(takes, "pressure"),
                         bridge=envelopes(takes, "bridge")))
    return dict(role="calibration", inputs=inputs, sampleRateHz=plath.RATE,
                channels=dict(bridge="acceleration in m/s^2 at one bridge sensor",
                              pressure="HSU 3.2 binaural Pa, mean square across ears"),
                origin="PROD07 acquisition trigger, no matched MIDI velocity or release time",
                centersSeconds=CENTERS, windowSeconds=WINDOW, shiftsSeconds=SHIFTS,
                backgroundSeconds=BACKGROUND, aboveBackgroundDb=MARGIN_DB, rows=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=ROOT/"work/acoustic-data/raw")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    results = report(args.raw)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(results, indent=2, allow_nan=False)+"\n", encoding="utf8")


if __name__ == "__main__":
    main()
