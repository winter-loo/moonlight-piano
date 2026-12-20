"""Isolate the direct and soundboard terms of the 88-key stereo pickup."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile

import numpy as np
import soundfile as sf

from . import disklavier_scale as scale
from .disklavier import ROOT, SOURCE, RATE, verified_source
from .radiation_trial import check_use


SR = 48000
CASES = ((48, 96), (52, 80), (60, 49), (60, 80), (60, 96), (64, 96), (68, 96), (72, 80), (80, 96))
WINDOWS = ((0., .05), (.10, .25), (.40, .60), (.80, .95))
OFFSETS = (-.005, 0., .005)
FIELD = "direct_pickup=bridge-slope-v1"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def controls(original, signed):
    def settings(text):
        return [line for line in text.splitlines() if not line.startswith("instrument_id=")]
    rows = settings(signed)
    if rows.count(FIELD) != 1 or [r for r in rows if r != FIELD] != settings(original):
        raise ValueError("expected only the pickup field and instrument ID to differ")
    odd, pickups = [], []
    order = 0
    gain = None
    for row in original.splitlines():
        if row.startswith("board_mode="):
            pickups.append([float(x) for x in row.split(",")[3:5]])
        elif row.startswith("board_output_gain="):
            gain = float(row.split("=")[1])
            row = "board_output_gain=0"
        elif row.startswith("partial="):
            order += 1
            if order % 2 == 0:
                row = row.split(",")[0] + ",0"
        odd.append(row)
    if gain is None or not pickups or order < 2:
        raise ValueError("missing board or partial controls")
    return ("\n".join(odd) + "\n").encode("ascii"), gain * np.asarray(pickups)


def trace(probe, pack, note, velocity, directory):
    subprocess.run([probe, "--board-field", "--model", pack, str(SR), str(note), str(velocity),
                    directory], check=True, stdout=subprocess.DEVNULL)
    sig = {name: digest(directory / name) for name in
           ("mechanics.json", "board-modes.f64le", "bridge-velocity.f32le")}
    stereo = np.fromfile(directory / "stereo.f32le", "<f4").reshape(SR, 2).astype(float)
    if not np.isfinite(stereo).all() or not stereo.any():
        raise ValueError("invalid stereo output")
    return stereo, sig


def verify_projection(original, signed, odd, board):
    # Odd is the odd-order direct pickup with the soundboard still coupled but muted.
    expected = 2 * (odd + board) - original
    error = float(np.max(np.abs(signed - expected)))
    peak = max(float(np.max(np.abs(x))) for x in (original, signed, odd, board))
    if not np.isfinite(error) or error > 4 * np.finfo(np.float32).eps * peak:
        raise ValueError("signed pickup disagrees with odd-order control")
    return error


def db_ratio(a, b):
    if a <= 0 or b <= 0:
        raise ValueError("empty measurement")
    return round(float(10 * np.log10(a / b)), 5)


def features(samples, rate, onset, offset):
    def window(i):
        a, b = (onset + round((t + offset) * rate) for t in WINDOWS[i])
        if not 0 <= a < b <= len(samples):
            raise ValueError("incomplete window")
        return samples[a:b]
    attack = window(0)
    early = np.mean(window(1)**2)
    power = np.mean(attack**2)
    return [db_ratio(power, early), db_ratio(np.max(attack**2), power),
            db_ratio(np.mean(window(2)**2), early)]


def interference(mixed, board):
    direct = mixed - board
    dry_power = np.mean(direct**2)
    board_power = np.mean(board**2)
    return [db_ratio(board_power, dry_power), db_ratio(np.mean(mixed**2), dry_power + board_power)]


def measure_case(probe, packs, pickups, key):
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp)
        (before, a), (after, b), (odd, c) = [
            trace(probe, pack, *key, base / arm) for arm, pack in packs.items()]
        if a != b or a != c:
            raise ValueError(f"mechanical state changed for {key}")
        modes = np.fromfile(base / "original/board-modes.f64le", "<f8").reshape(SR, len(pickups))
        board = modes @ pickups
        error = verify_projection(before, after, odd, board)
        windows = {}
        levels = {}
        for arm, mixed in (("original", before), ("signed", after)):
            windows[arm] = []
            for start, stop in WINDOWS:
                sl = slice(round(SR * start), round(SR * stop))
                windows[arm].append(interference(mixed[sl], board[sl]))
            pre = round(.005 * SR)
            padded = np.pad(mixed, ((pre, 0), (0, 0)))
            levels[arm] = [features(padded, SR, pre, dt) for dt in OFFSETS]
        return dict(note=key[0], velocity=key[1], motionSha256=a, maxProjectionError=error,
                    mixDb=windows, featuresDb=levels)


def references(raw):
    source, _, paths = verified_source(raw, SOURCE, {"license", "dry-master", "dry-events"})
    check_use(source)
    measured = scale.measure(raw)
    rows = {(r["midiNote"], r["velocity"]): r for r in measured["strikes"]}
    with sf.SoundFile(paths["dry-master"]) as stream:
        data = {}
        for key in CASES:
            row = rows[key]
            onset = row["observedAttackFrame"]
            if onset is None or onset + .61 * RATE >= row["keyOffSeconds"] * RATE:
                raise ValueError(f"missing held recording for {key}")
            stream.seek(onset - RATE)
            x = stream.read(2 * RATE, always_2d=True)
            data[key] = [features(x, RATE, RATE, shift) for shift in OFFSETS]
    return measured, data


def measure(probe, original, signed, raw, jobs):
    odd, pickups = controls(original.read_text("ascii"), signed.read_text("ascii"))
    source, references_db = references(raw)
    with tempfile.TemporaryDirectory() as temp:
        control = Path(temp) / "odd.mlpiano"
        control.write_bytes(odd)
        packs = dict(original=original, signed=signed, odd=control)
        hashes = {name: digest(file) for name, file in packs.items()}
        with ThreadPoolExecutor(jobs) as pool:
            tasks = [pool.submit(measure_case, probe, packs, pickups, key) for key in CASES]
            rows = [f.result() for f in tasks]
    for key, row in zip(CASES, rows):
        row["featuresDb"]["recorded"] = references_db[key]
    def values(arm):
        return np.asarray([r["featuresDb"][arm] for r in rows])
    errors = {arm: np.abs(values(arm) - values("recorded")).mean(axis=0).round(5).tolist()
              for arm in ("original", "signed")}
    return dict(source=SOURCE, attribution=source["attribution"], inputSha256=source["inputSha256"],
                packSha256=hashes, probeSha256=digest(probe), renderRateHz=SR, sourceRateHz=RATE,
                windowsSeconds=WINDOWS, mixFields=["boardMinusDirect", "mixedMinusIncoherentSum"],
                offsetSeconds=OFFSETS, featureFields=["attackMinusEarly", "attackCrest", "lateMinusEarly"],
                meanAbsoluteErrorDb=errors, cases=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", type=Path, required=True)
    parser.add_argument("--original", type=Path, required=True)
    parser.add_argument("--signed", type=Path, required=True)
    parser.add_argument("--raw", type=Path, default=ROOT / "work/acoustic-data/raw" / SOURCE)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=1)
    args = parser.parse_args()
    result = measure(args.probe, args.original, args.signed, args.raw, args.jobs)
    with args.output.open("x", encoding="utf8", newline="\n") as f:
        json.dump(result, f, indent=2, allow_nan=False)
        f.write("\n")
