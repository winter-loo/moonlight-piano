import math
import unittest

import numpy as np

from tools.acoustics.bridge_capture import DEPTH_M, SPACING_M, SPEED_MPS, WIDTH_M, dry_pressure, moving_pressure


class BridgeCaptureTests(unittest.TestCase):
    def test_moving_receiver_matches_fixed_endpoints_through_sustained_motion(self):
        velocity = np.random.default_rng(28).normal(size=(2048, 88))
        center, end = (0., -0.55, 0.60), (0.18, 0.05, 0.25)
        for layout in ("xy-cardioid", "spaced-omni"):
            for rate in (44100, 48000):
                static = dry_pressure(velocity, rate, center, (3, 2), layout)
                fixed = moving_pressure(velocity, rate, center, center, (400, 1500), (3, 2), layout)
                np.testing.assert_allclose(fixed, static, rtol=1e-8, atol=1e-9)
                moving = moving_pressure(velocity, rate, center, end, (400, 1500), (3, 2), layout)
                final = dry_pressure(velocity, rate, end, (3, 2), layout)
                np.testing.assert_allclose(moving[:401], static[:401], rtol=1e-8, atol=1e-9)
                np.testing.assert_allclose(moving[1500:], final[1500:], rtol=1e-8, atol=1e-9)
                self.assertTrue(np.isfinite(moving).all())
                self.assertGreater(np.linalg.norm(moving[800:1100] - static[800:1100]), 1.)

    def test_moving_receiver_shifts_the_frequency_of_a_single_emitter(self):
        for rate in (44100, 48000):
            samples = np.arange(rate // 5)
            frequency = 1200.
            speed = np.cumsum(np.sin(2 * np.pi * frequency * samples / rate)) / rate
            velocity = np.broadcast_to(speed[:, None], (len(samples), 88))
            start, stop = rate // 20, 3 * rate // 20
            for z0, z1 in ((0.4, 2.4), (2.4, 0.4)):
                center, end = (SPACING_M / 2, 0., z0), (SPACING_M / 2, 0., z1)
                left = moving_pressure(velocity, rate, center, end, (start, stop), (1, 1))[:, 0]
                mid = (start + stop) // 2
                crossings = np.where((left[:-1] < 0.) & (left[1:] >= 0.))[0]
                crossings = crossings[abs(crossings - mid) < rate * 0.002]
                self.assertGreaterEqual(len(crossings), 3)
                times = crossings - left[crossings] / (left[crossings + 1] - left[crossings])
                observed = rate / np.mean(np.diff(times))
                peak_speed = 1.5 * (z1 - z0) * rate / (stop - start)
                self.assertAlmostEqual(observed, frequency * (1 - peak_speed / SPEED_MPS), delta=0.2)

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
