"""Translate one registered listening MIDI into Moonlight offline frame events."""
import argparse
import hashlib
import io
import json
from pathlib import Path

import mido

from .listening_midi import DEFAULT_OUTPUT, PPQ, TEMPO


def translate(filename, rate, *, receiver_mapping=None, root=DEFAULT_OUTPUT):
    if rate not in (44100, 48000):
        raise ValueError("select a supported paired replay rate: 44100 or 48000")
    manifest = json.loads((root / "manifest.json").read_bytes())
    entries = {row["file"]: row for row in manifest["files"]}
    if filename not in entries:
        raise ValueError("file is absent from the listening manifest")
    entry = entries[filename]
    data = (root / filename).read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != entry["sha256"]:
        raise ValueError("registered MIDI hash mismatch")
    receiver = filename in ("resonance-receiver-only.mid", "resonance-receiver-and-strike.mid")
    if receiver and receiver_mapping not in ("silent-key", "midi-velocity"):
        raise ValueError("choose how the receiver's MIDI velocity 1 maps on this host")
    midi = mido.MidiFile(file=io.BytesIO(data))
    if midi.type != 0 or midi.ticks_per_beat != PPQ:
        raise ValueError("unexpected MIDI track format or clock")
    tick = 0
    rows = []
    for msg in midi.tracks[0]:
        tick += msg.time
        if msg.is_meta:
            if msg.type == "set_tempo" and msg.tempo != TEMPO:
                raise ValueError("unexpected tempo in paired input")
            continue
        if msg.type == "control_change" and msg.control == 64:
            kind, note, value = "sustain", 0, msg.value
        elif msg.type in ("note_on", "note_off"):
            kind, note, value = msg.type, msg.note, msg.velocity
            if receiver and kind == "note_on" and value == 1 and receiver_mapping == "silent-key":
                kind, value = "silent_key_down", 0
        else:
            raise ValueError(f"unsupported paired event: {msg}")
        frame = (tick * rate + 500) // 1000
        rows.append(f"{frame},{kind},{note},{value / 127:.17g}")
    if len(rows) != entry["events"] or tick != entry["durationMs"]:
        raise ValueError("event count or end clock differs from registration")
    return "\n".join([f"# {filename} sha256={digest} rate={rate} durationMs={tick}",
                      f"# receiverMapping={receiver_mapping if receiver else 'none'}",
                      "# frame,type,note,value", *rows]) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("filename")
    parser.add_argument("--rate", type=int, required=True)
    parser.add_argument("--receiver-mapping", choices=("silent-key", "midi-velocity"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    text = translate(args.filename, args.rate, receiver_mapping=args.receiver_mapping)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(text.encode())
