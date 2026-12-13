import unittest

import numpy as np
from scipy.signal import fftconvolve

from tools.acoustics.bridge_capture import SPEED_MPS, dry_pressure
from tools.acoustics.lid_scattering import lid_pressure, panel_cells, path_kernel, scattered_paths


class RigidLidTests(unittest.TestCase):
    def test_front_image_and_back_shadow_before_first_edge_return(self):
        panel = panel_cells((-1, -1, 0), (2, 0, 0), (0, 2, 0), (128, 128))
        for rate in (44100, 48000):
            t = np.arange(rate // 80) / rate
            def pulse(time):
                offset = (time-.001)/.0006
                return (1.-np.minimum(offset**2, 1.))**5
            for height in (0.8, -0.8):
                paths = scattered_paths(np.array([0., 0., .5]), np.array([0., 0., height]), None, panel)
                kernel = path_kernel(*paths, rate)
                measured = fftconvolve(pulse(t), kernel)[:len(t)]
                image_distance = .5 + abs(height)
                image = np.sign(height) * pulse(t - image_distance/SPEED_MPS) / image_distance
                edge_path = np.hypot(1., .5) + np.hypot(1., height)
                before_edge = t < .0004 + edge_path/SPEED_MPS
                relative = np.linalg.norm((measured-image)[before_edge]) / np.linalg.norm(image[before_edge])
                self.assertLess(relative, .005)
                self.assertFalse(kernel[:int(image_distance * rate/SPEED_MPS)].any())

    def test_no_lid_and_silence_and_first_arrival(self):
        rate = 48000
        velocity = np.zeros((700,88))
        velocity[45:] = 1.
        center = (0., 0., .10)
        direct = dry_pressure(velocity, rate, center)
        removed = lid_pressure(velocity, rate, center, angle_degrees=None)
        np.testing.assert_array_equal(direct, removed)
        closed = lid_pressure(velocity, rate, center, angle_degrees=0, subdivisions=(12, 16))
        # A specular path through the horizontal lid is at least 0.18 + 0.08 metres.
        first = 45 + int(.26*rate/SPEED_MPS)
        np.testing.assert_array_equal(closed[:first], direct[:first])
        self.assertGreater(np.max(abs(closed[first:]-direct[first:])), 0.)
        silent = lid_pressure(velocity*0, rate, center, angle_degrees=30)
        self.assertFalse(silent.any())
