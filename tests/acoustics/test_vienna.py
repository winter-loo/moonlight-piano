import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import mido
import numpy as np

from tools.acoustics.vienna import align, measure_pedal_tail, original_performance


class PerformanceClock(unittest.TestCase):
    def test_original_pedal_clock_preserves_preroll_repeated_notes_and_key_state(self):
        midi = mido.MidiFile(ticks_per_beat=500)
        track = midi.add_track()
        track.extend([
            mido.MetaMessage("set_tempo", tempo=500_000),
            mido.Message("control_change", control=64, value=90),
            mido.Message("control_change", control=67, value=0),
            mido.Message("note_on", note=60, velocity=80, time=200),
            mido.Message("control_change", control=67, value=64, time=20),
            mido.Message("control_change", control=67, value=64, time=5),
            mido.Message("note_off", note=60, velocity=55, time=25),
            mido.Message("note_on", note=60, velocity=81, time=50),
            mido.Message("note_off", note=60, velocity=56, time=50),
            mido.Message("control_change", control=67, value=0),
        ])
        with TemporaryDirectory() as directory:
            path = Path(directory) / "take.mid"
            midi.save(path)
            report = original_performance(path, [(60, 0, 50, 80), (60, 100, 150, 81)],
                [(0, 0), (20, 64), (150, 0)], .001, {"offsetSeconds": .01, "driftSecondsPerSecond": 0},
                .002, np.full((1000, 2), .1), 1000)
        changes = report["cc67ChangesIncludingInitial"]
        self.assertNotIn("stereoRmsDbfs", changes[0])
        self.assertEqual([event["heldKeys"] for event in changes], [[], [60], []])
        self.assertEqual(changes[1]["cc64"], 90)
        np.testing.assert_allclose(changes[1]["stereoRmsDbfs"], -20)
        self.assertEqual(report["cc67Messages"], 4)
        self.assertEqual(report["releaseVelocities"], [55, 56])
        self.assertEqual(report["cc64Preroll"], [{"tick": 0, "cc64": 90}])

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
