"""Measure every dry strike on the released Disklavier scale at the original recording gain."""
import argparse
import hashlib
import json
from pathlib import Path
import platform

import numpy as np
import soundfile as sf

from .disklavier import RATE, ROOT, SOURCE, attack_time, selected_strikes, verified_source
from .disklavier_dynamics import SHIFTS, VELOCITIES, WINDOWS as ATTACK_WINDOWS, window_features


NOTES = tuple(range(24, 105, 4))
WINDOWS = {**ATTACK_WINDOWS, "lateHold": (.54, .72), "tail": (1.25, 1.40)}


def onset_landmarks(audio, command_frame):
    step = round(.005 * RATE)
    first = command_frame - round(.25 * RATE)
    region = audio[first:command_frame + RATE]
    blocks = region[:len(region)//step*step].reshape(-1, step, 2)
    rms = np.sqrt(np.mean(blocks**2, axis=(1, 2)))
    background = np.percentile(rms[:(command_frame - first)//step], 95)
    peak = rms.max()
    readings = []
    for over_background, below_peak in ((9, 46), (12, 40), (15, 34)):
        level = max(background * 10**(over_background/20), peak * 10**(-below_peak/20))
        above = rms > level
        runs = np.flatnonzero(above[:-2] & above[1:-1] & above[2:])
        # A run at the very first block has no observable left edge.
        position = first + int(runs[0]) * step if len(runs) and runs[0] > 0 else None
        readings.append(dict(overBackgroundDb=over_background, belowPeakDb=below_peak,
                             thresholdRms=float(level), frame=position))
    return readings


def verify_ranges(path, source, parent):
    checked = {}
    with path.open("rb") as stream:
        for asset in source["assets"]:
            if "byteRange" not in asset or asset["url"].partition("?")[0] != parent["url"]:
                continue
            extent = asset["byteRange"]
            stream.seek(extent["start"])
            data = stream.read(asset["expectedBytes"])
            if (extent["totalBytes"] != parent["expectedBytes"] or len(data) != asset["expectedBytes"]
                    or hashlib.sha256(data).hexdigest() != asset["integrity"]["sha256"]):
                raise ValueError(f"range mismatch in the complete master: {asset['id']}")
            checked[asset["id"]] = asset["integrity"]["sha256"]
    return checked


def held_windows(audio, onset, key_off, *, shifts=SHIFTS):
    if onset is None:
        return {}
    windows = {}
    for label, (start, stop) in WINDOWS.items():
        readings = []
        for shift in shifts:
            lo, hi = (onset + round((t + shift) * RATE) for t in (start, stop))
            readings.append(window_features(audio[lo:hi], minimum_hz=20) if 0 <= lo < hi < key_off else None)
        windows[label] = readings
    return windows


def measure(raw, *, shifts=SHIFTS):
    source, assets, paths = verified_source(raw, SOURCE, {"license", "dry-master", "dry-events"})
    matched = verify_ranges(paths["dry-master"], source, assets["dry-master"])
    rows = []
    with sf.SoundFile(paths["dry-master"]) as stream:
        if (stream.format, stream.subtype, stream.samplerate, stream.channels) != ("AIFF", "PCM_24", RATE, 2):
            raise ValueError("unexpected complete Disklavier master format")
        for velocity in VELOCITIES:
            strikes = selected_strikes(paths["dry-events"], False, velocity, NOTES)
            for note in NOTES:
                strike = strikes[note, 0]
                first = round((strike["keyOnSeconds"] - 2) * RATE)
                stream.seek(first)
                audio = stream.read(6 * RATE, always_2d=True)
                if audio.shape != (6 * RATE, 2) or not np.isfinite(audio).all():
                    raise ValueError(f"incomplete recording at note {note}, velocity {velocity}")
                strongest = attack_time(audio, 2)
                landmarks = onset_landmarks(audio, 2 * RATE)
                key_off = round(strike["keyOffSeconds"] * RATE) - first
                for entry in landmarks:
                    entry["windows"] = held_windows(audio, entry["frame"], key_off, shifts=shifts)
                    if entry["frame"] is not None:
                        entry["frame"] += first
                rows.append(dict(**strike, observedAttackFrame=landmarks[1]["frame"], detectorReadings=landmarks,
                                 strongestRiseFrame=first + strongest,
                                 strongestRiseTailCrossesMidiRelease=bool(
                                     first + strongest + round((WINDOWS["tail"][1] + max(shifts)) * RATE)
                                     >= round(strike["keyOffSeconds"] * RATE))))
    files = ("disklavier_scale.py", "disklavier.py", "disklavier_dynamics.py")
    return dict(source=SOURCE, role="calibration", sourceUrl=source["origin"]["canonicalUrl"],
                attribution=source["license"]["attribution"], nativeRateHz=RATE, notes=NOTES, velocities=VELOCITIES,
                windowsSecondsAfterAcousticAttack=WINDOWS, shiftsSeconds=shifts, centroidBandHz=[20, 10000],
                tools=dict(python=platform.python_version(), numpy=np.__version__, soundfile=sf.__version__,
                           libsndfile=sf.__libsndfile_version__),
                onsetMethod="First of three consecutive 5-ms stereo RMS blocks above the threshold. "
                            "Background is the 95th percentile of whole blocks before MIDI onset (250 ms). "
                            "The search runs from -250 ms to +1 s. The central reading uses +12/-40 dB.",
                inputSha256={key: a["integrity"]["sha256"] for key, a in assets.items()},
                matchedDryRanges=matched,
                analysisSha256={name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
                                for name in files},
                uncertainty="One performance per commanded note and velocity. "
                            f"Window offsets in ms: {', '.join(f'{s*1000:g}' for s in shifts)}. "
                            "The microphone gain stays fixed; physical hammer speed, microphone sensitivity "
                            "and repetition variability were not measured. Unsampled keys and velocities are unknown.",
                strikes=rows)


def markdown(report):
    rows = {(r["midiNote"], r["velocity"]): r for r in report["strikes"]}
    center = report["shiftsSeconds"].index(0)
    lines = ["# Disklavier dry scale", "", report["attribution"], "",
             "Early hold is 100–250 ms after the detected acoustic attack. Late hold is 540–720 ms. "
             "A dash marks an unavailable measurement.", "",
             "| MIDI note | Early hold, dBFS at 49 / 80 / 96 | Late minus early, dB at 49 / 80 / 96 |",
             "| ---: | ---: | ---: |"]
    for note in NOTES:
        def central_levels(window):
            result = []
            for velocity in VELOCITIES:
                measurements = rows[note, velocity]["detectorReadings"][1]["windows"].get(window)
                entry = measurements[center] if measurements else None
                result.append(entry["rmsDbfs"] if entry else None)
            return result
        early, late = central_levels("earlyHold"), central_levels("lateHold")
        held = " / ".join(f"{value:.2f}" if value is not None else "—" for value in early)
        drop = " / ".join(f"{b-a:.2f}" if a is not None and b is not None else "—" for a, b in zip(early, late))
        lines.append(f"| {note} | {held} | {drop} |")
    lines.extend(["", report["uncertainty"], "", f'[Original data]({report["sourceUrl"]})', ""])
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=ROOT / "work/acoustic-data/raw" / SOURCE)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "work/acoustic-analysis")
    args = parser.parse_args()
    result = measure(args.raw)
    result["command"] = ["python", "-m", "tools.acoustics.disklavier_scale", "--raw", str(args.raw),
                         "--output-dir", str(args.output_dir)]
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "reference-disklavier-scale.json").write_text(
        json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf8")
    (args.output_dir / "reference-disklavier-scale.md").write_text(markdown(result), encoding="utf8")
