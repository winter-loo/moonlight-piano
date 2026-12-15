import hashlib
import math
from itertools import product
from pathlib import Path
import tempfile
import unittest

import mido
import numpy as np

from tools.acoustics.disklavier_timing import (
    CLOCK, NOTES, OFFSETS, RATE, VELOCITIES, WET_DEPTHS, WINDOWS, Segments, clock_levels,
    compare, contrast, inspect_attack, measure_strike, parse_events, summarize,
)


def gesture(offset=0):
    key = mido.Message("note_on", note=60, velocity=80)
    pedal = mido.Message("control_change", control=64, value=96)
    if offset < 0:
        pedal.time, key.time = 2 + offset, -offset
        start = [pedal, key]
    else:
        key.time, pedal.time = 2, offset
        start = [key, pedal]
    return start + [mido.Message("note_off", note=60, velocity=85, time=1-max(offset, 0)),
                    mido.Message("control_change", control=64, value=0, time=1)]


class PedalTiming(unittest.TestCase):
    def test_parent_hashes_cover_the_reassembled_stream_in_order(self):
        with tempfile.TemporaryDirectory() as directory:
            a, b = (Path(directory) / name for name in ("first", "second"))
            a.write_bytes(b"abcd")
            b.write_bytes(b"ef")
            master = Segments([(0, 4, a), (4, 2, b)], 6)
            md5 = hashlib.md5(b"abcdef").hexdigest()
            sha = hashlib.sha256(b"abcdef").hexdigest()
            master.verify(md5, sha)
            for first, second in ((md5, "0"*64), ("0"*32, sha)):
                with self.assertRaisesRegex(ValueError, "Zenodo"):
                    master.verify(first, second)
            b.write_bytes(b"fe")
            with self.assertRaisesRegex(ValueError, "Zenodo"):
                master.verify(md5, sha)

    def test_both_event_orders_and_the_synchronous_controller(self):
        for offset in (-.5, 0, .5):
            row, = parse_events(gesture(offset))
            self.assertEqual(row["pedalOffsetSeconds"], offset)
            self.assertEqual(row["pedalDownSeconds"], 2 + offset)
            self.assertEqual((row["keyOnSeconds"], row["keyOffSeconds"], row["pedalUpSeconds"]), (2, 3, 4))
            self.assertEqual((row["velocity"], row["cc64"]), (80, 96))

    def test_incomplete_misordered_and_changed_performances_fail(self):
        seq = gesture()
        for events in (seq[:-1], [seq[0], *seq], [seq[0], seq[1], seq[1], *seq[2:]],
                       [seq[1].copy(time=2), seq[0].copy(time=0), *seq[2:]],
                       [*seq[:2], seq[2].copy(velocity=84), seq[3]],
                       [*seq[:2], seq[2].copy(note=61), seq[3]], gesture(.25),
                       [*seq[:3], seq[3].copy(time=.5)], [*seq, *seq]):
            with self.subTest(events=events), self.assertRaises(ValueError):
                parse_events(events)

    def test_contiguous_reads_and_coverage(self):
        with tempfile.TemporaryDirectory() as directory:
            parts = []
            for i, data in enumerate([b"abc", b"defgh", b"ijk"]):
                path = Path(directory) / str(i)
                path.write_bytes(data)
                parts.append((sum(p[1] for p in parts), len(data), path))
            source = Segments(parts, 11)
            self.assertEqual(source.read(1, 9), b"bcdefghij")
            self.assertEqual(source.read(8, 3), b"ijk")
            for start, length in ((-1, 1), (5, 7), (9, -1)):
                with self.assertRaises(ValueError):
                    source.read(start, length)
            for broken in (parts[:-1], parts[::-1], [parts[0], parts[0], *parts[1:]]):
                with self.assertRaises(ValueError):
                    Segments(broken, 11)
            parts[1][2].write_bytes(b"def")
            with self.assertRaises(ValueError):
                source.read(1, 9)

    def test_one_clock_keeps_pedal_noise_out_of_the_early_hold(self):
        audio = np.zeros((4*RATE, 2))
        origin = RATE + round(CLOCK * RATE)
        audio[origin:, 0] = .25
        audio[origin:, 1] = -.25
        levels = clock_levels(audio, origin)
        self.assertEqual(clock_levels(audio, RATE)["early"], [None]*3)
        for samples in levels.values():
            for value in samples:
                self.assertAlmostEqual(value, 20*math.log10(.25))
        check = inspect_attack(audio, RATE)
        self.assertFalse(check["flags"])
        self.assertAlmostEqual(check["sustainedMinusMidiSeconds"], .5, delta=.006)
        audio[RATE:origin] = .8
        self.assertIn("sustainedOffClock", inspect_attack(audio, RATE)["flags"])
        self.assertEqual(clock_levels(audio, origin), levels)

    def test_silence_or_unavailable_samples_have_no_db_value(self):
        quiet = np.zeros((3*RATE, 2))
        check = inspect_attack(quiet, RATE)
        self.assertIsNone(check["sustainedMinusMidiSeconds"])
        self.assertIsNone(check["strongestMinusMidiSeconds"])
        self.assertIn("missingSustained", check["flags"])
        self.assertEqual(clock_levels(quiet, 2*RATE)["beforePedalLift"], [None]*3)

    def test_big_endian_stereo_crosses_a_range_boundary_inside_a_sample(self):
        # Opposite channel polarities would vanish under a mono fold.
        sample = bytes.fromhex("200000e00000")
        start = round((2+CLOCK)*RATE)
        pcm = bytes(start*6) + sample * (5*RATE-start)
        with tempfile.TemporaryDirectory() as directory:
            a, b = Path(directory) / "a", Path(directory) / "b"
            end = start*6 + 1
            a.write_bytes(pcm[:end])
            b.write_bytes(pcm[end:])
            source = Segments([(0, end, a), (end, len(pcm)-end, b)], len(pcm))
            strike = measure_strike(source, 0, parse_events(gesture())[0])
            self.assertAlmostEqual(strike["correctedDbfs"]["early"][1], 20*math.log10(.25))
            self.assertIsNone(strike["rawMidiDbfs"]["early"][1])
            detected = strike["attack"]["detectorReadings"][1]["frame"]
            self.assertAlmostEqual(detected, start, delta=.006*RATE)

    def test_every_pair_uses_the_same_note_velocity_and_depth_even_after_reordering(self):
        rows = []
        for note, velocity, depth, offset in product(NOTES, VELOCITIES, WET_DEPTHS, OFFSETS):
            gain = -100 + note/2 + velocity/10 + depth/20
            levels = {window: [gain + (0 if window == "early" else 2*offset)]*3 for window in WINDOWS}
            flags = ["missingSustained"] if (note, velocity, depth, offset) == (36, 96, 64, -.5) else []
            rows.append(dict(midiNote=note, velocity=velocity, cc64=depth, pedalOffsetSeconds=offset,
                             correctedDbfs=levels, attack=dict(flags=flags)))
        pairs, summaries = compare(rows[::-1])
        self.assertEqual(len(pairs), 378)
        self.assertEqual(sum(bool(r["flags"]) for r in pairs), 2)
        self.assertEqual(len(summaries), 24)
        for row in summaries:
            self.assertEqual(row["relative"]["centralCount"], 63)
            expected = 0 if row["window"] == "early" else 2*row["pedalOffsetSeconds"]+1
            self.assertAlmostEqual(row["relative"]["centralMedianDb"], expected)
        for incomplete in (rows[:-1], rows + rows[:1], rows[1:] + rows[-1:]):
            with self.assertRaises(ValueError):
                compare(incomplete)

    def test_relative_level_is_not_a_second_gain_applied_to_the_raw_comparison(self):
        early = [-40., -39., -38.]
        ref = {"early": early, "held": [-49., -49., -49.]}
        new = {"early": [-37., -36., -35.], "held": [-47., -45., None]}
        result = contrast(new, ref)
        self.assertEqual(result["held"]["rawDb"], [2, 4, None])
        self.assertEqual(result["held"]["relativeDb"], [-1, 1, None])
        rows = [dict(midiNote=60, velocity=80, flags=[], changes=result)]
        stats = summarize(rows, "held", "relativeDb")
        self.assertEqual(stats["centralCount"], 1)
        self.assertEqual(stats["availableByShift"], [1, 1, 0])
        self.assertEqual(stats["centralMedianDb"], 1)
        self.assertEqual(stats["completeTriplets"], 0)
        self.assertIsNone(stats["largestSpanDb"])
        new["held"][-1] = -40
        rows[0]["changes"] = contrast(new, ref)
        stats = summarize(rows, "held", "relativeDb")
        self.assertEqual(stats["largestSpanDb"], 7)
        self.assertEqual(stats["signChanges"], 1)
