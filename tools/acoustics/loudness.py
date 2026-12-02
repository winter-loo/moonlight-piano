"""ITU-R BS.1770 Annex 1 gated loudness for mono and front stereo recordings."""
import math

import numpy as np
from scipy import signal


def _k_weighting(rate):
    # Native-rate biquads using the De Man parametrization of the 48 kHz filters.
    def section(frequency, q, gains):
        k = math.tan(math.pi * frequency / rate)
        linear = k / q
        square = k * k
        a0 = 1 + linear + square
        denominator = [1, 2 * (square - 1) / a0, (1 - linear + square) / a0]
        if gains is None:
            numerator = [1, -2, 1]
        else:
            high, middle = gains
            numerator = [(high + middle * linear + square) / a0,
                         2 * (square - high) / a0, (high - middle * linear + square) / a0]
        return numerator + denominator

    high_gain = 10 ** (3.999843853973347 / 20)
    return [section(1681.974450955533, 0.7071752369554196, (high_gain, high_gain**0.4996667741545416)),
            section(38.13547087602444, 0.5003270373238773, None)]


def integrated_loudness(x, rate):
    result = {'integratedLufs': None, 'lufsReason': None,
              'loudnessMeter': 'ITU-R BS.1770-5 Annex 1', 'gatingBlocks': 0, 'includedBlocks': 0}
    if x.shape[1] > 2:
        return {**result, 'lufsReason': 'multichannel speaker layout unavailable'}

    block = (4 * rate + 5) // 10
    starts = (np.arange(10 * len(x) // rate + 1) * rate + 5) // 10
    starts = starts[starts + block <= len(x)]
    if not len(starts):
        return {**result, 'lufsReason': 'fewer than 400 ms of audio'}

    energy = np.zeros(len(starts))
    filters = _k_weighting(rate)
    for channel in x.T:
        filtered = signal.sosfilt(filters, channel)
        np.square(filtered, out=filtered)
        energy += [np.mean(filtered[start:start + block]) for start in starts]
    result['gatingBlocks'] = len(starts)
    absolute = energy > 10 ** ((-70 + 0.691) / 10)
    if not absolute.any():
        return {**result, 'lufsReason': 'no block above the absolute gate'}
    included = absolute & (energy > np.mean(energy[absolute]) / 10)
    return {**result, 'includedBlocks': int(included.sum()),
            'integratedLufs': -0.691 + 10 * math.log10(np.mean(energy[included]))}
