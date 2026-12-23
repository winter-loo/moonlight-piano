import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from tools.acoustics.radiation_trial import BASE, check_use, spectrum


SCRIPT = BASE.with_name("radiation_trial.py")
TRIAL = runpy.run_path(str(SCRIPT))


class RadiationTrial(unittest.TestCase):
    def test_only_readout_and_felt_change(self):
        original = BASE.read_text(encoding="ascii").splitlines()
        candidate = TRIAL["build"]().decode("ascii").splitlines()
        self.assertEqual(len(original), len(candidate))
        orders = 0
        changed = []
        for before, after in zip(original, candidate):
            field, _, old = before.partition("=")
            key, _, new = after.partition("=")
            self.assertEqual(field, key)
            if field == "partial":
                orders += 1
                decay, weight = new.split(",")
                self.assertEqual(decay, old.split(",")[0])
                self.assertTrue(0 < float(weight) <= 4)
            elif field == "felt":
                note, k, d = map(float, old.split(","))
                n, new_k, new_d = map(float, new.split(","))
                self.assertEqual(note, n)
                if note >= 84:
                    self.assertEqual(before, after)
                else:
                    changed.append(note)
                    ratio = new_k / k
                    self.assertAlmostEqual(new_d / d, ratio**0.75)
                    self.assertTrue(1 < ratio <= 16)
            elif field not in {"instrument_id", "output_gain", "board_output_gain"}:
                self.assertEqual(before, after)
        self.assertEqual(orders, 16)
        self.assertEqual(changed, list(range(21, 84)))

    def test_reject_drift_or_existing_output(self):
        with patch.object(Path, "read_text", return_value="changed"):
            with self.assertRaises(ValueError):
                TRIAL["build"]()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "trial.mlpiano"
            cmd = [sys.executable, SCRIPT, "--output", path]
            subprocess.run(cmd, check=True)
            self.assertEqual(path.read_bytes(), TRIAL["build"]())
            path.write_bytes(b"existing")
            self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
            self.assertEqual(path.read_bytes(), b"existing")

    def test_recorded_pack_matches_generator(self):
        report = BASE.parents[2] / "docs/audio/evidence/full-keyboard/radiation-trial.json"
        evidence = json.loads(report.read_bytes())
        self.assertEqual(evidence["packSha256"]["trial"], hashlib.sha256(TRIAL["build"]()).hexdigest())
        self.assertEqual(evidence["packSha256"]["baseline"], TRIAL["BASE_HASH"])

    def test_spectrum_preserves_opposite_channels(self):
        t = np.arange(19200) / 48000
        x = np.sin(2*np.pi*500*t) + 2*np.sin(2*np.pi*2000*t)
        result = spectrum(np.column_stack((x, -x)), 48000)
        self.assertAlmostEqual(result["centroidHz"], 1700, places=4)
        self.assertAlmostEqual(result["above1kPercent"], 80, places=4)
        with self.assertRaises(ValueError):
            spectrum(np.zeros((19200, 2)), 48000)

    def test_reject_evaluation_only_source(self):
        with self.assertRaises(ValueError):
            check_use(dict(status="product-eligible", permittedUse=dict(
                commercial=True, modelParameterFitting=False)))
