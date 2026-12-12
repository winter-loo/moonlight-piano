import copy
from io import BytesIO
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
import soundfile as sf

from tools.acoustics import disklavier_keys as keys


RATE = keys.RATE


def wave(audio, rate=RATE, subtype="PCM_16"):
    data = BytesIO()
    sf.write(data, audio, rate, format="WAV", subtype=subtype)
    return data.getvalue()


class KeyboardInputs(unittest.TestCase):
    def test_calibration_and_rights_verified_before_raw_access(self):
        directory = keys.ROOT / "data/acoustic"
        sources = json.loads((directory/"registry.json").read_bytes())
        roles = json.loads((directory/"development-splits.json").read_bytes())["roles"]
        keys.check_inputs(sources, roles)
        for name, field in ((keys.SOURCE, "dry-88"), (keys.SCALE, "dry-events"), (keys.SCALE, "dry-master")):
            bad = copy.deepcopy(roles)
            bad["crossPianoValidation"].append(f"{name}:{field}")
            with self.assertRaisesRegex(ValueError, "calibration only"):
                keys.check_inputs(sources, bad)
        record = next(s for s in sources["sources"] if s["id"] == keys.SOURCE)
        record["permittedUse"]["commercial"] = False
        files = {"registry.json": sources, "development-splits.json": {"roles": roles}}
        with patch.object(Path, "read_bytes", lambda p: json.dumps(files[p.name]).encode()), \
                patch.object(keys, "verified_source") as loader:
            with self.assertRaisesRegex(ValueError, "eligible"):
                keys.measure(Path("unavailable"))
            loader.assert_not_called()

    def test_archive_labels_and_size_checked_before_decoding(self):
        for issue in ("missing", "path", "oversize", "ok"):
            data = BytesIO()
            with ZipFile(data, "w", ZIP_DEFLATED) as archive:
                for note in keys.KEYS:
                    if note == 42 and issue == "missing":
                        continue
                    prefix = "../" if note == 43 and issue == "path" else ""
                    size = 353001 if note == 44 and issue == "oversize" else 64
                    archive.writestr(prefix + f"IS-v96-m{note}.wav", bytes(size))
            with ZipFile(data) as archive:
                if issue == "ok":
                    self.assertEqual(list(keys.member_names(archive)), list(keys.KEYS))
                else:
                    with self.assertRaises(ValueError):
                        keys.member_names(archive)

    def test_wrong_rate_channel_clock_or_encoding_is_rejected(self):
        x = np.zeros(4*RATE)
        for raw in (wave(x[:-1]), wave(x, 48000), wave(np.stack([x, x], axis=1)), wave(x, subtype="PCM_24")):
            with self.assertRaisesRegex(ValueError, "four seconds"):
                keys.decode(raw)


class KeyboardPeaks(unittest.TestCase):
    def test_signed_pitch_and_partial_guard_without_velocity_inference(self):
        t = np.arange(4*RATE)/RATE
        for note, cents in ((21, -18.), (69, 8.), (108, 24.)):
            frequency = 440*2**((note-69+cents/100)/12)
            x = .3 * (t >= .5) * (np.sin(2*np.pi*frequency*t) + .5*np.sin(4*np.pi*frequency*t))
            x[0] = -1.
            row = keys.analyze(note, wave(x))
            self.assertIsNone(row["velocity"])
            self.assertIsNone(row["holdSeconds"])
            self.assertEqual(row["railSamples"], 1)
            for window in row["windows"].values():
                result = window["partials"]
                self.assertAlmostEqual(result[0]["offsetCents"], cents, delta=1.)
                self.assertAlmostEqual(result[1]["hz"], 2*frequency, delta=.15)
                self.assertTrue(all(p["targetHz"] < .49*RATE for p in result))

    def test_ambiguous_weak_and_out_of_key_peaks_are_retained_without_offsets(self):
        t = np.arange(RATE)/RATE
        tone = lambda hz: np.sin(2*np.pi*hz*t)
        silence = keys.spectrum(np.zeros(RATE))
        for x, bg, status in ((tone(435)+tone(445), silence, "ambiguous"),
                              (tone(880), silence, "weak-or-missing"),
                              (tone(440), keys.spectrum(tone(440)), "weak-or-missing"),
                              (tone(458), silence, "outside-key")):
            peak = keys.peaks(x, 69, bg)["partials"][0]
            self.assertEqual(peak["status"], status)
            self.assertNotIn("offsetCents", peak)

    def test_full_length_mono_overlap_and_unity_gain(self):
        rng = np.random.default_rng(17)
        stereo = rng.integers(-10000, 10000, (6*RATE, 2)).astype(float)/32768
        mono = np.rint(stereo[RATE:5*RATE].mean(axis=1)*32768)/32768
        measured = keys.overlap(mono, stereo)
        self.assertEqual(measured["mean"]["offsetFromCommandFrames"], -RATE)
        self.assertEqual(measured["mean"]["differentPcm16Samples"], 0)
        self.assertGreater(measured["left"]["differentPcm16Samples"], RATE)
        self.assertGreater(keys.overlap(mono*.5, stereo)["mean"]["differentPcm16Samples"], RATE)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            keys.overlap(mono, stereo[:-1])
        with self.assertRaisesRegex(ValueError, "silent"):
            keys.overlap(mono*0, stereo)
