from hashlib import sha256
import json
import runpy
import unittest

import numpy as np

from tools.acoustics.radiation_trial import BASE
from tools.acoustics.resonance_decay import CENTERS, RATE, SHIFTS, receiver_delta, relative_levels


TRIAL = runpy.run_path(str(BASE.with_name("radiation_trial.py")))
build = TRIAL["build"]


class ResonanceTrial(unittest.TestCase):
    def test_only_polarization_port_loss_and_board_mass_and_decay_change(self):
        before = build(unison=True, bridge_pickup=True).decode("ascii").splitlines()
        after = build(resonance=True).decode("ascii").splitlines()
        changes = set()
        for old, new in zip(before, after, strict=True):
            if old == new:
                continue
            key, old_value = old.split("=")
            new_key, new_value = new.split("=")
            self.assertEqual(key, new_key)
            changes.add(key)
            if key == "instrument_id":
                self.assertEqual(new_value, "development-88-resonance-v2")
            elif key == "course":
                a, b = (list(map(float, row.split(","))) for row in (old_value, new_value))
                self.assertTrue(36 < a[0] < 90)
                self.assertEqual(a[:4], b[:4])
                self.assertEqual(a[6], b[6])
                self.assertTrue(a[4] < b[4] <= 10 and a[5] < b[5] <= 3 and a[7] < b[7] <= 90)
                if 52 <= a[0] <= 72:
                    np.testing.assert_allclose([b[4], b[5], b[7]], [3*a[4], 2*a[5], a[7]+15])
            elif key == "unison_ports":
                ratio = np.fromstring(new_value, sep=",") / np.fromstring(old_value, sep=",")
                self.assertEqual(len(ratio), 88)
                np.testing.assert_allclose(ratio[:16], 1)
                np.testing.assert_allclose(ratio[31:52], .5)
                np.testing.assert_allclose(ratio[69:], 1)
                self.assertTrue(np.all(np.diff(ratio[:32]) <= 0))
                self.assertTrue(np.all(np.diff(ratio[51:]) >= 0))
            elif key == "board_mode":
                expected = np.fromstring(old_value, sep=",")
                expected[1] *= .65
                expected[2] /= 2
                np.testing.assert_allclose(np.fromstring(new_value, sep=","), expected, rtol=1e-10)
        self.assertEqual(changes, {"instrument_id", "course", "unison_ports", "board_mode"})

    def test_evidence_replays_the_declared_pair(self):
        folder = BASE.parents[2] / "docs/audio/evidence/full-keyboard"
        report = json.loads((folder / "resonance-decay.json").read_bytes())
        bands = json.loads((folder / "resonance-bands.json").read_bytes())
        self.assertEqual(report["rendererSha256"], bands["rendererSha256"])
        self.assertEqual(report["centersSeconds"], list(CENTERS))
        self.assertEqual(report["shiftsSeconds"], list(SHIFTS))
        for name, trial in (("baseline", False), ("trial", True)):
            row = report["models"][name]
            data = build(unison=True, bridge_pickup=True, resonance=trial)
            self.assertEqual(row["packSha256"], sha256(data).hexdigest())
            self.assertEqual(bands["packSha256"][name], row["packSha256"])
            self.assertTrue(row["disconnected"]["identicalSamples"])
            self.assertFalse(row["connected"]["identicalSamples"])
            self.assertTrue(np.all(np.isfinite(row["connected"]["residualRelativeToDriverDb"])))
            self.assertEqual(np.shape(row["relativeDb"]), (len(SHIFTS), len(CENTERS)))
            self.assertEqual([r[0] for r in row["relativeDb"]], [0]*len(SHIFTS))

    def test_windowed_stereo_power_is_gain_invariant(self):
        x = np.ones((8*RATE, 2))
        x[:, 1] *= -1
        x[3*RATE:] /= 2
        levels = relative_levels(x, 0)
        np.testing.assert_allclose(levels[:, CENTERS.index(4)], -6.0206, atol=.0001)
        np.testing.assert_allclose(relative_levels(x*4, 0), levels)
        for bad in (x[:RATE], np.zeros_like(x), x[:, 0]):
            with self.assertRaises(ValueError):
                relative_levels(bad, 0)

    def test_receiver_uses_the_waveform_difference_and_checks_disconnection(self):
        rest = np.ones((RATE*3//2, 2))
        held = rest.copy()
        held[RATE//2:] *= -1
        result = receiver_delta(rest, held, True)
        np.testing.assert_allclose(result["residualRelativeToDriverDb"], [6.0206]*3)
        self.assertEqual(receiver_delta(rest, rest, False)["residualRelativeToDriverDb"], [None]*3)
        with self.assertRaises(ValueError):
            receiver_delta(rest, held, False)
        with self.assertRaises(ValueError):
            receiver_delta(rest[:RATE], held[:RATE], True)
