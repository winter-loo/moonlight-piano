"""Measure releases and repeated attacks in dry and pedalled Disklavier sequences."""
import argparse
import hashlib
import json
import platform
from importlib.metadata import version
from pathlib import Path

import mido
import numpy as np
import soundfile as sf

from .disklavier import RATE, ROOT, SHIFTS, SOURCE as ISOLATED_SOURCE
from .disklavier import attack_time, isolated_capture, levels, payload_offset, selected_strikes, verified_source

SOURCE = "qmul-disklavier-repetitions"
DEPTHS = (0, 64, 96, 127)
CASES = {"c4-v96": (60, 96), "c2-v96": (36, 96), "c7-v96": (96, 96), "c4-v49": (60, 49),
         "c4-v80": (60, 80)}
ATTACK_SHIFTS_MS = (-5, 0, 5)
BEFORE_MS = (-30, -10)
AFTER_MS = (10, 30)


def read_gestures(path, selected_note=60, selected_velocity=96):
    song = mido.MidiFile(path)
    if len(song.tracks) != 1 or song.ticks_per_beat != 480:
        raise ValueError("unexpected repetition MIDI timing")
    ticks = 0
    current_cc = 0
    active = None
    groups = {}
    controls = []
    tempo = 500000
    for msg in song.tracks[0]:
        ticks += msg.time
        if msg.type == "set_tempo" and msg.tempo != tempo:
            raise ValueError("repetition MIDI tempo changed")
        if msg.type == "control_change" and msg.control == 64:
            current_cc = msg.value
            controls.append((ticks, current_cc))
        if msg.type == "note_on" and msg.velocity > 0:
            if active is not None:
                raise ValueError("expected single-key repetitions")
            active = (ticks, msg.note, msg.velocity, current_cc)
        elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
            if active is None or msg.note != active[1]:
                raise ValueError("unmatched repeated note")
            on, note, velocity, depth = active
            if (note, velocity) == (selected_note, selected_velocity):
                groups.setdefault(depth, []).append((on, ticks, velocity, msg.velocity))
            active = None
    if active is not None:
        raise ValueError("missing final release")
    for depth, events in groups.items():
        if len(events) != 15 or any(v != depth for t, v in controls if events[0][0] < t < events[-1][1]):
            raise ValueError("pedal must remain constant through the selected 15 strikes")
    return groups


def signature(events):
    origin = events[0][0]
    return [(on-origin, off-origin, strike, release) for on, off, strike, release in events]


def attack_levels(samples, frame, rate, window, fits):
    readings = []
    for shift, eligible in zip(ATTACK_SHIFTS_MS, fits, strict=True):
        if not eligible:
            readings.append(None)
            continue
        start, end = (frame + round((t + shift) * rate / 1000) for t in window)
        if not 0 <= start < end <= len(samples):
            raise ValueError("repeated-attack window outside excerpt")
        power = float(np.mean(np.square(samples[start:end], dtype=np.float64)))
        readings.append(10 * np.log10(power) if power > 0 else None)
    return readings


def level_change(new, old):
    paired = [a - b if a is not None and b is not None else None for a, b in zip(new, old, strict=True)]
    ranges = (None, None)
    if None not in paired:
        ranges = ([min(paired), max(paired)], [min(new) - max(old), max(new) - min(old)])
    return dict(byShiftDb=paired, pairedRangeDb=ranges[0], independentRangeDb=ranges[1])


def repeated_attacks(samples, first_frame, source_start, pattern, tick_seconds, rate):
    """Keep the first acoustic onset and all subsequent intervals on one clock."""
    if len(pattern) < 2 or tick_seconds <= 0 or rate <= 0:
        raise ValueError("expected repeated strikes on a positive time base")
    first_on, first_off, *_ = pattern[0]
    if first_off <= first_on:
        raise ValueError("invalid first key hold")

    def post_fits(hold):
        return [(AFTER_MS[1] + shift) / 1000 <= hold for shift in ATTACK_SHIFTS_MS]

    first_fits = post_fits((first_off - first_on) * tick_seconds)
    anchor = attack_levels(samples, first_frame, rate, AFTER_MS, first_fits)
    rows = []
    for index, (previous, current) in enumerate(zip(pattern, pattern[1:]), 2):
        prev_on, prev_off, _, prev_release = previous
        on, off, velocity, _ = current
        gap = (on - prev_off) * tick_seconds
        interval = (on - prev_on) * tick_seconds
        hold = (off - on) * tick_seconds
        if gap < 0 or hold <= 0 or interval <= 0:
            raise ValueError("invalid repeated key sequence")
        frame = first_frame + round((on - first_on) * tick_seconds * rate)
        pre_fits = [(BEFORE_MS[0] + shift) / 1000 >= -gap for shift in ATTACK_SHIFTS_MS]
        fits = post_fits(hold)
        pre = attack_levels(samples, frame, rate, BEFORE_MS, pre_fits)
        post = attack_levels(samples, frame, rate, AFTER_MS, fits)
        rows.append(dict(strike=index, intervalSeconds=interval, precedingKeyUpSeconds=gap,
                         velocity=velocity, precedingReleaseVelocity=prev_release,
                         predictedSourceFrame=source_start + frame, heldSeconds=hold,
                         preWindowFitsKeyState=pre_fits, postWindowFitsKeyState=fits,
                         preRmsDbfs=pre, postRmsDbfs=post,
                         attackMinusResidual=level_change(post, pre), attackMinusFirst=level_change(post, anchor)))
    return dict(firstPostWindowFitsKeyState=first_fits, firstAttackPostRmsDbfs=anchor, strikes=rows)


