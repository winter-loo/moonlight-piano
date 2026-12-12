"""Exercise controlled receiver comparisons without using recorded piano evidence."""
from copy import deepcopy
import json
import math
from pathlib import Path
import tempfile
import unittest

import numpy as np

from tools.acoustics.analysis import analyze_note
from tools.acoustics.cli import create_report, markdown
from tools.acoustics.comparison import measure_sympathetic_resonance
from tools.acoustics.fixtures import make_job
from tools.acoustics.receiver import receiver_conditions


def measure(samples, reference, rate, start=1., end=2., **kwargs):
    return measure_sympathetic_resonance(
        samples, rate, baseline=reference, target_hz=392., start_seconds=start,
        end_seconds=end, target_was_struck=False, **kwargs)


class ReceiverBand(unittest.TestCase):
    def test_inclusive_bin_edges_and_minimum_interval_use_sample_indices(self):
        rate = 44100
        t = np.arange(rate) / rate
        reference = np.sin(2 * np.pi * 392 * t)
        edge = np.sin(2 * np.pi * 387 * t)
        band = measure(edge, reference, rate, .1, .1 + 34300 / rate)['windowAnalysis']
        self.assertEqual(band['firstBinHz'], 387.)
        self.assertAlmostEqual(band['windows'][1]['differenceDb'], -.7918, delta=.001)
        for start in (.1, .5):
            short = measure(edge, reference, rate, start, round(start + .02, 2))['windowAnalysis']
            self.assertEqual(short['status'], 'unavailable')
            with self.assertRaisesRegex(ValueError, 'at least 20ms'):
                measure(edge, reference, rate, start, start + .02 - 1 / rate)

    def test_known_tone_sensitivity_and_channel_order(self):
        for rate in (24000, 44100, 48000):
            t = np.arange(rate * 3) / rate
            x = .125 * np.sin(2 * np.pi * 392 * t)
            y = .1 * np.sin(2 * np.pi * 800 * t)
            for pair, active in [((x, -x), 2), ((y, x), 1), ((x, y), 1)]:
                changed = np.column_stack(pair)
                report = measure(changed, changed / 2., rate)['windowAnalysis']
                self.assertEqual(report['status'], 'measured')
                self.assertEqual([r['shiftMs'] for r in report['windows']], [-5, 0, 5])
                for row in report['windows']:
                    self.assertAlmostEqual(row['differenceDb'], 6.0206, delta=.01)
                    power = .125 ** 2 / 2 * (active / 2)
                    self.assertAlmostEqual(row['changed']['pooledDbfs'], 10 * math.log10(power), places=8)
            # Partial final segment must stay inside the longer observation.
            long = measure(x, .5*x, rate, .311, 2.613)['windowAnalysis']
            self.assertEqual(long['segments'], 4)
            self.assertAlmostEqual(long['windows'][1]['differenceDb'], 6.0206, delta=.01)

    def test_neighbors_cannot_enter_the_central_window(self):
        for rate in (24000, 48000):
            t = np.arange(3 * rate) / rate
            target = .125 * np.sin(2 * np.pi * 392 * t)
            reference = .125 * np.sin(2 * np.pi * 220 * t) + target / 64
            for region in (t < 1., t >= 2.):
                changed = reference + np.where(region, target, 0.)
                pair = measure(changed, reference, rate)
                self.assertGreater(pair['baselineDifferenceDb'], 3.)
                central = pair['windowAnalysis']['windows'][1]
                self.assertEqual(central['differenceDb'], 0.)
                self.assertEqual(central['firstFrame'], rate)
                self.assertEqual(central['endFrameExclusive'], 2 * rate)

    def test_missing_levels_bandwidth_and_time_are_never_zero_effects(self):
        t = np.arange(3 * 8000) / 8000
        residue = measure(np.sin(2*np.pi*800*t), np.sin(2*np.pi*1000*t), 8000)['windowAnalysis']
        self.assertIsNone(residue['windows'][1]['differenceDb'])
        rate = 24000
        t = np.arange(rate * 3) / rate
        x = np.sin(2 * np.pi * 392 * t) * .1
        empty = measure(x, x * (t < .5), rate)['windowAnalysis']
        self.assertEqual(empty['status'], 'unavailable')
        for row in empty['windows']:
            self.assertIsNone(row['reference']['pooledDbfs'])
            self.assertIsNone(row['differenceDb'])
        for args in (dict(start=0., end=.399), dict(guarded_nyquist_hz=397.)):
            result = measure(x, x, rate, **args)['windowAnalysis']
            self.assertEqual(result['status'], 'unavailable')
            self.assertEqual(result['windows'], [])
        boundary = measure(x, x, rate, 0., 3.)['windowAnalysis']
        self.assertEqual(boundary['status'], 'partial')
        self.assertEqual([r['status'] for r in boundary['windows']], ['unavailable', 'measured', 'unavailable'])
        self.assertEqual(boundary['windows'][1]['differenceDb'], 0.)
        with self.assertRaisesRegex(ValueError, 'channel mismatch'):
            measure(x, np.column_stack((x, x)), rate)

    def test_shared_quiet_transient_cannot_hide_different_driver_attacks(self):
        rate = 8000
        t = np.arange(2 * rate) / rate
        with tempfile.TemporaryDirectory() as root:
            job = json.loads(make_job(Path(root), receiver_pair=True).read_bytes())
        reference, changed = [c for c in job['cases'] if c['id'].startswith('resonance-')]
        item = job['comparisons'][-1]
        attacks = []
        for case, start in ((reference, .05), (changed, .55)):
            case['conditions']['noteOffSeconds'] = .8
            driver = .1 * np.sin(2 * np.pi * 130.81 * t) * ((t >= start) & (t < .8))
            transient = .002 * np.sin(2 * np.pi * 800 * t) * ((t >= .02) & (t < .03))
            receiver = .01 * np.sin(2 * np.pi * 392 * t) * (t >= .8)
            attacks.append(analyze_note(driver + transient + receiver, rate, case['conditions'])['attack'])
        control = receiver_conditions(reference, changed, item, attacks=attacks)
        self.assertEqual(control['onsetChangeSeconds'], 0)
        self.assertEqual(control['status'], 'timing-mismatch')
        self.assertAlmostEqual(control['crossing10ChangeSeconds'], .5)
        attacks[1]['crossing10Seconds'] = attacks[0]['crossing10Seconds'] + attacks[0]['resolutionSeconds']
        self.assertEqual(receiver_conditions(reference, changed, item, attacks=attacks)['status'], 'declared-pair')
        for attack in attacks:
            attack['crossing10Seconds'] = .8
        self.assertEqual(receiver_conditions(reference, changed, item, attacks=attacks)['status'], 'timing-mismatch')

    def test_silent_key_evidence_is_explicit_and_paired(self):
        with tempfile.TemporaryDirectory() as root:
            path = make_job(Path(root), receiver_pair=True)
            job = json.loads(path.read_bytes())
            job['cases'] = [c for c in job['cases'] if c['id'].startswith('resonance-')]
            job['comparisons'] = [job['comparisons'][-1]]
            path.write_text(json.dumps(job), encoding='utf-8')
            report = create_report(path)
            json.dumps(report, allow_nan=False)
            pair = report['comparisons'][0]['measurement']
            self.assertEqual(pair['receiverControl']['status'], 'declared-pair')
            self.assertIn('Reference (dBFS)', markdown(report))
            self.assertIn('Historical whole-record diagnostic', markdown(report))
            for row in pair['windowAnalysis']['windows']:
                self.assertAlmostEqual(row['differenceDb'], 6.0206, delta=.01)
                self.assertTrue(row['afterDriverRelease'])
            self.assertEqual(report['evidenceKind'], 'synthetic-validation')
            reference, changed = job['cases']
            item = job['comparisons'][0]
            attacks = [{'onsetSeconds': onset, 'crossing10Seconds': .56,
                        'resolutionSeconds': .005} for onset in (.05, .55)]
            control = receiver_conditions(reference, changed, item, attacks=attacks)
            self.assertEqual(control['status'], 'timing-mismatch')
            self.assertAlmostEqual(control['holdChangeSeconds'], -.5)
            for field, wrong in (('instrument', ''), ('pedal', False), ('velocity', 'unknown'),
                                 ('pedal', -1), ('velocity', 0), ('velocity', 128)):
                other = deepcopy(changed)
                other['conditions'][field] = wrong
                with self.assertRaises(ValueError):
                    receiver_conditions(reference, other, item)
            for field, wrong in (('state', 'resting'), ('struck', True), ('note', 48),
                                 ('note', 66), ('struck', 0)):
                other = deepcopy(changed)
                other['conditions']['receiver'][field] = wrong
                with self.assertRaises(ValueError):
                    receiver_conditions(reference, other, item)
            for wrong in (None, 1.001, 1.7):
                other = deepcopy(changed)
                other['conditions']['noteOffSeconds'] = wrong
                with self.assertRaises(ValueError):
                    receiver_conditions(reference, other, item)
            with self.assertRaises(ValueError):
                receiver_conditions(reference, changed, dict(item, targetHz=440))
            with self.assertRaises(ValueError):
                receiver_conditions(reference, dict(changed, recording=reference['recording']), item)
            del changed['conditions']['receiver']
            with self.assertRaises(ValueError):
                receiver_conditions(reference, changed, item)
            del reference['conditions']['receiver']
            self.assertEqual(receiver_conditions(reference, changed, item)['status'], 'band-only')
