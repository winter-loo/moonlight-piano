"""Generate the shared MIDI stimuli for the paired piano listening tasks."""
import argparse
import hashlib
import io
import json
from pathlib import Path

import mido


DEFAULT_OUTPUT = Path(__file__).resolve().parents[2] / "fixtures/listening/paired-midi-v1"
TEMPO = 500_000
PPQ = 500  # One tick is one millisecond at this tempo.


class Gesture:
    def __init__(self, name, behavior, end_ms=None):
        self.name = name
        self.behavior = behavior
        self.events = []
        self.sections = []
        self.end_ms = end_ms
        self.pedal(0, 0)

    def section(self, time, label):
        self.sections.append({"startMs": time, "label": label})

    def key(self, on, off, note, velocity, release=64):
        self.events.append((on, mido.Message("note_on", note=note, velocity=velocity)))
        self.events.append((off, mido.Message("note_off", note=note, velocity=release)))

    def pedal(self, time, value):
        self.events.append((time, mido.Message("control_change", control=64, value=value)))

    def ramp(self, start, initial, final):
        direction = 1 if final > initial else -1
        for i, value in enumerate(range(initial + direction, final + direction, direction), 1):
            self.pedal(start + 2 * i, value)

    def encode(self):
        midi = mido.MidiFile(type=0, ticks_per_beat=PPQ)
        track = midi.add_track()
        track.append(mido.MetaMessage("set_tempo", tempo=TEMPO))
        previous = 0
        for tick, message in sorted(self.events, key=lambda e: e[0]):
            track.append(message.copy(time=tick - previous))
            previous = tick
        end = previous + 3000 if self.end_ms is None else self.end_ms
        track.append(mido.MetaMessage("end_of_track", time=end - previous))
        output = io.BytesIO()
        midi.save(file=output)
        return output.getvalue(), end


def gestures():
    anchor = Gesture("gain-anchor", "fixed-level calibration")
    for i, note in enumerate((48, 55, 60, 64, 67, 72, 67, 60)):
        start = 1000 + 1200 * i
        anchor.key(start, start + 900, note, 80)
    yield anchor

    dynamics = Gesture("touch", "touch-dependent tone")
    start = 1000
    for note in (36, 60, 84):
        dynamics.section(start, f"MIDI {note}, ascending velocity")
        for v in (8, 16, 32, 48, 64, 80, 96, 112, 127):
            dynamics.key(start, start + 600, note, v)
            start += 1400
    yield dynamics

    decay = Gesture("decay", "long-note decay")
    for i, note in enumerate((21, 60, 96)):
        start = 1000 + i * 28000
        decay.section(start, f"MIDI {note}, 22 s key hold")
        decay.key(start, start + 22000, note, 80)
    yield decay

    unison = Gesture("unison", "unison beating")
    for i, note in enumerate((57, 69, 76)):
        start = 1000 + i * 18000
        unison.section(start, f"MIDI {note}, 14 s key hold")
        unison.key(start, start + 14000, note, 80)
    yield unison

    repeats = Gesture("repetition", "repetition")
    start = 1000
    for interval in (500, 250, 125, 83):
        repeats.section(start, f"8 C4 attacks, {interval} ms apart")
        for i in range(8):
            on = start + interval * i
            repeats.key(on, on + interval // 2, 60, 80)
        start += 8 * interval + 2500
    yield repeats

    pedal = Gesture("pedal", "half-pedal and repedal")
    start = 1000
    for keys in ((60,), (48, 55, 64)):
        for depth in (0, 32, 64, 96, 127):
            pedal.section(start, f"{keys}, depth {depth}")
            if depth:
                pedal.ramp(start, 0, depth)
            for note in keys:
                pedal.key(start + 350, start + 1050, note, 80)
            if depth:
                pedal.ramp(start + 2300, depth, 0)
            start += 4500
        for gap in (None, 40, 160):
            pedal.section(start, f"{keys}, " + ("stay up" if gap is None else f"recapture after {gap} ms"))
            pedal.ramp(start, 0, 127)
            for note in keys:
                pedal.key(start + 350, start + 1050, note, 80)
            pedal.ramp(start + 1200, 127, 0)
            if gap is not None:
                pedal.ramp(start + 1454 + gap - 2, 0, 127)
                pedal.ramp(start + 2800, 127, 0)
            start += 5000
    yield pedal

    for arm in ("struck-only", "receiver-only", "receiver-and-strike"):
        resonance = Gesture("resonance-" + arm, "sympathetic resonance", end_ms=26000)
        for i, (exciter, receiver) in enumerate(((48, 60), (60, 72), (55, 74))):
            start = 1000 + i * 8000
            resonance.section(start, f"exciter {exciter}, receiver {receiver}")
            if arm != "struck-only":
                resonance.key(start, start + 6000, receiver, 1)
            if arm != "receiver-only":
                resonance.key(start + 1000, start + 1350, exciter, 96)
        yield resonance


def generate(output):
    output.mkdir(parents=True, exist_ok=True)
    entries = []
    for gesture in gestures():
        data, duration = gesture.encode()
        name = gesture.name + ".mid"
        (output / name).write_bytes(data)
        entries.append(dict(file=name, behavior=gesture.behavior, sha256=hashlib.sha256(data).hexdigest(),
                            durationMs=duration, events=len(gesture.events), sections=gesture.sections))
    manifest = dict(version=1, midiFormat=0, ticksPerQuarter=PPQ, tempoUsPerQuarter=TEMPO,
                    channel=1, velocityScale="MIDI 1.0", files=entries)
    (output / "manifest.json").write_bytes((json.dumps(manifest, indent=2) + "\n").encode())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    generate(parser.parse_args().output)
