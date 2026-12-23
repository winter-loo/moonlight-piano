from hashlib import sha256
import json
import math
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest

import numpy as np

from tools.acoustics import attack_trial


SCRIPT = attack_trial.BASE.with_name("touch_trial.py")
BUILD = runpy.run_path(str(SCRIPT))["build"]
ORIGINAL = runpy.run_path(str(attack_trial.BASE.with_name("attack_trial.py")))["build"]("balanced")
TUNING = json.loads(SCRIPT.with_name("touch-tuning.json").read_bytes())


def fields(pack, key):
    return [line.split("=", 1)[1] for line in pack.decode("ascii").splitlines()
            if line.startswith(key + "=")]


def indexed(pack, key):
    rows = [row.split(",") for row in fields(pack, key)]
    result = {int(row[0]): [float(x) for x in row[1:]] for row in rows}
    if len(result) != len(rows):
        raise ValueError("duplicate keyboard row")
    return result


class TouchTrial(unittest.TestCase):
    def test_midpoint_ablation_keeps_the_complete_mechanical_pack(self):
        lines = BUILD(midpoint=True).splitlines()
        self.assertEqual(lines.count(b"board_pickup=midpoint-velocity-v1"), 1)
        lines.remove(b"board_pickup=midpoint-velocity-v1")
        self.assertEqual(lines[2:], BUILD().splitlines()[2:])

    def test_only_contact_strike_line_tuning_and_damper_change(self):
        def fixed_lines(pack):
            return [row for row in pack.splitlines() if row.partition(b"=")[0] not in
                    (b"instrument_id", b"string", b"felt_linear_n_per_m", b"damper",
                     b"unloaded_tuning_cents")]

        self.assertEqual(sha256(ORIGINAL).hexdigest(), TUNING["basePackSha256"])
        candidate = BUILD()
        self.assertEqual(fixed_lines(candidate), fixed_lines(ORIGINAL))
        before, after = (indexed(pack, "string") for pack in (ORIGINAL, candidate))
        self.assertEqual(set(before), set(range(21, 109)))
        self.assertEqual(after.keys(), before.keys())
        for n, row in after.items():
            self.assertEqual(row[:3] + row[4:], before[n][:3] + before[n][4:])
            self.assertEqual(row[3] != before[n][3], 36 < n < 78)
            self.assertTrue(.08 < row[3] < .2)
        self.assertAlmostEqual(after[60][3], 1/8.23, places=11)
        old = indexed(ORIGINAL, "damper")
        new = indexed(candidate, "damper")
        self.assertEqual(old.keys(), new.keys())
        for n, (strength,) in new.items():
            self.assertEqual(strength != old[n][0], 44 < n < 72)
            self.assertTrue(.97 * old[n][0] <= strength <= old[n][0])
        self.assertAlmostEqual(new[60][0]/old[60][0], .650/.668, places=10)

    def test_light_felt_spring_tracks_register_not_velocity_or_pickup_gain(self):
        candidate = BUILD()
        strings, springs = indexed(candidate, "string"), indexed(candidate, "felt_linear_n_per_m")
        self.assertEqual(set(springs), set(range(61, 109)))
        weights = []
        for note, (k,) in sorted(springs.items()):
            cents, _, _, _, mass, _ = strings[note]
            f = 440 * 2**((note-69+cents/100)/12)
            self.assertTrue(0 < k < 1e6)
            weights.append(k / (mass * (math.pi * f)**2))
        self.assertTrue(np.all(np.diff(weights) >= -1e-10))
        np.testing.assert_allclose(weights[78-61:91-61], 1, atol=1e-10, rtol=0)
        np.testing.assert_allclose(weights[106-61:], 1.25, atol=1e-10, rtol=0)

    def test_unloaded_offsets_preserve_targets_and_every_other_key(self):
        before, after = (np.fromstring(fields(pack, "unloaded_tuning_cents")[0], sep=",")
                         for pack in (ORIGINAL, BUILD()))
        expected = np.zeros(88)
        for n, cents in TUNING["offsetCentsByMidiNote"].items():
            expected[int(n)-21] = cents
        np.testing.assert_allclose(after-before, expected, rtol=0, atol=1e-9)

    def test_writer_is_deterministic_and_does_not_clobber(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "trial.mlpiano"
            command = [sys.executable, str(SCRIPT), "--output", str(out)]
            subprocess.run(command, check=True)
            self.assertEqual(out.read_bytes(), BUILD())
            out.write_bytes(b"already exists")
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)
            self.assertEqual(out.read_bytes(), b"already exists")

    def test_upper_bands_preserve_order_and_obey_analysis_cutoff(self):
        t = np.arange(4800) / 48000
        x = np.sin(2*np.pi*440*7*t) + .5*np.sin(2*np.pi*440*8*t)
        stereo = np.stack((x, -x), axis=1)
        bands = attack_trial.spectrum(stereo, 48000, 69)["seventhEighthDb"]
        np.testing.assert_allclose(bands, 10*np.log10([.8, .2]), atol=1e-5)
        self.assertEqual(len(attack_trial.spectrum(stereo, 48000, 87)["seventhEighthDb"]), 1)
        self.assertFalse(attack_trial.spectrum(stereo, 48000, 96)["seventhEighthDb"])
