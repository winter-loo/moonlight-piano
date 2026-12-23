import csv
from hashlib import sha256
from pathlib import Path
import runpy
import unittest

import numpy as np


FIXTURES = Path(__file__).resolve().parents[2] / "fixtures/physical-keyboard"
TRIAL = runpy.run_path(str(FIXTURES / "voicing_trial.py"))
BEFORE = runpy.run_path(str(FIXTURES / "touch_trial.py"))["build"](midpoint=True)
AFTER = TRIAL["build"]()


def modes(pack, field):
    return np.array([np.fromstring(row.split("=")[1], sep=",")
                     for row in pack.decode("ascii").splitlines() if row.startswith(field + "=")])


class VoicingTrial(unittest.TestCase):
    def test_voicing_leaves_tuning_damping_and_contact_mechanics_alone(self):
        def fixed(pack):
            return [line for line in pack.splitlines()
                    if line.partition(b"=")[0] not in
                    (b"instrument_id", b"board_mode", b"hammer_radiation_mode")]

        self.assertEqual(fixed(BEFORE), fixed(AFTER))
        contact = [modes(pack, "hammer_radiation_mode") for pack in (BEFORE, AFTER)]
        self.assertEqual(contact[0].shape, (40, 92))
        np.testing.assert_array_equal(contact[0][:, :2], contact[1][:, :2])
        np.testing.assert_array_equal(contact[0][:, 4:], contact[1][:, 4:])
        self.assertLessEqual(abs(contact[1][:, 2:4]).max(), .001)

    def test_coordinate_normalization_keeps_the_reciprocal_bridge_response(self):
        raw, projected = [modes(pack, "board_mode") for pack in (BEFORE, AFTER)]
        self.assertEqual(raw.shape, (212, 93))
        np.testing.assert_array_equal(raw[:14], projected[:14])
        np.testing.assert_array_equal(raw[:, :2], projected[:, :2])
        self.assertLessEqual(abs(projected[:, 3:]).max(), 1.)
        # Identical mass-normalized shapes preserve every pair of port products.
        np.testing.assert_allclose(raw[:, 5:]/np.sqrt(raw[:, 2:3]),
                                   projected[:, 5:]/np.sqrt(projected[:, 2:3]), rtol=2e-11)
        with TRIAL["PICKUPS"].open(newline="", encoding="ascii") as stream:
            table = np.array([[float(row["left"]), float(row["right"])]
                              for row in csv.DictReader(stream)])
        np.testing.assert_allclose(table[:198]/np.sqrt(raw[14:, 2:3]),
                                   projected[14:, 3:5]/np.sqrt(projected[14:, 2:3]), rtol=2e-11)
        np.testing.assert_allclose(table[198:], modes(AFTER, "hammer_radiation_mode")[:, 2:4],
                                   rtol=2e-11, atol=0.)

    def test_pickups_are_tied_to_their_source_and_frequency(self):
        for bad in (["board", "65", "0", "0"], ["hammer", "70", "0", "0"],
                    ["hammer", "65", "nan", "0"], ["hammer", "65", ".1", "0"]):
            with self.assertRaises(ValueError):
                TRIAL["project"]("65,.1,1,0", "hammer", bad)
        self.assertEqual(sha256(TRIAL["build"]()).hexdigest(), sha256(AFTER).hexdigest())
