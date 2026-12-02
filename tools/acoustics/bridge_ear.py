"""Compare one bridge acceleration channel with co-recorded or modeled receiver pressures."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

import numpy as np

from .bridge_capture import PAIR_CENTERS_M, dry_pressure, read_trace
from .disklavier import ROOT, verified_source
from .plath import MIDI_NOTES, RATE, REGISTER_SOURCE, SOURCE, TAKES, read_take

FREQUENCIES = 440. * 2.**(-9./12.) * np.arange(1, 9)


def bridge_ear_response(data, rate, origin, frequencies=FREQUENCIES):
    """Four tapered complex observations of each physical channel at fixed frequencies."""
    width = round(.1 * rate)
    times = np.arange(width) / rate
    kernel = np.exp(-2j * np.pi * frequencies[:, None] * times) * np.hanning(width)
    windows = []
    for shift in (-.025, 0., .025):
        frames = [origin + round((.1 + shift + hop*.05) * rate) for hop in range(4)]
        parts = [data[start:start+width] for start in frames]
        if any(samples.shape != (width, 3) or not np.isfinite(samples).all() for samples in parts):
            raise ValueError("incomplete bridge/pressure observation window")
        measured = np.stack([kernel @ (samples - samples.mean(axis=0)) for samples in parts])
        acceleration = measured[:, :, 0]
        structural = np.sum(abs(acceleration)**2, axis=0)
        rows = []
        for h, f in enumerate(frequencies):
            strength = structural[h]
            power_db = float(10*np.log10(strength/structural.max())) if strength > 0 else None
            row = dict(harmonic=h+1, hz=float(f), bridgeRelativeDb=power_db)
            for ch, ear in ((1,"left"), (2,"right")):
                pressure = measured[:, h, ch]
                power = np.vdot(pressure, pressure).real
                cross = np.vdot(acceleration[:, h], pressure)
                estimate = cross / strength if strength > 0 and power > 0 else 0j
                coherence = float(np.clip(abs(cross)**2/(strength*power),0.,1.)) if strength > 0 and power > 0 else None
                row[ear] = dict(gainDb=float(20*np.log10(abs(estimate))) if estimate else None,
                                phaseRad=float(np.angle(estimate)) if estimate else None,
                                coherence=coherence, supported=bool(estimate and power_db >= -50 and coherence >= .8))
            if all(row[ear]["gainDb"] is not None for ear in ("left","right")):
                row["rightMinusLeftDb"] = row["right"]["gainDb"] - row["left"]["gainDb"]
                row["rightMinusLeftPhaseRad"] = float(np.angle(np.exp(1j*(row["right"]["phaseRad"]-row["left"]["phaseRad"]))))
            rows.append(row)
        windows.append(dict(shiftSeconds=shift, starts=frames, rows=rows))
    return windows


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--note", choices=MIDI_NOTES, default="c4")
    parser.add_argument("--raw", type=Path)
    for name in ("probe", "pack", "trace-report", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    note = MIDI_NOTES[args.note]
    source_id = SOURCE if note == 60 else REGISTER_SOURCE
    raw = args.raw or ROOT/"work/acoustic-data/raw"/source_id
    selection = {"license"} | {f"{args.note}-{take}-{ext}" for take in TAKES for ext in ("csv","txt")}
    source, assets, paths = verified_source(raw, source_id, selection)
    frequencies = FREQUENCIES * 2.**((note-60)/12.)

    result = dict(source=source_id, midiNote=note, attribution=source["license"]["attribution"], url=source["origin"]["canonicalUrl"],
                  assets={key:a["integrity"]["sha256"] for key,a in assets.items()},
                  units="gain dB re 1 Pa/(m/s^2), phase radians; positive phase with positive-exponential signal convention",
                  pack=digest(args.pack), probe=digest(args.probe), traceReport=digest(args.trace_report),
                  recordings={}, modeled={}, comparisons=[])
    for take in TAKES:
        data = read_take(take, paths, args.note)
        origin = int(np.searchsorted(data[:,0], 0.))
        result["recordings"][take] = bridge_ear_response(data[:,2:], RATE, origin, frequencies)
    frozen = json.loads(args.trace_report.read_bytes())["cases"]
    for rate in (44100,48000):
        with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
            folder = Path(tmp)
            subprocess.run([args.probe,"--bridge-line","--model",args.pack,str(rate),str(note),"80",folder],check=True)
            trace = folder/"bridge-velocity.f32le"
            assert digest(trace) == next(c["trace"] for c in frozen if (c["rate"],c["note"])==(rate,note))
            velocity = read_trace(trace)
            acceleration = np.gradient(velocity[:,note-21].astype(float)) * rate
            for layout in ("spaced-omni","xy-cardioid"):
                name = f"{rate}/{layout}"
                stereo = dry_pressure(velocity, rate, PAIR_CENTERS_M["performer"], layout=layout)
                model = bridge_ear_response(np.column_stack((acceleration,stereo)),rate,0,frequencies)
                result["modeled"][name] = model
                for h, row in enumerate(model[1]["rows"]):
                    for ear in ("left","right"):
                        real = [r[1]["rows"][h][ear] for r in result["recordings"].values()]
                        entry = dict(model=name, harmonic=h+1, ear=ear, eligible=row[ear]["supported"] and all(x["supported"] for x in real))
                        if entry["eligible"]:
                            gains = [x["gainDb"] for x in real]
                            value = row[ear]["gainDb"]
                            entry.update(recordedRangeDb=[min(gains),max(gains)], modelDb=value,
                                         outsideDb=value - float(np.clip(value,min(gains),max(gains))))
                        result["comparisons"].append(entry)
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf-8")


if __name__ == "__main__":
    main()
