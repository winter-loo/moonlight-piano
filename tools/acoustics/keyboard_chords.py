"""Render every registered development-validation triad in a fresh instrument."""
from hashlib import sha256
from pathlib import Path
import argparse
import json
import os
import subprocess
import tempfile

import numpy as np
import soundfile as sf

from .disklavier_chords import RATE, SHIFTS, observe, score_rows
from .keyboard_replay import START, STOP, DURATION, digest, write_report


def events(row):
    lines = ["0,sustain,0,0\n"]
    for n in row["notes"]:
        lines.append(f"{START},note_on,{n},{row['velocity']/127:.17g}\n")
    for n, v in zip(row["notes"], row["releaseVelocities"], strict=True):
        lines.append(f"{STOP},note_off,{n},{v/127:.17g}\n")
    return "".join(lines).encode("ascii")


def render(renderer, pack, folder, row):
    with tempfile.TemporaryDirectory(dir=folder) as d:
        tmp = Path(d)
        score = tmp/"score.csv"
        score.write_bytes(events(row))
        subprocess.run([renderer.resolve(), "--model", pack, "--events", score,
                        "--sample-rate", str(RATE), "--block-size", "128", "--seed", str(0x4d4f4f4e),
                        "--duration", str(DURATION), "--float-reference", "--output-dir", tmp],
                       stdout=subprocess.DEVNULL, check=True,
                       creationflags=subprocess.BELOW_NORMAL_PRIORITY_CLASS if os.name == "nt" else 0)
        wav = tmp/"keyboard-float.wav"
        audio, sr = sf.read(wav, always_2d=True)
        if audio.shape != (round(RATE*DURATION), 2) or sr != RATE:
            raise ValueError("invalid dry chord render dimensions")
        return dict(row, keyOnFrame=START, keyOffFrame=STOP, scoreHash=digest(score), audioHash=digest(wav),
                    peak=float(np.max(abs(audio))), **observe(audio, START, STOP))


def check_prefix(rows):
    grid = list(score_rows())
    if len(rows) > len(grid):
        raise ValueError("too many chord renders")
    for actual, expected in zip(rows, grid):
        required = dict(expected, keyOnFrame=START, keyOffFrame=STOP,
                        scoreHash=sha256(events(expected)).hexdigest())
        if any(actual[name] != value for name, value in required.items()):
            raise ValueError("chord render schedule differs from registration")


def replay(renderer, pack, output):
    scripts = ("keyboard_chords.py", "disklavier_chords.py", "disklavier_scale.py",
               "disklavier_dynamics.py", "keyboard_replay.py")
    identity = dict(renderer=digest(renderer), pack=digest(pack), rate=RATE, seed=0x4d4f4f4e, block=128,
                    durationSeconds=DURATION, shiftsSeconds=list(SHIFTS), numpy=np.__version__,
                    soundfile=sf.__version__, libsndfile=sf.__libsndfile_version__,
                    analysis={name: digest(Path(__file__).with_name(name)) for name in scripts})
    output.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(output.read_bytes()) if output.exists() else dict(identity=identity, rows=[])
    if data["identity"] != identity:
        raise ValueError("chord inputs changed, select a new checkpoint path")
    rows = data["rows"]
    check_prefix(rows)
    for row in list(score_rows())[len(rows):]:
        rows.append(render(renderer, pack, output.parent, row))
        write_report(output, data)
        print(output.name, len(rows), row["root"], row["kind"], row["velocity"], flush=True)
    if digest(renderer) != identity["renderer"] or digest(pack) != identity["pack"]:
        raise ValueError("chord inputs changed during rendering")
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--renderer", type=Path, required=True)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    replay(args.renderer, args.pack, args.output)