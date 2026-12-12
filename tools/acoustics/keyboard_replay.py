"""Render the registered dry Disklavier scale with the full physical keyboard."""
from hashlib import sha256
from itertools import product
from pathlib import Path
import json
import os
import subprocess
import tempfile

import numpy as np
import soundfile as sf

from .disklavier import RATE, ROOT, SOURCE
from .disklavier_scale import NOTES, VELOCITIES, held_windows, measure, onset_landmarks

SHIFTS = (-.025, -.005, 0., .005, .025)
BASE_PACK = ROOT / "fixtures/physical-keyboard/full-keyboard.mlpiano"
ASSETS = {"dry-events", "dry-master", "license"}
START = round(.3 * RATE)
STOP = START + 2 * RATE
DURATION = 2.4


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def write_report(path, report):
    data = (json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        handle.write(data)
    Path(handle.name).replace(path)


def calibration(raw):
    """Check the role and rights before accessing the three pinned assets."""
    inputs = ROOT / "data/acoustic"
    roles = json.loads((inputs / "development-splits.json").read_bytes())["roles"]
    registry = json.loads((inputs / "registry.json").read_bytes())
    source = next(s for s in registry["sources"] if s["id"] == SOURCE)
    rights = source["permittedUse"]
    if (source["status"] != "product-eligible" or not rights["commercial"]
            or not rights["modelParameterFitting"] or source["license"]["evidenceAssetId"] != "license"):
        raise ValueError("source is ineligible for commercial fitting")
    for asset in ASSETS - {"license"}:
        identifier = f"{SOURCE}:{asset}"
        if (roles["calibration"].count(identifier) != 1
                or any(identifier in roles[role] for role in ("developmentValidation", "crossPianoValidation"))):
            raise ValueError(f"expected a calibration-only asset: {asset}")
    return measure(raw, shifts=SHIFTS)


def score(note, velocity):
    return (f"0,sustain,0,0\n{START},note_on,{note},{velocity/127:.17g}\n"
            f"{STOP},note_off,{note},{85/127:.17g}\n").encode("ascii")


def render_strike(renderer, pack, note, velocity, folder):
    with tempfile.TemporaryDirectory(dir=folder) as name:
        directory = Path(name)
        events = directory / "strike.csv"
        events.write_bytes(score(note, velocity))
        subprocess.run([renderer.resolve(), "--model", pack, "--events", events,
                        "--sample-rate", str(RATE), "--block-size", "128", "--duration", str(DURATION),
                        "--float-reference", "--output-dir", directory],
                       check=True, stdout=subprocess.DEVNULL,
                       creationflags=subprocess.BELOW_NORMAL_PRIORITY_CLASS if os.name == "nt" else 0)
        wav = directory / "keyboard-float.wav"
        pcm, rate = sf.read(wav, always_2d=True)
        if pcm.shape != (round(DURATION * RATE), 2) or rate != RATE or not np.isfinite(pcm).all():
            raise ValueError(f"invalid render at {note}/{velocity}")
        landmarks = onset_landmarks(pcm, START)
        for entry in landmarks:
            entry["windows"] = held_windows(pcm, entry["frame"], STOP, shifts=SHIFTS)
        return dict(note=note, velocity=velocity, keyOnFrame=START, keyOffFrame=STOP,
                    scoreHash=digest(events), audioHash=digest(wav), detectorReadings=landmarks)


def replay(renderer, pack, output):
    """Checkpoint complete strikes. Resume only the same renderer, pack and estimator."""
    files = ("keyboard_replay.py", "disklavier_scale.py", "disklavier_dynamics.py")
    identity = dict(renderer=digest(renderer), pack=digest(pack), rate=RATE, block=128,
                    durationSeconds=DURATION, shiftsSeconds=list(SHIFTS),
                    analysis={f: digest(Path(__file__).with_name(f)) for f in files},
                    numpy=np.__version__, soundfile=sf.__version__, libsndfile=sf.__libsndfile_version__)
    data = json.loads(output.read_bytes()) if output.exists() else dict(identity=identity, strikes=[])
    if data["identity"] != identity:
        raise ValueError("existing dry replay inputs differ, select a new output directory")
    rows = data["strikes"]
    grid = list(product(VELOCITIES, NOTES))
    if [(r["velocity"], r["note"]) for r in rows] != grid[:len(rows)]:
        raise ValueError("invalid replay checkpoint order")
    for row in rows:
        if row["scoreHash"] != sha256(score(row["note"], row["velocity"])).hexdigest():
            raise ValueError("unexpected event hash in checkpoint")
    for velocity, note in grid[len(rows):]:
        rows.append(render_strike(renderer, pack, note, velocity, output.parent))
        write_report(output, data)
        print(output.name, len(rows), note, velocity, flush=True)
    if digest(renderer) != identity["renderer"] or digest(pack) != identity["pack"]:
        raise ValueError("render inputs changed during replay")
    return data
