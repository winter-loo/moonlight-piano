import csv
import json
import random
import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

from tools.acoustics.listening_blind import TASKS, assignment, prepare
from tools.acoustics.listening_gain import file_hash


class BlindPlaybackTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.protocol = self.root / "session-protocol.txt"
        self.protocol.write_text("Private reference and candidate identities, tasks and margins.")
        self.series = self.root / "calibrated"
        self.output = self.root / "session"
        names = ["gain-anchor", *(clip for clips in TASKS.values() for clip in clips)]
        entries = [
            {"file": n + ".mid", "sha256": f"{i:064x}", "durationMs": 10} for i, n in enumerate(names)
        ]
        manifest = self.root / "manifest.json"
        manifest.write_text(json.dumps({"files": entries}))
        report = {"midiManifestSha256": file_hash(manifest), "arms": {}}
        for j, arm in enumerate(("first", "second")):
            folder = self.series / arm
            folder.mkdir(parents=True)
            files = []
            for i, e in enumerate(entries):
                path = folder / Path(e["file"]).with_suffix(".wav")
                x = np.linspace(-0.2, 0.2, 480, dtype=np.float32)
                wave = np.column_stack((x * (i + 1) / 20, -x * (j + 1) / 4))
                if path.stem == "resonance-receiver-only":
                    wave.fill(0)
                sf.write(path, wave, 48000, subtype="FLOAT")
                meta = b"hidden-source-brand!"
                raw = bytearray(path.read_bytes()) + b"JUNK" + struct.pack("<I", len(meta)) + meta
                struct.pack_into("<I", raw, 4, len(raw) - 8)
                path.write_bytes(raw)
                files.append(
                    {
                        "stimulus": e["file"],
                        "midiSha256": e["sha256"],
                        "frames": 480,
                        "outputSha256": file_hash(path),
                    }
                )
            report["arms"][arm] = {"calibration": {"rate": 48000, "channels": 2}, "files": files}
        (self.series / "levels.json").write_text(json.dumps(report))

    def prepare(self):
        prepare(self.series, self.protocol, self.output, 2, registration=self.root)

    def test_public_files_preserve_samples_and_private_key_recovers_each_trial(self):
        self.prepare()
        public = self.output / "participant"
        private = self.output / "organizer"
        key = json.loads((private / "key.json").read_bytes())
        order = json.loads((public / "order.json").read_bytes())
        self.assertEqual(len(order), 12)
        self.assertEqual(file_hash(public / "order.json"), key["playlistSha256"])
        self.assertEqual(self.protocol.read_bytes(), (private / "preregistration").read_bytes())
        self.assertEqual({t["behavior"] for t in order[:6]}, set(TASKS))
        self.assertNotIn("first", (public / "order.json").read_text())
        self.assertNotIn("second", (public / "order.json").read_text())
        balanced = {task: [] for task in TASKS}
        for t, identity in zip(order, key["trials"]):
            self.assertEqual(t["trial"], identity["trial"])
            self.assertNotEqual(identity["A"], identity["B"])
            balanced[t["behavior"]].append(identity["A"])
            for label in ("A", "B"):
                names = list((public / t["trial"] / label).glob("*.wav"))
                self.assertEqual({p.stem for p in names}, set(TASKS[t["behavior"]]))
                for path in names:
                    source = self.series / identity[label] / path.name
                    x, rate = sf.read(path, dtype="float32")
                    y, _ = sf.read(source, dtype="float32")
                    self.assertEqual(rate, 48000)
                    np.testing.assert_array_equal(x, y)
                    self.assertEqual(file_hash(path), key["anonymousWavSha256"][identity[label]][path.stem])
                    self.assertNotIn(b"hidden-source-brand", path.read_bytes())
        self.assertTrue(all(set(s) == {"first", "second"} for s in balanced.values()))
        with (public / "responses.csv").open(newline="") as f:
            forms = list(csv.DictReader(f))
        self.assertEqual([row["trial"] for row in forms], [t["trial"] for t in order])
        self.assertTrue(all(not row["A"] and not row["B"] for row in forms))
        self.assertFalse(list(public.rglob("*anchor*")))
        self.assertEqual({p.name for p in public.rglob("*.json")}, {"order.json"})
        with self.assertRaises(FileExistsError):
            self.prepare()

    def test_randomization_and_odd_counts(self):
        a = assignment(3, random.Random(2))
        b = assignment(3, random.Random(3))
        self.assertNotEqual(a, b)
        for task in TASKS:
            orders = [arm for name, arm in a if name == task]
            self.assertEqual(len(orders), 3)
            self.assertIn(orders.count("first"), (1, 2))

    def test_individual_registered_repetitions(self):
        counts = dict.fromkeys(TASKS, 1)
        counts["pedal"] = 4
        trials = assignment(counts, random.Random(8))
        self.assertEqual(len(trials), 9)
        self.assertEqual(sum(t == ("pedal", "first") for t in trials), 2)
        for invalid in (0, None, True, {"touch": 2}):
            with self.assertRaises(ValueError):
                assignment(invalid, random.Random(8))

    def test_corrupt_source_never_publishes_a_partial_session(self):
        p = self.series / "second" / "resonance-struck-only.wav"
        p.write_bytes(p.read_bytes() + b"changed")
        with self.assertRaisesRegex(ValueError, "changed calibrated audio"):
            self.prepare()
        self.assertFalse(self.output.exists())

    def test_rejects_changed_preregistration_inputs(self):
        path = self.root / "manifest.json"
        path.write_bytes(path.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "MIDI manifest differs"):
            self.prepare()
        self.assertFalse(self.output.exists())
