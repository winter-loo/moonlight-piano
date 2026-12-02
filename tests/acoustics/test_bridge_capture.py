import math
import unittest

import numpy as np

from tools.acoustics.bridge_capture import DEPTH_M, SPACING_M, SPEED_MPS, WIDTH_M, dry_pressure


class BridgeCaptureTests(unittest.TestCase):
    def test_a_unit_velocity_step_has_two_retarded_pressure_taps_per_microphone(self):
        for rate in (44100, 48000):
            velocity = np.ones((256, 88), dtype=np.float32)
            center = (0.40, -0.2, 0.3)
            result = dry_pressure(velocity, rate, center, (1, 1))
            for channel, offset in enumerate((-SPACING_M / 2, SPACING_M / 2)):
                distance = math.hypot(center[0] + offset, center[1], center[2])
                travel = distance * rate / SPEED_MPS
                frame = math.floor(travel)
                alpha = travel - frame
                area_pressure = rate * 1.2 * WIDTH_M * DEPTH_M / (2 * math.pi * distance)
                expected = np.zeros(len(velocity))
                expected[frame:frame + 2] = area_pressure * np.array([1 - alpha, alpha])
                np.testing.assert_allclose(result[:, channel], expected, atol=1e-10)

    def test_mirroring_the_motion_and_receiver_exchanges_channels(self):
        speed = np.zeros((512, 88))
        speed[5:12, 40:65] = 1.0
        speed[22:30, 10:21] = -0.3
        for layout in ("spaced-omni", "xy-cardioid"):
            left = dry_pressure(speed, 48000, (-0.23, 0.05, 0.25), layout=layout)
            right = dry_pressure(speed[:, ::-1], 48000, (0.23, 0.05, 0.25), layout=layout)
            self.assertGreater(abs(left).max(), 0)
            np.testing.assert_allclose(left, right[:, ::-1], atol=1e-10)

    def test_coincident_pair_shares_arrival_and_obeys_cardioid_incidence(self):
        speed = np.ones((256, 88))
        distance, rate = 0.5, 48000
        center = (0, 0, distance)
        travel = distance * rate / SPEED_MPS
        frame = math.floor(travel)
        alpha = travel - frame
        for aim, cosine in [((0, 0, 0), 2**-0.5), ((0, 0, 1), -2**-0.5)]:
            pcm = dry_pressure(speed, rate, center, (1, 1), "xy-cardioid", aim)
            scale = rate * 1.2 * WIDTH_M * DEPTH_M / (2 * math.pi * distance) * (1 + cosine) / 2
            expected = np.zeros(len(speed))
            expected[frame:frame + 2] = scale * np.array([1-alpha, alpha])
            for channel in pcm.T:
                np.testing.assert_allclose(channel, expected, atol=1e-10)
