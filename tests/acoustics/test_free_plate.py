from dataclasses import replace
import unittest

import numpy as np

from tools.acoustics.free_plate import Plate, solve_free_plate


class FreePlateTests(unittest.TestCase):
    def test_mass_scaling_and_isotropic_rotation_preserve_mode_families(self):
        young, poisson = 1.8e9, .25
        plate = Plate(.7, .5, .009, 480., young, young, young/(2*(1+poisson)), poisson)
        modes = solve_free_plate(plate, 6)
        rotated = solve_free_plate(replace(plate, length_x=.5, length_y=.7), 6)
        heavier = solve_free_plate(replace(plate, density=4*plate.density), 6)
        np.testing.assert_allclose(rotated.frequencies, modes.frequencies, rtol=1e-10)
        np.testing.assert_allclose(heavier.frequencies*2, modes.frequencies, rtol=1e-10)
        self.assertEqual(len(modes.frequencies), 7*7-3)
        a, b = (.2,.34), (.83,.79)
        freq = np.geomspace(10,500,25)
        transfer = modes.mobility(a,b,freq,.02)
        np.testing.assert_allclose(transfer, rotated.mobility(a[::-1],b[::-1],freq,.02), rtol=1e-8)
        np.testing.assert_array_equal(transfer, modes.mobility(b,a,freq,.02))
        self.assertTrue((modes.mobility(a,a,freq,.02).real >= 0).all())

    def test_invalid_material_or_receiver_fails(self):
        plate = Plate(.7,.5,.009,480.,2e9,1e9,1e9,.2)
        with self.assertRaises(ValueError):
            solve_free_plate(replace(plate, poisson_yx=2.), 6)
        with self.assertRaises(ValueError):
            solve_free_plate(plate, 6).at(.5, np.nan)
