import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import mido
import numpy as np

from tools.acoustics import disklavier_chords as source
from tools.acoustics import keyboard_chords as keyboard


def validation_source():
    assets = [dict(id="license", role="license-evidence"),
              dict(id="chord-events", role="development-validation"),
              dict(id="chord-master", role="development-validation")]
    record = dict(id=source.SOURCE, status="product-eligible", assets=assets,
                  permittedUse=dict(commercial=True, researchEvaluation=True, modelParameterFitting=False),
                  license=dict(evidenceAssetId="license"))
    roles = dict(calibration=[], crossPianoValidation=[],
                 developmentValidation=[f"{source.SOURCE}:{a['id']}" for a in assets[1:]])
    return record, roles


class ChordEligibility(unittest.TestCase):
    def test_validation_allows_evaluation_without_fitting(self):
        source.check_split(*validation_source())

    def test_permissions_roles_and_splits_checked_before_reading_assets(self):
        for case in ("status", "commercial", "researchEvaluation", "evidence", "role", "missing",
                     "duplicate", "calibration", "crossPianoValidation"):
            with self.subTest(case=case):
                record, roles = validation_source()
                reserved = roles["developmentValidation"]
                if case == "status":
                    record["status"] = "research-only"
                elif case in ("commercial", "researchEvaluation"):
                    record["permittedUse"][case] = False
                elif case == "evidence":
                    record["license"]["evidenceAssetId"] = "chord-master"
                elif case == "role":
                    record["assets"][1]["role"] = "calibration"
                elif case == "missing":
                    reserved.pop()
                elif case == "duplicate":
                    reserved.append(reserved[0])
                else:
                    roles[case].append(reserved[-1])
                files = {"registry.json": {"sources": [record]}, "development-splits.json": {"roles": roles}}
                with patch.object(Path, "read_bytes", lambda path: json.dumps(files[path.name]).encode()), \
                        patch.object(source, "verified_source") as read_assets, \
                        patch.object(source.sf, "SoundFile") as read_audio:
                    with self.assertRaises(ValueError):
                        source.measure(Path("unused"))
                    read_assets.assert_not_called()
                    read_audio.assert_not_called()


def score():
    midi = mido.MidiFile(type=1, ticks_per_beat=480)
    track = midi.add_track()
    track.append(mido.Message("control_change", control=64, value=0, time=1440))
    gap = 480
    for velocity in (96, 80, 49):
        for root in (24, 36, 48, 60, 72, 84, 96):
            for third, fifth in ((4, 7), (3, 7), (3, 6), (4, 8)):
                notes = [root, root + third, root + fifth]
                for i, note in enumerate(notes):
                    track.append(mido.Message("note_on", note=note, velocity=velocity, time=gap if i == 0 else 0))
                for i, note in enumerate(notes):
                    track.append(mido.Message("note_off", note=note, velocity=85 if i == 0 else velocity,
                                              time=1920 if i == 0 else 0))
                gap = 3840
    track.append(mido.MetaMessage("end_of_track"))
    return midi


