import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
import soundfile as sf

from tools.acoustics.listening_gain import measure_anchor, prepare


class FixedGainTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.first = self.root / "a"
        self.second = self.root / "b"
        self.output = self.root / "series"
        self.rate = 44100
        self.wave = np.sin(2 * np.pi * 440 * np.arange(self.rate) / self.rate)
        names = ("gain-anchor", "touch", "resonance-receiver-only")
        entries = [dict(file=name + ".mid", durationMs=1000, sha256=str(i) * 64) for i, name in enumerate(names)]
        (self.root / "manifest.json").write_text(json.dumps(dict(files=entries)))
        for folder, levels in ((self.first, (.1, .04, 0)), (self.second, (.2, .03, 0))):
            folder.mkdir()
            for name, level in zip(names, levels):
                sf.write(folder / (name + ".wav"), self.wave * level, self.rate, subtype="FLOAT")

    def prepare(self, target=-28):
        return prepare(self.first, self.second, self.output, target, registration=self.root)

    def test_one_gain_per_instrument_preserves_task_dynamics_and_silence(self):
        report = self.prepare()
        arms = report["arms"]
        self.assertAlmostEqual(arms["first"]["calibration"]["gainDb"] -
                               arms["second"]["calibration"]["gainDb"], 20 * np.log10(2))
        for label, folder in (("first", self.first), ("second", self.second)):
            gain = arms[label]["calibration"]["gainLinear"]
            self.assertAlmostEqual(arms[label]["calibration"]["adjustedAnchorLufs"], -28)
            for path in folder.glob("*.wav"):
                source, _ = sf.read(path)
                output, _ = sf.read(self.output / label / path.name)
                np.testing.assert_array_equal(output, (source * gain).astype("float32"))
        with self.assertRaises(FileExistsError):
            self.prepare()

    def test_clipped_late_task_removes_partial_output(self):
        sf.write(self.second / "touch.wav", np.ones(self.rate), self.rate, subtype="PCM_16")
        with self.assertRaisesRegex(ValueError, "full-scale input"):
            self.prepare()
        self.assertFalse(self.output.exists())

    def test_gain_that_clips_task_invalidates_the_series(self):
        sf.write(self.second / "touch.wav", self.wave * .9, self.rate, subtype="FLOAT")
        with self.assertRaisesRegex(ValueError, "fixed gain reaches full scale"):
            self.prepare(-9)
        self.assertFalse(self.output.exists())

    def test_unmeasurable_anchor_and_truncated_task(self):
        sf.write(self.second / "gain-anchor.wav", self.wave * 0, self.rate, subtype="FLOAT")
        with self.assertRaisesRegex(ValueError, "unmeasurable anchor"):
            self.prepare()
        sf.write(self.second / "gain-anchor.wav", self.wave * .2, self.rate, subtype="FLOAT")
        sf.write(self.second / "touch.wav", self.wave[:-1], self.rate, subtype="FLOAT")
        with self.assertRaisesRegex(ValueError, "duration mismatch"):
            self.prepare()

    def test_anchor_absolute_gate_changes_after_gain(self):
        quiet = np.concatenate((self.wave * .0004, self.wave * .001))
        path = self.first / "gain-anchor.wav"
        sf.write(path, quiet, self.rate, subtype="FLOAT")
        calibration = measure_anchor(path, -28)
        self.assertGreater(abs(calibration["meter"]["integratedLufs"] + calibration["gainDb"] + 28), .1)
        self.assertAlmostEqual(calibration["adjustedAnchorLufs"], -28, places=2)
