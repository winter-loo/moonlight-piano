"""Measure isolated Disklavier strikes with known MIDI and fixed stereo capture."""
import argparse
import hashlib
import json
import platform
import struct
from importlib.metadata import version
from pathlib import Path

import mido
import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[2]
SOURCE = "qmul-disklavier-pedalling"
RATE = 44100
NOTES = (36, 60, 96)
DEPTHS = (0, 64, 96, 127)
WINDOWS = {"early": (0.10, 0.35), "held": (0.65, 0.90),
           "afterPedalledKeyOff": (1.20, 1.45), "beforePedalLift": (1.65, 1.90)}
SHIFTS = (-0.025, 0.0, 0.025)


def selected_strikes(path, pedalled, selected_velocity=96, selected_notes=NOTES):
    timestamp = 0.0
    notes, controls = [], []
    active = None
    for event in mido.MidiFile(path):
        timestamp += event.time
        if event.type == "control_change" and event.control == 64:
            controls.append((timestamp, event.value))
        if event.type == "note_on" and event.velocity > 0:
            if active is not None:
                raise ValueError("expected isolated notes")
            active = (event.note, event.velocity, timestamp)
        elif event.type == "note_off" or (event.type == "note_on" and event.velocity == 0):
            if active is None or active[0] != event.note:
                raise ValueError("unmatched MIDI release")
            notes.append((*active, timestamp, event.velocity))
            active = None
    if active or len(notes) != (567 if pedalled else 63):
        raise ValueError("incomplete MIDI file")
    result = {}
    for note, velocity, on, off, release_velocity in notes:
        if note not in selected_notes or velocity != selected_velocity:
            continue
        before = [(t, v) for t, v in controls if t <= on]
        t, cc = before[-1]
        if pedalled and (cc == 0 or on-t != 0.5):
            continue
        after = next(((t1, v) for t1, v in controls if t1 > on), None)
        if ((pedalled and (cc not in DEPTHS[1:] or after != (on+2, 0) or off-on != 1))
                or (not pedalled and (cc != 0 or off-on != 2 or (after and after[0] < off)))
                or release_velocity != 85):
            raise ValueError("unexpected pedal or key-release timing")
        key = (note, cc)
        if key in result:
            raise ValueError("duplicate MIDI condition")
        result[key] = dict(midiNote=note, velocity=velocity, releaseVelocity=release_velocity,
                           keyOnSeconds=on, keyOffSeconds=off, cc64=cc,
                           pedalDownSeconds=t if pedalled else None,
                           pedalUpSeconds=after[0] if pedalled else None)
    return result


def payload_offset(header, size):
    if header[:4] != b"FORM" or header[8:12] != b"AIFF" or int.from_bytes(header[4:8], "big")+8 != size:
        raise ValueError("unexpected AIFF container")
    position = 12
    frames = None
    while position + 8 <= len(header):
        kind, length = struct.unpack_from(">4sI", header, position)
        payload = position+8
        if kind == b"COMM":
            channels, frames, bits, exponent, significand = struct.unpack_from(">hIhHQ", header, payload)
            rate = significand * 2.0**(exponent-16383-63)
            if (channels, bits, rate) != (2, 24, RATE):
                raise ValueError("expected source-native stereo PCM24")
        if kind == b"SSND":
            offset, _ = struct.unpack_from(">II", header, payload)
            if frames is None or length-8-offset != frames*6:
                raise ValueError("inconsistent source frame count")
            return payload+8+offset
        position = payload + length + (length % 2)
    raise ValueError("source header lacks sound data")


