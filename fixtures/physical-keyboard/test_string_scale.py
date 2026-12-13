"""Regression checks for the authored 88-key string scale."""
import math
from pathlib import Path
import unittest

from generate import model, stretch_and_pitch, string_geometry, string_scale


class StringScaleTests(unittest.TestCase):
    def test_per_string_geometry_and_modal_parameters(self):
        scale = string_scale()
        self.assertEqual(list(scale), list(range(21, 109)))
        for note, (count, modal_mass, dispersion) in scale.items():
            with self.subTest(note=note):
                g = string_geometry(note)
                self.assertTrue(all(math.isfinite(value) and value > 0 for value in g))
                self.assertEqual(g.string_count, 1 if note <= 32 else 2 if note <= 51 else 3)
                self.assertEqual(count, g.string_count)
                self.assertEqual(modal_mass, g.linear_mass_kg_per_m * g.length_m / 2)
                self.assertEqual(dispersion, float(f"{g.dispersion:.12g}"))
                self.assertTrue(math.isclose(g.core_area_m2, math.pi * (g.core_diameter_m / 2)**2))
                self.assertTrue(math.isclose(g.axial_rigidity_n, 2e11 * g.core_area_m2))
                self.assertTrue(math.isclose(g.bending_rigidity_nm2,
                                             g.axial_rigidity_n * g.core_diameter_m**2 / 16))
                # Reconstruct each fundamental from its wave speed and the speaking length.
                transverse = math.sqrt(g.tension_n * (1 + g.dispersion) / g.linear_mass_kg_per_m)
                self.assertTrue(math.isclose(transverse / (2 * g.length_m), stretch_and_pitch(note)[1]))
                axial_speed = 2 * g.length_m * g.axial_fundamental_hz
                self.assertTrue(math.isclose(g.linear_mass_kg_per_m * axial_speed**2, g.axial_rigidity_n))

    def test_winding_and_course_transitions(self):
        def total_core_area(note):
            x = (note - 21) / 87
            diameter = 0.0012 * (0.77 / 1.20)**x
            return (1 + 2*x) * math.pi * (diameter / 2)**2

        previous = string_geometry(21)
        self.assertTrue(math.isclose(previous.linear_mass_kg_per_m, 6.7 * 7850 * previous.core_area_m2))
        for note in range(22, 109):
            with self.subTest(note=note):
                g = string_geometry(note)
                self.assertLess(g.length_m, previous.length_m)
                self.assertGreater(g.axial_fundamental_hz, previous.axial_fundamental_hz)
                # Across 32/33 and 51/52 the total core area follows the same taper.
                area_ratio = g.core_area_m2 * g.string_count / (previous.core_area_m2 * previous.string_count)
                self.assertTrue(math.isclose(area_ratio, total_core_area(note) / total_core_area(note - 1)))
                mass_factor = g.linear_mass_kg_per_m / (7850 * g.core_area_m2)
                if note < 50:
                    previous_factor = previous.linear_mass_kg_per_m / (7850 * previous.core_area_m2)
                    self.assertTrue(1 < mass_factor < previous_factor)
                else:
                    self.assertEqual(mass_factor, 1)
                previous = g

    def test_scale_bounds(self):
        self.assertEqual(string_geometry(21).length_m, 1.95)
        self.assertAlmostEqual(string_geometry(108).length_m, 0.065)
        for note in (20, 21.5, 109):
            with self.assertRaises(ValueError):
                string_geometry(note)

    def test_default_pack_matches_fixture(self):
        fixture = Path(__file__).with_name("full-keyboard.mlpiano")
        self.assertEqual(model().encode("ascii"), fixture.read_bytes())


if __name__ == "__main__":
    unittest.main()