class ChordSchedule(unittest.TestCase):
    def test_absolute_commands_cover_every_triad_in_the_original_order(self):
        with patch.object(source.mido, "MidiFile", return_value=score()):
            rows = source.read_score("synthetic.mid")
        self.assertEqual(len(rows), 84)
        self.assertEqual([r["kind"] for r in rows], ["major", "minor", "diminished", "augmented"] * 21)
        self.assertEqual(len({n for row in rows for n in row["notes"]}), 42)
        for i, row in enumerate(rows):
            velocity = (96, 80, 49)[i // 28]
            self.assertEqual((row["index"], row["root"], row["velocity"]), (i, 24 + 12*(i//4 % 7), velocity))
            self.assertEqual(row["releaseVelocities"], [85, velocity, velocity])
            self.assertEqual(row["keyOnFrame"], 88_200 + i*264_600)
            self.assertEqual(row["keyOffFrame"], 176_400 + i*264_600)

    def test_rejects_changed_clock_pedal_and_individual_commands(self):
        for case in ("division", "tempo", "channel", "pedal", "offset", "order", "pitch", "velocity",
                     "release", "hold", "missing"):
            with self.subTest(case=case):
                midi = score()
                track = midi.tracks[0]
                if case == "division":
                    midi.ticks_per_beat = 960
                elif case == "tempo":
                    track.insert(0, mido.MetaMessage("set_tempo", tempo=600_000))
                elif case == "channel":
                    track[1].channel = 1
                elif case == "pedal":
                    track[0].value = 64
                elif case == "offset":
                    track[2].time = 1
                    track[4].time -= 1
                elif case == "order":
                    track[2], track[3] = track[3], track[2]
                elif case == "pitch":
                    track[1].note += 1
                    track[4].note += 1
                elif case == "velocity":
                    track[3].velocity = 80
                elif case == "release":
                    track[4].velocity = 96
                elif case == "hold":
                    track[4].time -= 1
                    track[7].time += 1
                else:
                    del track[-2]
                with patch.object(source.mido, "MidiFile", return_value=midi), self.assertRaises(ValueError):
                    source.read_score("synthetic.mid")

    def test_render_events_have_fixed_lead_in_and_preserve_each_release(self):
        for row in source.score_rows():
            events = keyboard.events(row).decode("ascii").splitlines()
            self.assertEqual(events[0], "0,sustain,0,0")
            parsed = [(int(frame), kind, int(note), float(value))
                      for frame, kind, note, value in (line.split(",") for line in events[1:])]
            self.assertEqual(parsed, [(13_230, "note_on", n, row["velocity"]/127) for n in row["notes"]] +
                             [(101_430, "note_off", n, v/127)
                              for n, v in zip(row["notes"], [85, row["velocity"], row["velocity"]])])
        with self.assertRaises(ValueError):
            keyboard.events(dict(row, releaseVelocities=[85, 49]))

    def test_checkpoint_requires_an_unmodified_prefix_and_event_hash(self):
        rows = [dict(r, keyOnFrame=13_230, keyOffFrame=101_430,
                     scoreHash=hashlib.sha256(keyboard.events(r)).hexdigest()) for r in source.score_rows()]
        for size in (0, 1, 57, 84):
            keyboard.check_prefix(rows[:size])
        for invalid in (rows + rows[:1], rows[1:], rows[:1] * 2, [rows[1], rows[0]]):
            with self.assertRaises(ValueError):
                keyboard.check_prefix(invalid)
        for key, value in (("keyOnFrame", 88_200), ("keyOffFrame", 101_429), ("scoreHash", "0"*64),
                           ("velocity", 49), ("notes", [24, 27, 31]), ("releaseVelocities", [96]*3)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                keyboard.check_prefix([dict(rows[0], **{key: value})])


RATE = 44_100


def tone(block=51):
    onset = RATE - RATE//4 + block*220
    audio = np.zeros((3*RATE, 2))
    audio[onset:, 0] = np.sin(np.arange(len(audio)-onset) * (2*np.pi*440/RATE))
    return audio, onset


class ChordReadings(unittest.TestCase):
    def test_detector_frames_are_absolute_but_windows_use_the_local_audio(self):
        audio, onset = tone()
        origin = 19 * RATE
        result = source.observe(audio, RATE, 3*RATE, origin)
        self.assertTrue(result["complete"])
        self.assertFalse(result["timingFlag"])
        self.assertEqual(source.SHIFTS, (-.025, -.005, 0., .005, .025))
        self.assertEqual(len(result["detectorReadings"]), 3)
        for r in result["detectorReadings"]:
            self.assertEqual(r["frame"], origin + onset)
            self.assertEqual(set(r["windows"]), {"attackBody", "earlyHold", "lateHold", "tail"})
            self.assertTrue(all(len(values) == 5 for values in r["windows"].values()))
            center = r["windows"]["earlyHold"][2]
            self.assertAlmostEqual(center["centroidHz"], 440., delta=.1)
            self.assertAlmostEqual(center["rmsDbfs"], 10*np.log10(.25), places=8)

    def test_late_but_complete_attacks_are_retained_and_flagged(self):
        for block, flag in ((60, False), (61, True)):
            audio, onset = tone(block)
            result = source.observe(audio, RATE, 3*RATE, RATE)
            self.assertEqual(result["timingFlag"], flag)
            self.assertTrue(result["complete"])
            self.assertEqual(result["detectorReadings"][1]["frame"], RATE + onset)

    def test_window_can_end_at_eof_but_must_precede_release(self):
        audio, onset = tone()
        end = onset + round(1.4 * RATE)
        for samples, release, available in ((audio[:end], 3*RATE, 3), (audio[:end-1], 3*RATE, 2), (audio, end, 2)):
            result = source.observe(samples, RATE, release)
            self.assertFalse(result["complete"])
            self.assertFalse(result["timingFlag"])
            for detector in result["detectorReadings"]:
                tail = detector["windows"]["tail"]
                self.assertEqual([r is not None for r in tail], [True]*available + [False]*(5-available))

    def test_missing_landmarks_do_not_become_silent_measurements(self):
        result = source.observe(np.zeros((2*RATE, 2)), RATE, 3*RATE)
        self.assertFalse(result["complete"])
        self.assertTrue(result["timingFlag"])
        for detector in result["detectorReadings"]:
            self.assertIsNone(detector["frame"])
            self.assertEqual(detector["windows"], {})

    def test_incomplete_search_invalid_channels_and_nonfinite_samples_are_rejected(self):
        audio, _ = tone()
        for samples, command in ((audio, RATE//4-1), (audio[:2*RATE-1], RATE), (audio[:, 0], RATE),
                                 (audio[:, :1], RATE), (np.full((2*RATE, 2), np.nan), RATE)):
            with self.assertRaises(ValueError):
                source.observe(samples, command, 3*RATE)