def attack_time(samples, predicted):
    # Search around the MIDI command for the strongest rise in stereo RMS.
    step = round(0.005*RATE)
    lo = round((predicted-0.25)*RATE)
    hi = round((predicted+1.0)*RATE)
    segment = samples[lo:hi]
    blocks = segment[:len(segment)//step*step].reshape(-1, step, 2)
    envelope = np.sqrt(np.mean(blocks**2, axis=(1, 2)))
    index = int(np.argmax(np.diff(envelope))) + 1
    if index <= 1 or index >= len(envelope)-1:
        raise ValueError("unresolved attack within search interval")
    return lo+index*step


def levels(samples, onset_frame, windows=WINDOWS):
    values = {}
    for name, (start, end) in windows.items():
        readings = []
        for shift in SHIFTS:
            a, b = (onset_frame + round((shift+t)*RATE) for t in (start, end))
            if not 0 <= a < b <= len(samples):
                raise ValueError("incomplete level window")
            power = np.mean(samples[a:b]**2)
            readings.append(float(10*np.log10(power)))
        values[name] = readings
    return values


def verified_source(raw, source_id, asset_ids=None):
    registry = json.loads((ROOT/"data/acoustic/registry.json").read_bytes())
    source = next(s for s in registry["sources"] if s["id"] == source_id)
    assets = {a["id"]: a for a in source["assets"]}
    if asset_ids is not None:
        assets = {key: assets[key] for key in sorted(asset_ids)}
    paths = {}
    for key, asset in assets.items():
        path = raw/asset["fileName"]
        if path.stat().st_size != asset["expectedBytes"] or hashlib.sha256(path.read_bytes()).hexdigest() != asset["integrity"]["sha256"]:
            raise ValueError(f"source integrity mismatch for {key}")
        paths[key] = path
    return source, assets, paths


def isolated_capture(strike, header, asset, paths):
    size = header["byteRange"]["totalBytes"]
    base = payload_offset(paths[header["id"]].read_bytes(), size)
    extent = asset["byteRange"]
    if extent["totalBytes"] != size or extent["start"] < base or (extent["start"]-base) % 6:
        raise ValueError("invalid PCM extent")
    start = (extent["start"]-base)/(6*RATE)
    samples, _ = sf.read(paths[asset["id"]], format="RAW", endian="BIG", subtype="PCM_24", samplerate=RATE, channels=2)
    predicted = strike["keyOnSeconds"]-start
    if predicted != 2 or len(samples) != 6*RATE:
        raise ValueError("excerpt is not centered on the declared MIDI event")
    attack = attack_time(samples, predicted)
    return samples, attack, dict(**strike, asset=asset["id"], sourceStartSeconds=start,
                                 observedAttackFrame=round(start*RATE)+attack,
                                 observedAttackSeconds=start+attack/RATE, audioMinusMidiSeconds=attack/RATE-predicted)


def measure(raw):
    required = {"license", "dry-events", "dry-header", "wet-events", "wet-header"}
    required.update(f"n{note}-v96-cc{cc}" for note in NOTES for cc in DEPTHS)
    source, assets, paths = verified_source(raw, SOURCE, required)
    rows = []
    for arm in ("dry", "wet"):
        strikes = selected_strikes(paths[arm+"-events"], arm == "wet")
        header = assets[arm+"-header"]
        for (note, cc), strike in strikes.items():
            key = f"n{note}-v96-cc{cc}"
            samples, attack, row = isolated_capture(strike, header, assets[key], paths)
            rows.append(dict(**row, rmsDbfs=levels(samples, attack)))
    index = {(r["midiNote"], r["cc64"]):r for r in rows}
    contrasts = []
    for note in NOTES:
        for cc in (64, 96):
            a = index[note, cc]["rmsDbfs"]
            b = index[note, 127]["rmsDbfs"]
            contrasts.append(dict(note=note, cc64=cc, referenceCc64=127,
                changeInRelativeLateLevelDb=[(level-anchor)-(ref-ref_anchor)
                    for level, anchor, ref, ref_anchor in zip(a["beforePedalLift"], a["early"],
                                                             b["beforePedalLift"], b["early"])]))
    return dict(source=SOURCE, attribution=source["license"]["attribution"], role="calibration",
                deposit=source["origin"]["canonicalUrl"], nativeRateHz=RATE, shiftsSeconds=SHIFTS,
                windowsSecondsAfterObservedAttack=WINDOWS, python=platform.python_version(),
                tools={k:version(k) for k in ("mido", "numpy", "soundfile")},
                analysisParameters=dict(attackRmsBlockFrames=round(0.005*RATE),
                                        attackSearchSecondsFromMidi=[-0.25, 1.0],
                                        referenceWindow="early", comparisonWindow="beforePedalLift"),
                analysisScriptSha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                inputSha256={k:a["integrity"]["sha256"] for k,a in assets.items()},
                strikes=rows, matchedPedalContrasts=contrasts,
                limitations=["One recorded strike per condition. Window shifts show timing sensitivity.",
                             "Dry notes are held for two seconds; pedalled notes for one. The dry arm is descriptive after the first second.",
                             "CC64 is a command, not independently measured physical pedal or damper displacement."])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=ROOT/"work/acoustic-data/raw"/SOURCE)
    parser.add_argument("--output", type=Path, default=ROOT/"work/acoustic-analysis/reference-disklavier-pedal.json")
    args = parser.parse_args()
    report = measure(args.raw)
    report["command"] = ["python", "-m", "tools.acoustics.disklavier", "--raw", str(args.raw),
                         "--output", str(args.output)]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False)+"\n", encoding="utf8")


if __name__ == "__main__":
    main()
