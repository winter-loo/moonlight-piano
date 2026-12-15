"""Prepare one brand-hidden paired playback session from a fixed-gain series."""

import argparse
import csv
import json
import os
import secrets
import shutil
import struct
import tempfile
from pathlib import Path

import soundfile as sf

from .listening_gain import file_hash
from .listening_midi import DEFAULT_OUTPUT

TASKS = {
    "touch": ("touch",),
    "decay": ("decay",),
    "unison": ("unison",),
    "repetition": ("repetition",),
    "pedal": ("pedal",),
    "resonance": ("resonance-struck-only", "resonance-receiver-only", "resonance-receiver-and-strike"),
}


def assignment(repetitions, rng):
    counts = dict.fromkeys(TASKS, repetitions) if isinstance(repetitions, int) else repetitions
    if (
        not isinstance(counts, dict)
        or set(counts) != set(TASKS)
        or any(type(n) is not int or n < 1 for n in counts.values())
    ):
        raise ValueError("each of the six tasks needs a positive repetition count")
    rounds = [[] for _ in range(max(counts.values()))]
    for task, count in counts.items():
        first = ["first", "second"] * (count // 2)
        if count % 2:
            first.append(rng.choice(("first", "second")))
        rng.shuffle(first)
        for trials, arm in zip(rounds, first):
            trials.append((task, arm))
    for trials in rounds:
        rng.shuffle(trials)
    return [trial for trials in rounds for trial in trials]


def write_anonymous_wave(source, dest, rate, channels, frames):
    # A minimal IEEE-float WAV keeps original sample values and omits source metadata.
    size = frames * channels * 4
    with sf.SoundFile(source) as audio:
        if (audio.subtype, audio.samplerate, audio.channels, len(audio)) != (
            "FLOAT",
            rate,
            channels,
            frames,
        ):
            raise ValueError(f"invalid fixed-gain WAV: {source}")
        with dest.open("xb") as out:
            out.write(
                struct.pack(
                    "<4sI4s4sIHHIIHH4sII4sI",
                    b"RIFF",
                    48 + size,
                    b"WAVE",
                    b"fmt ",
                    16,
                    3,
                    channels,
                    rate,
                    rate * channels * 4,
                    channels * 4,
                    32,
                    b"fact",
                    4,
                    frames,
                    b"data",
                    size,
                )
            )
            for block in audio.blocks(blocksize=65536, dtype="float32", always_2d=True):
                out.write(block.astype("<f4", copy=False).tobytes())


def fixed_gain_sources(series, registration):
    levels_bytes = (series / "levels.json").read_bytes()
    levels = json.loads(levels_bytes)
    manifest = registration / "manifest.json"
    if levels["midiManifestSha256"] != file_hash(manifest):
        raise ValueError("MIDI manifest differs from the fixed-gain series")
    entries = {e["file"]: e for e in json.loads(manifest.read_bytes())["files"]}
    records = {}
    formats = []
    for arm in ("first", "second"):
        source = levels["arms"][arm]
        calibration = source["calibration"]
        formats.append((calibration["rate"], calibration["channels"]))
        files = {r["stimulus"]: r for r in source["files"]}
        if set(files) != set(entries) or len(files) != len(source["files"]):
            raise ValueError("incomplete or duplicate fixed-gain stimuli")
        for name, entry in entries.items():
            row = files[name]
            frames = (entry["durationMs"] * calibration["rate"] + 500) // 1000
            if row["midiSha256"] != entry["sha256"] or row["frames"] != frames:
                raise ValueError(f"registered stimulus mismatch: {name}")
        if file_hash(series / arm / "gain-anchor.wav") != files["gain-anchor.mid"]["outputSha256"]:
            raise ValueError(f"changed fixed-gain anchor: {arm}")
        records[arm] = files
    if formats[0] != formats[1]:
        raise ValueError("mismatched arm formats")
    return records, formats[0], levels_bytes


def prepare(series, protocol, output, repetitions, *, registration=DEFAULT_OUTPUT, listener=None, playing=False):
    schedule = assignment(repetitions, secrets.SystemRandom())
    if output.exists():
        raise FileExistsError(output)
    if playing and not listener:
        raise ValueError("playing sessions require a participant")
    prefix = f"{secrets.token_hex(12)}-" if listener else ""
    protocol_digest = file_hash(protocol)
    if not protocol.stat().st_size:
        raise ValueError("empty preregistration")
    records, (rate, channels), levels_bytes = fixed_gain_sources(series, registration)

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp) / "session"
        public = stage / "participant"
        private = stage / "organizer"
        private.mkdir(parents=True)
        public.mkdir()
        sources = {}
        trials = []
        key = []
        for index, (task, first_arm) in enumerate(schedule, 1):
            trial = f"{prefix}trial-{index:03d}"
            second_arm = "second" if first_arm == "first" else "first"
            key.append({"trial": trial, "A": first_arm, "B": second_arm})
            trials.append({"trial": trial, "behavior": task, "clips": [] if playing else list(TASKS[task])})
            if playing:
                continue
            for label, arm in (("A", first_arm), ("B", second_arm)):
                folder = public / trial / label
                folder.mkdir(parents=True)
                for clip in TASKS[task]:
                    tag = (arm, clip)
                    dest = folder / f"{clip}.wav"
                    if tag in sources:
                        try:
                            os.link(sources[tag], dest)
                        except OSError:
                            shutil.copyfile(sources[tag], dest)
                    else:
                        source = series / arm / dest.name
                        expected = records[arm][clip + ".mid"]
                        if file_hash(source) != expected["outputSha256"]:
                            raise ValueError(f"changed calibrated audio: {source}")
                        write_anonymous_wave(source, dest, rate, channels, expected["frames"])
                        if file_hash(source) != expected["outputSha256"]:
                            raise ValueError(f"calibrated audio changed while reading: {source}")
                        sources[tag] = dest
        with (public / "responses.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            writer.writerow(("trial", "behavior", "A", "B", "observations"))
            writer.writerows((t["trial"], t["behavior"], "", "", "") for t in trials)
        (public / "order.json").write_text(json.dumps(trials, indent=2) + "\n", encoding="utf-8")
        (private / "levels.json").write_bytes(levels_bytes)
        shutil.copyfile(protocol, private / "preregistration")
        if file_hash(private / "preregistration") != protocol_digest:
            raise ValueError("preregistration changed during packaging")
        sealed = {
            "preregistrationSha256": protocol_digest,
            "levelsSha256": file_hash(private / "levels.json"),
            "playlistSha256": file_hash(public / "order.json"),
            "trials": key,
            "anonymousWavSha256": {
                arm: {clip: file_hash(path) for (a, clip), path in sources.items() if a == arm}
                for arm in ("first", "second")
            },
        }
        if listener:
            sealed.update(listener=listener, mode="playing" if playing else "playback")
        (private / "key.json").write_text(json.dumps(sealed, indent=2) + "\n", encoding="utf-8")
        stage.rename(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("series", type=Path)
    parser.add_argument("--protocol", type=Path, required=True)
    parser.add_argument(
        "--repetitions",
        type=json.loads,
        required=True,
        help="one positive integer or a JSON object giving the count for each task",
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    prepare(args.series, args.protocol, args.output, args.repetitions)