def measure(raw, case="c4-v96"):
    note, velocity = CASES[case]
    asset_ids = {"license", "repeat-dry-header", "repeat-wet-header", "repeat-dry-events", "repeat-wet-events"}
    asset_ids.update(f"repeat-{case}-cc{depth}" for depth in DEPTHS)
    source, assets, paths = verified_source(raw, SOURCE, asset_ids)
    baseline = read_gestures(paths["repeat-dry-events"], note, velocity)[0]
    played = {0: baseline, **read_gestures(paths["repeat-wet-events"], note, velocity)}
    if set(played) != set(DEPTHS):
        raise ValueError("expected all four pedal conditions")
    baseline_pattern = signature(baseline)
    tick_seconds = 0.5 / 480
    # These windows fall within the first held key and the first all-keys-up gap.
    windows = {"held": (0.10, 0.25), "released": (0.54, 0.72)}
    rows = []
    for depth in DEPTHS:
        events = played[depth]
        pattern = signature(events)
        if pattern[:14] != baseline_pattern[:14] or pattern[-1][0] != baseline_pattern[-1][0]:
            raise ValueError("repetition timings or velocities differ before the final release")
        on, off, *_ = baseline_pattern[0]
        next_on = baseline_pattern[1][0]
        if not (on*tick_seconds < windows["held"][0]+min(SHIFTS) < windows["held"][1]+max(SHIFTS)
                < off*tick_seconds < windows["released"][0]+min(SHIFTS) < windows["released"][1]+max(SHIFTS)
                < next_on*tick_seconds):
            raise ValueError("window crosses a MIDI event")
        arm = "wet" if depth else "dry"
        head = assets[f"repeat-{arm}-header"]
        base = payload_offset(paths[head["id"]].read_bytes(), head["byteRange"]["totalBytes"])
        key = f"repeat-{case}-cc{depth}"
        extent = assets[key]["byteRange"]
        offset = extent["start"]-base
        if extent["totalBytes"] != head["byteRange"]["totalBytes"] or offset % 6:
            raise ValueError("unexpected parent or frame boundary")
        start = offset//6
        command = events[0][0]*tick_seconds
        if abs(start + RATE - command*RATE) > 0.500001:
            raise ValueError("excerpt does not contain the selected MIDI sequence")
        samples, _ = sf.read(paths[key], format="RAW", endian="BIG", subtype="PCM_24", samplerate=RATE, channels=2)
        attack = attack_time(samples, command-start/RATE)
        readings = levels(samples, attack, windows)
        rows.append(dict(cc64=depth, midiFirstOnTick=events[0][0], sourceStartFrame=start,
                         audioAttackFrame=start+attack, audioMinusMidiSeconds=(start+attack)/RATE-command,
                         eventsRelativeTicks=pattern, rmsDbfs=readings,
                         repeatedAttacks=repeated_attacks(samples, attack, start, pattern, tick_seconds, RATE),
                         releasedMinusHeldDb=np.subtract(readings["released"],readings["held"]).tolist()))
    dry = np.array(rows[0]["releasedMinusHeldDb"])
    for row in rows:
        row["relativeToDryDb"] = (row["releasedMinusHeldDb"]-dry).tolist()
    return dict(source=SOURCE, attribution=source["license"]["attribution"],deposit=source["origin"]["canonicalUrl"],
                role="calibration", midiNote=note, strikeVelocity=velocity, rateHz=RATE, midiSecondsPerTick=tick_seconds,
                python=platform.python_version(), tools={k:version(k) for k in ("mido", "numpy", "soundfile")},
                rmsWindowsAfterObservedAttackSeconds=windows, shiftsSeconds=SHIFTS,
                repeatedAttackMethod=dict(beforeMs=BEFORE_MS, afterMs=AFTER_MS, shiftsMs=ATTACK_SHIFTS_MS,
                    timing="Original MIDI intervals from the first detected attack. Later acoustic arrivals are not independently aligned.",
                    scale="Stereo RMS in dBFS. Null denotes zero power, a window crossing a key event, or an undefined difference; eligibility is recorded for each shift.",
                    uncertainty="Paired ranges shift both windows together. Independent ranges allow different shifts. One take per condition."),
                matchedNoteCount=14, finalReleaseExcluded=True, eventFields=["onTick","offTick","velocity","releaseVelocity"],
                measurement="Stereo mean-square over both channels, no gain adjustment. Each condition has one recorded sequence.",
                inputSha256={k:a["integrity"]["sha256"] for k,a in assets.items()},
                analysisScriptSha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                sharedAnalysisScriptSha256=hashlib.sha256(Path(__file__).with_name("disklavier.py").read_bytes()).hexdigest(),
                rows=rows)


