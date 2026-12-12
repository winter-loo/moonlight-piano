import unittest

import numpy as np

from tools.acoustics.disklavier_scale import RATE, held_windows, onset_landmarks


class DryScaleLandmarks(unittest.TestCase):
    def test_sustained_rise_beats_a_louder_one_block_transient(self):
        step = round(.005 * RATE)
        command = RATE
        first = command - round(.25 * RATE)
        onset = first + 100 * step
        audio = np.zeros((2 * RATE, 2))
        audio[first + 60 * step:first + 61 * step] = .8
        audio[onset:onset + 8 * step] = .1
        for row in onset_landmarks(audio, command):
            self.assertEqual(row["frame"], onset)

    def test_background_without_an_attack_has_no_landmark(self):
        audio = np.full((2 * RATE, 2), .01)
        self.assertTrue(all(row["frame"] is None for row in onset_landmarks(audio, RATE)))

    def test_shifted_tail_that_reaches_release_is_unavailable(self):
        phases = np.arange(2 * RATE) * (2 * np.pi * 55 / RATE)
        audio = np.stack((np.sin(phases), np.sin(phases)), axis=1)
        readings = held_windows(audio, 0, round(1.40 * RATE))
        self.assertAlmostEqual(readings["tail"][0]["centroidHz"], 55, delta=1)
        self.assertEqual(readings["tail"][1:], [None, None])
        self.assertEqual(held_windows(audio, None, RATE), {})

    def test_extra_offsets_reuse_the_original_landmark_without_cropping(self):
        audio = np.full((2 * RATE, 2), .25)
        onset = round(.03 * RATE)
        audio[:onset] = .5
        control = held_windows(audio, onset, round(1.45 * RATE))
        wider = held_windows(audio, onset, round(1.45 * RATE),
                             shifts=(-.025, -.005, 0., .005, .025))
        for name in control:
            self.assertEqual(wider[name][1:4], control[name])
        self.assertGreater(wider["attackBody"][0]["rmsDbfs"], control["attackBody"][0]["rmsDbfs"])
        self.assertIsNone(wider["tail"][-1])
