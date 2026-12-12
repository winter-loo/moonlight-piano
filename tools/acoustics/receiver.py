"""Receiver-band measurements confined to each declared observation interval."""
import math

import numpy as np
from scipy.signal.windows import hann


HALF_BAND_HZ = 5
SHIFTS_MS = (-5, 0, 5)
POWER_FLOOR = 1e-30


def receiver_conditions(reference, changed, item, *, attacks=None):
    """Distinguish declared silent-key controls from older band-only jobs."""
    a, b = reference['conditions'], changed['conditions']
    off = a.get('noteOffSeconds')
    if 'receiver' not in a and 'receiver' not in b:
        return {'status': 'band-only', 'reason': 'receiver states were not declared'}
    if reference['role'] != changed['role']:
        raise ValueError('silent-key trials must share one evidence role')
    for condition in (a, b):
        if not isinstance(condition['instrument'], str) or not condition['instrument'].strip():
            raise ValueError('silent-key trials need a known instrument')
        for key in ('velocity', 'pedal'):
            value = condition.get(key)
            if (type(value) not in (float, int) or not 0 <= value <= 127
                    or (value > 1 and value != int(value)) or (key == 'velocity' and value == 0)):
                raise ValueError(f'silent-key trials need a normalized value or MIDI code for {key}')
    if reference['recording']['sha256'] == changed['recording']['sha256']:
        raise ValueError('silent-key trials require distinct recordings')
    if reference['recording'].get('channel') != changed['recording'].get('channel'):
        raise ValueError('silent-key trials require matched channels')
    if off is None or off != b.get('noteOffSeconds') or off > item['startSeconds']:
        raise ValueError('silent-key trials need a matched driver release before the window')
    receiver = None
    for condition, state in ((a, 'resting'), (b, 'silently-held')):
        key = condition.get('receiver')
        if not isinstance(key, dict) or key.get('state') != state or key.get('struck') is not False:
            raise ValueError('declare an unstruck receiver at rest and then silently held')
        note = key.get('note')
        if type(note) is not int or not 21 <= note <= 108 or note == condition['note']:
            raise ValueError('the receiver must be a different piano key from the driver')
        if receiver is not None and note != receiver:
            raise ValueError('the two receiver notes differ')
        receiver = note
    if abs(69 + 12 * math.log2(item['targetHz'] / 440) - receiver) > .5:
        raise ValueError('target frequency is outside the declared receiver semitone')
    result = {'status': 'declared-pair', 'receiverNote': receiver, 'driverReleaseSeconds': off,
              'referenceState': 'resting', 'changedState': 'silently-held',
              'limitation': 'Key state is declared by the source and cannot be inferred from band energy.'}
    if attacks is not None:
        first, second = attacks
        resolution = max(first['resolutionSeconds'], second['resolutionSeconds'])
        delta = second['onsetSeconds'] - first['onsetSeconds']
        crossing = second['crossing10Seconds'] - first['crossing10Seconds']
        result.update(onsetChangeSeconds=delta, holdChangeSeconds=-delta,
                      crossing10ChangeSeconds=crossing, resolutionSeconds=resolution)
        largest = max(abs(delta), abs(crossing))
        if largest > resolution and not math.isclose(largest, resolution):
            result.update(status='timing-mismatch',
                          reason='driver 1% or 10% crossings differ by more than one analysis step')
        elif max(first['crossing10Seconds'], second['crossing10Seconds']) >= off:
            result.update(status='timing-mismatch', reason='10% crossing is not before driver release')
    return result


def _level(power, floor):
    return 10 * math.log10(power) if power > floor else None


def _band_levels(audio, starts, window, bins, normalization):
    powers = np.zeros(audio.shape[1])
    peak = np.zeros(audio.shape[1])
    for start in starts:
        for channel, values in enumerate(audio[start:start + len(window)].T):
            peak[channel] = max(peak[channel], np.max(np.abs(values)))
            spectrum = np.fft.rfft((values - values.mean()) * window)
            powers[channel] += np.sum(np.abs(spectrum[bins]) ** 2) * normalization
    powers /= len(starts)
    # Conservative roundoff screen for a length-N sum at the observed scale.
    floors = np.maximum(POWER_FLOOR, (peak * len(window) * np.finfo(float).eps) ** 2)
    return {'channelDbfs': [_level(p, f) for p, f in zip(powers, floors)],
            'pooledPower': float(powers.mean()), 'pooledPowerFloor': float(floors.mean()),
            'pooledDbfs': _level(powers.mean(), floors.mean())}


def receiver_windows(audio, baseline, rate, target_hz, start_seconds, end_seconds, ceiling):
    """Average finite-interval power without importing any surrounding samples."""
    length = round(end_seconds * rate) - round(start_seconds * rate)
    size = min(rate, length)
    result = {'method': 'periodic Hann, segment mean removed, mean power over segments and channels',
              'segmentFrames': size, 'binHz': rate / size, 'powerFloor': POWER_FLOOR,
              'guardedNyquistHz': ceiling, 'windows': []}
    if target_hz + HALF_BAND_HZ >= ceiling:
        return dict(result, status='unavailable', reason='target band exceeds common guarded bandwidth')
    if 2 * rate / size > HALF_BAND_HZ:
        return dict(result, status='unavailable', reason='Hann main lobe wider than target band')
    window = hann(size, sym=False)
    # Compare in bin units so rounding a frequency cannot drop an endpoint.
    first = math.ceil(math.nextafter((target_hz - HALF_BAND_HZ) * size / rate, -math.inf))
    last = math.floor(math.nextafter((target_hz + HALF_BAND_HZ) * size / rate, math.inf))
    bins = slice(first, last + 1)
    # Only interior positive frequencies enter this band. Double their power.
    normalization = 2. / (size * np.dot(window, window))
    segments = 1 + math.ceil(2 * (length - size) / size)
    offsets = np.rint(np.linspace(0, length - size, segments)).astype(int)
    result.update(firstBinHz=first * rate / size, lastBinHz=last * rate / size,
                  segments=segments, status='measured')
    for shift in SHIFTS_MS:
        start = round(start_seconds * rate) + round(shift * rate / 1000)
        row = {'shiftMs': shift, 'firstFrame': start, 'endFrameExclusive': start + length}
        result['windows'].append(row)
        if start < 0 or start + length > len(audio):
            row.update(status='unavailable', reason='shift outside recording')
            continue
        row['changed'] = _band_levels(audio, start + offsets, window, bins, normalization)
        value = row['changed']['pooledDbfs']
        if baseline is not None:
            row['reference'] = _band_levels(baseline, start + offsets, window, bins, normalization)
            ref = row['reference']['pooledDbfs']
            value = value - ref if value is not None and ref is not None else None
            row['differenceDb'] = value
        if value is None:
            row.update(status='unavailable', reason='at least one pooled level is below the numerical floor')
        else:
            row['status'] = 'measured'
    if any(row['status'] != 'measured' for row in result['windows']):
        result['status'] = 'partial' if any(row['status'] == 'measured' for row in result['windows']) else 'unavailable'
    return result