def compare_isolated(raw, repetition):
    note, velocity = repetition["midiNote"], repetition["strikeVelocity"]
    depths = DEPTHS if velocity == 96 else (0,)
    required = {"license", "dry-header", "dry-events"}
    if len(depths) > 1:
        required.update(("wet-header", "wet-events"))
    required.update(f"n{note}-v{velocity}-cc{depth}" for depth in depths)
    source, assets, paths = verified_source(raw, ISOLATED_SOURCE, required)
    windows = repetition["rmsWindowsAfterObservedAttackSeconds"]
    rows = []
    for rep in repetition["rows"]:
        cc = rep["cc64"]
        if cc not in depths:
            continue
        arm = "wet" if cc else "dry"
        strike = selected_strikes(paths[arm+"-events"], bool(cc), velocity, (note,))[(note, cc)]
        ticks = rep["eventsRelativeTicks"]
        start, end, note_on, note_off = ticks[0]
        seconds = repetition["midiSecondsPerTick"]
        gap_start, gap_end = windows["released"]
        isolated_hold = strike["keyOffSeconds"] - strike["keyOnSeconds"]
        if (note_on != strike["velocity"] or note_off != strike["releaseVelocity"]
                or not (windows["held"][1] + max(SHIFTS) < (end-start)*seconds
                        < gap_start + min(SHIFTS) < gap_end + max(SHIFTS)
                        < min(isolated_hold, (ticks[1][0]-start)*seconds))):
            raise ValueError("held and released windows must bracket only the first repeated key-off")
        key = f"n{note}-v{velocity}-cc{cc}"
        samples, onset, metadata = isolated_capture(strike, assets[arm+"-header"], assets[key], paths)
        readings = levels(samples, onset, windows)
        held_drop = np.subtract(readings["released"], readings["held"])
        released_drop = np.array(rep["releasedMinusHeldDb"])
        rows.append(dict(cc64=cc, isolatedStrike=metadata, repeatedHoldSeconds=(end-start)*seconds,
                         isolatedHoldSeconds=isolated_hold, isolatedRmsDbfs=readings,
                         isolatedLateMinusEarlyDb=held_drop.tolist(), repeatedLateMinusEarlyDb=released_drop.tolist(),
                         releaseMinusIsolatedDb=(released_drop-held_drop).tolist(),
                         independentShiftRangeDb=[float(min(released_drop)-max(held_drop)),
                                                  float(max(released_drop)-min(held_drop))]))
    return dict(source=ISOLATED_SOURCE, role="calibration", deposit=source["origin"]["canonicalUrl"],
                attribution=source["license"]["attribution"],
                inputSha256={k:a["integrity"]["sha256"] for k,a in assets.items()}, rows=rows,
                interpretation="Independent takes at the same strike and pedal commands. The isolated key remains held in both windows. The repeated key is released only in the later window. Window shifts quantify timing sensitivity, not between-take variability.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=ROOT/"work/acoustic-data/raw"/SOURCE)
    parser.add_argument("--case", choices=CASES, default="c4-v96")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--isolated-raw", type=Path, help="Compare to registered isolated strikes from the same piano")
    args = parser.parse_args()
    suffix = "" if args.case == "c4-v96" else "-"+args.case
    if args.output is None:
        args.output = ROOT/f"work/acoustic-analysis/reference-disklavier-repetitions{suffix}.json"
    report = measure(args.raw, args.case)
    report["command"] = ["python", "-m", "tools.acoustics.disklavier_repetitions", "--case", args.case,
                         "--raw", str(args.raw), "--output", str(args.output)]
    if args.isolated_raw is not None:
        report["isolatedComparison"] = compare_isolated(args.isolated_raw, report)
        report["command"].extend(["--isolated-raw", str(args.isolated_raw)])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2, allow_nan=False)+"\n",encoding="utf8")


if __name__ == "__main__":
    main()
