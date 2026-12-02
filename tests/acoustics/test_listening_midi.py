import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import mido

from tools.acoustics.listening_midi import DEFAULT_OUTPUT, generate
from tools.acoustics.listening_replay import translate


def decode(path):
    midi = mido.MidiFile(path)
    tick = 0
    events = []
    tempos = []
    for msg in midi.tracks[0]:
        tick += msg.time
        if msg.type == "set_tempo":
            tempos.append((tick, msg.tempo))
        elif not msg.is_meta:
            events.append((tick, msg.type, tuple(msg.bytes())))
    return midi.type, midi.ticks_per_beat, tempos, tick, events


class ListeningMidi(unittest.TestCase):
    def test_offline_replay_preserves_order_values_and_sample_timing(self):
        for path in DEFAULT_OUTPUT.glob("*.mid"):
            *_, events = decode(path)
            for rate in (44100, 48000):
                text = translate(path.name, rate, receiver_mapping="midi-velocity")
                rows = [line.split(",") for line in text.splitlines() if not line.startswith("#")]
                self.assertEqual(len(rows), len(events))
                for (tick, kind, (_, number, byte)), (frame, target, note, value) in zip(events, rows):
                    self.assertLessEqual(abs(1000 * int(frame) - tick * rate), 500)
                    self.assertEqual((target, int(note)), ("sustain", 0) if kind == "control_change" else (kind, number))
                    self.assertEqual(round(float(value) * 127), byte)
        for arm in ("receiver-only", "receiver-and-strike"):
            file = f"resonance-{arm}.mid"
            with self.assertRaisesRegex(ValueError, "receiver"):
                translate(file, 48000)
            mapped = translate(file, 48000, receiver_mapping="silent-key").splitlines()
            self.assertEqual(sum(",silent_key_down," in line for line in mapped), 3)
            self.assertEqual(sum(",note_on," in line for line in mapped), 0 if arm == "receiver-only" else 3)

    def test_committed_inputs_regenerate_and_release_every_key(self):
        manifest = json.loads((DEFAULT_OUTPUT / "manifest.json").read_bytes())
        self.assertEqual(len(manifest["files"]), 9)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            generate(root)
            self.assertEqual(json.loads((root/"manifest.json").read_bytes()), manifest)
            for entry in manifest["files"]:
                path = DEFAULT_OUTPUT / entry["file"]
                self.assertEqual((root/path.name).read_bytes(), path.read_bytes())
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), entry["sha256"])
                kind, ppq, tempos, end, events = decode(path)
                self.assertEqual((kind, ppq, tempos), (0, 500, [(0, 500000)]))
                self.assertEqual((end, len(events)), (entry["durationMs"], entry["events"]))
                self.assertEqual(events[0], (0, "control_change", (0xB0, 64, 0)))
                active = set()
                pedal = 0
                for _, kind, (status, number, value) in events:
                    self.assertEqual(status & 0x0F, 0)
                    if kind == "note_on":
                        self.assertGreater(value, 0)
                        self.assertNotIn(number, active)
                        active.add(number)
                    elif kind == "note_off":
                        self.assertIn(number, active)
                        active.remove(number)
                    else:
                        self.assertEqual((kind, number), ("control_change", 64))
                        pedal = value
                self.assertEqual((active, pedal), (set(), 0))

    def test_resonance_arms_have_identical_components_and_end_clock(self):
        def arm(name):
            *_, end, events = decode(DEFAULT_OUTPUT/f"resonance-{name}.mid")
            self.assertEqual(end, 26000)
            return [e for e in events if e[1] != "control_change"]
        source = arm("struck-only")
        receiver = arm("receiver-only")
        self.assertEqual(len(source), 6)
        self.assertEqual(len(receiver), 6)
        self.assertEqual(arm("receiver-and-strike"), sorted(source + receiver))
        self.assertEqual([e[2][2] for e in receiver if e[1] == "note_on"], [1, 1, 1])
        self.assertEqual([e[0] for e in source if e[1] == "note_on"], [2000, 10000, 18000])

    def test_depth_and_repedal_controls(self):
        *_, events = decode(DEFAULT_OUTPUT/"pedal.mid")
        cc = {t: data[2] for t, kind, data in events if kind == "control_change"}
        self.assertEqual(set(cc.values()), set(range(128)))
        for start in (1000, 38500):
            for index, depth in enumerate((0, 32, 64, 96, 127)):
                release = start + index * 4500 + 1050
                self.assertEqual(cc[max(t for t in cc if t <= release)], depth)
            for i, gap in enumerate((None, 40, 160)):
                zero = start + 5 * 4500 + 5000 * i + 1454
                self.assertEqual(cc[zero], 0)
                following = [t for t in cc if zero < t < zero + 1200 and cc[t] > 0]
                if gap is None:
                    self.assertFalse(following)
                else:
                    self.assertEqual(min(following) - zero, gap)
