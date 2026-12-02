import unittest

import numpy as np

from tools.acoustics.vienna import align, measure_pedal_tail


class PerformanceClock(unittest.TestCase):
    def test_recovers_offset_and_clock_drift_from_alternate_sections(self):
        rng = np.random.default_rng(41)
        onsets = np.cumsum(rng.uniform(0.2, 0.65, 185))
        velocities = rng.integers(10, 95, len(onsets))
        times = np.arange(0.0, onsets[-1] + 1, 0.001)
        flux = np.zeros(len(times))
        for onset in onsets:
            true_time = 0.021 + 1.00028 * onset
            support = abs(times - true_time) < 0.02
            flux[support] += np.exp(-((times[support] - true_time) / 0.006) ** 2)
        clock = align(onsets, velocities, times, flux)
        for t in (0, 65):
            estimated = clock["offsetSeconds"] + t * clock["driftSecondsPerSecond"]
            self.assertAlmostEqual(estimated, 0.021 + 0.00028 * t, delta=0.003)
        self.assertLess(clock["maxHeldOutResidualSeconds"], 0.004)

    def test_flat_audio_cannot_supply_clock_landmarks(self):
        times = np.arange(0, 60, 0.01)
        with self.assertRaisesRegex(ValueError, "insufficient independent"):
            align(times[::40], np.ones(len(times[::40])), times, np.ones(len(times)))

    def test_pedal_tail_keeps_all_events_and_measures_only_complete_windows(self):
        rate = 1000
        stereo = np.column_stack((np.full(rate, 0.5), np.full(rate, -0.5)))
        pedal = np.array([(80, 90), (100, 85), (120, 82), (400, 60), (990, 18), (1200, 7)])
        clock = {"offsetSeconds": 0.01, "driftSecondsPerSecond": 0.001}
        trace = measure_pedal_tail(pedal, 100, 0.001, clock, 0.01, stereo, rate)
        self.assertEqual(trace["cc64AtLastKeyOff"], 85)
        self.assertEqual([e["cc64"] for e in trace["events"]], [82, 60, 18, 7])
        self.assertEqual(trace["shiftsSeconds"], [-0.01, 0, 0.01])
        early, measured, edge, late = trace["events"]
        self.assertAlmostEqual(measured["estimatedWavSeconds"], 0.4104)
        np.testing.assert_allclose(measured["stereoRmsDbfs"], 20 * np.log10(0.5))
        for event in (early, edge, late):
            self.assertNotIn("stereoRmsDbfs", event)
