import runpy
import unittest

import numpy as np

from tools.acoustics.bridge_pickup import controls, features, interference, verify_projection
from tools.acoustics.radiation_trial import BASE


build = runpy.run_path(str(BASE.with_name("radiation_trial.py")))["build"]


class BridgePickup(unittest.TestCase):
    def test_control_mutes_only_even_orders_and_board_readout(self):
        old = build(unison=True).decode()
        new = build(unison=True, bridge_pickup=True).decode()
        odd, pickups = controls(old, new)
        self.assertEqual(pickups.shape, (14, 2))
        self.assertIn("board_output_gain=0\n", odd.decode())
        count = 0
        for a, b in zip(old.splitlines(), odd.decode().splitlines(), strict=True):
            if a.startswith("partial="):
                count += 1
                if count % 2 == 0:
                    self.assertEqual(b, a.split(",")[0] + ",0")
                    continue
            if not a.startswith("board_output_gain="):
                self.assertEqual(a, b)
        self.assertEqual(count, 16)
        with self.assertRaises(ValueError):
            controls(old, new.replace("board_output_gain=0.34", "board_output_gain=0.68"))
        with self.assertRaises(ValueError):
            controls(old, old)

    def test_motion_independent_projection(self):
        odd, even, board = np.random.default_rng(1).normal(size=(3, 128, 2))
        before = odd + even + board
        after = odd - even + board
        f32 = lambda x: x.astype(np.float32).astype(float)
        self.assertLess(verify_projection(f32(before), f32(after), f32(odd), board), 1e-6)
        with self.assertRaises(ValueError):
            verify_projection(before, before, odd, board)

    def test_coherent_sum_and_opposition(self):
        direct = np.ones((8, 2))
        board = 0.5 * direct
        np.testing.assert_allclose(interference(direct + board, board),
                                   [-6.0206, 10 * np.log10(2.25 / 1.25)], atol=1e-5)
        np.testing.assert_allclose(interference(direct - board, -board),
                                   [-6.0206, 10 * np.log10(0.25 / 1.25)], atol=1e-5)

    def test_levels_use_stereo_power_and_ignore_global_gain(self):
        x = np.ones((1000, 2))
        x[:, 1] *= -1
        x[:50] *= 2
        x[400:600] *= 0.5
        self.assertEqual(features(x, 1000, 0, 0), [6.0206, 0, -6.0206])
        self.assertEqual(features(x, 1000, 0, 0), features(x * 3, 1000, 0, 0))
        with self.assertRaises(ValueError):
            features(x[:500], 1000, 0, 0)
