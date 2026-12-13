"""Separate coherent 4:1 folding from integration error in the offline axial probe."""
import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import runpy

import numpy as np
from scipy import signal

from . import bass_axial as axial


WINDOWS = ("hann", "hannSquared")
TOLERANCE = 1e-12
FIR = signal.firwin(2049, .49, fs=4, window=("kaiser", 12.))


def power(x):
    return float(np.sum(np.abs(x)**2))


def relative(x, reference):
    denominator = power(reference)
    return math.sqrt(power(x)/denominator) if denominator else None


def spectral_input(samples, window):
    # Frame-end samples have times 1/M, ..., 1. Move t=1 to periodic index 0.
    w = signal.windows.hann(len(samples), sym=False)
    if window == "hannSquared":
        w *= w
    return np.roll(samples, 1)*w, w


def peak_in(spectrum, low, high):
    start = math.ceil(low)
    band = np.abs(spectrum[start:math.floor(high)+1])
    if not len(band) or not band.max():
        raise ValueError("missing spectral peak")
    return start + int(band.argmax())


def target_band(direct, folded, weighted, window_sum, hz):
    bins = slice(math.ceil(hz-8), math.floor(hz+8)+1)
    # At a noninteger frequency the three shifted phasors sum to 3 at every
    # fourth sample and -1 elsewhere. Use the same frame-end phase as the FFT.
    phasor = np.exp((-2j*np.pi*hz/len(weighted))*np.arange(len(weighted)))
    parts = (weighted * phasor).reshape(-1, 4).sum(axis=0) * (2/window_sum)
    base = parts.sum()
    images = 3*parts[0] - parts[1:].sum()
    peak = peak_in(direct, hz-8, hz+8)
    return dict(centerHz=hz, peakBinHz=peak, peakErrorHz=peak-hz,
                directPower=2*power(direct[bins]), foldedPower=2*power(folded[bins]),
                foldedRelativeRms=relative(folded[bins], direct[bins]),
                directProjection=[base.real, base.imag], foldedProjection=[images.real, images.imag])


def decompose(samples, rate, window, targets=None):
    if len(samples) != 4*rate or not np.isfinite(samples).all() or rate % 2:
        raise ValueError("expected one finite second at four times the even base rate")
    high, w = spectral_input(samples, window)
    low, wl = spectral_input(samples[3::4], window)
    x = np.fft.fft(high)/len(high)
    y = np.fft.fft(low)/len(low)
    copies = x.reshape(4, rate)
    residual = relative(copies.sum(axis=0) - y, y)
    if residual is None:
        raise ValueError("zero decimated spectrum")
    # Positive output bins only, with DC and Nyquist omitted from the folded
    # ratio. The high-rate power ledger below counts each signed bin once.
    norm = math.sqrt(np.mean(w*w))
    stop = rate//2
    direct = copies[0, :stop]/norm
    folded = copies[1:, :stop].sum(axis=0)/norm
    guard = math.ceil(.49*rate)
    frequencies = np.abs(np.arange(-2*rate, 2*rate))
    high_power = np.abs(np.fft.fftshift(x)/norm)**2
    outside = float(high_power[frequencies >= stop].sum())
    report = dict(identityRelativeL2=residual, passPower=float(high_power[frequencies < guard].sum()),
                  guardPower=float(high_power[(frequencies >= guard) & (frequencies < stop)].sum()),
                  outsidePower=outside, outsideFraction=outside/float(high_power.sum()),
                  foldedPassPower=2*power(folded[1:guard]),
                  foldedPassRelativeRms=relative(folded[1:guard], direct[1:guard]))
    if targets is not None:
        report["targets"] = {name: target_band(direct, folded, high, w.sum(), hz)
                             for name, hz in targets.items()}
    else:
        upper = peak_in(x, .515*rate, .535*rate)
        lower = peak_in(y, .465*rate, .485*rate)
        diff = peak_in(x, .065*rate, .085*rate)
        report.update(sumBinHz=upper, rawFoldBinHz=lower, foldErrorHz=lower-(rate-upper),
                      differenceBinHz=diff, sumAmplitude=float(2*abs(x[upper])/w.mean()),
                      rawFoldAmplitude=float(2*abs(y[lower])/wl.mean()),
                      differenceAmplitude=float(2*abs(x[diff])/w.mean()))
    return report


def filtered_pair(samples):
    # The 1024 high-rate frames of group delay are a whole 256 base frames.
    trim = (len(FIR)-1)//8
    return samples[3::4][trim:-trim], signal.fftconvolve(samples, FIR, mode="valid")[3::4]


def analyze(samples, rate, targets):
    raw, filtered = filtered_pair(samples)
    return dict(sha256=sha256(samples).hexdigest(), filteredVsRawRelativeRms=relative(filtered - raw, raw),
                windows={name: decompose(samples, rate, name, targets) for name in WINDOWS})


def controls(samples, rate, k, analytic):
    result = analyze(samples, rate, None)
    failures = []
    raw, filtered = filtered_pair(samples)
    for name, data in result["windows"].items():
        if data["identityRelativeL2"] > TOLERANCE or abs(data["foldErrorHz"]) > 1:
            failures.append(name + "/fold-identity-or-peak")
        fold = rate - data["sumBinHz"]
        difference = data["differenceBinHz"]
        def amplitude(v, hz):
            window = signal.windows.hann(len(v), sym=False)
            if name == "hannSquared":
                window *= window
            projection = np.sum(window * v * np.exp((-2j*np.pi*hz/rate)*np.arange(len(v))))
            return float(2*abs(projection)/window.sum())
        unfiltered = amplitude(raw, fold)
        stopped = amplitude(filtered, fold)
        passed = amplitude(filtered, difference)
        data.update(rawFoldTrimmed=unfiltered, filteredFold=stopped, filteredDifference=passed,
                    suppressionDb=20*math.log10(unfiltered/stopped) if min(unfiltered, stopped) > 0 else None)
        if analytic:
            if (data["sumBinHz"] != 7*k or difference != k or data["rawFoldBinHz"] != rate-7*k
                    or any(abs(data[field] - .5) > TOLERANCE
                           for field in ("sumAmplitude", "differenceAmplitude", "rawFoldAmplitude"))):
                failures.append(name + "/analytic-amplitude-or-bin")
            data["passRelativeError"] = abs(passed/.5 - 1)
            if data["passRelativeError"] > 1e-5 or unfiltered == 0 or stopped > 1e-5 * unfiltered:
                failures.append(name + "/filter")
    result["failures"] = failures
    return result

def positive_controls(executable, scale, rate):
    k = round(.075 * rate)
    phase = (2*np.pi*k/(4*rate)) * np.arange(1, 4*rate+1)
    analytic = controls(np.sin(3*phase)*np.sin(4*phase), rate, k, True)
    p = dict(axial.parameters(scale, 33), lowHz=3*k, highHz=4*k)
    stress, diagnostic = axial.probe(executable, p, 4*rate, .2, "aligned")
    physical = controls(stress, rate, k, False)
    return dict(rate=rate, k=k, parentsHz=[3*k, 4*k], analytic=analytic, stress=physical,
                stressGeometryNote=33, stressSpeedMps=.2, stressDiagnostics=diagnostic)


def measure_case(executable, p, rate, speed):
    base, _ = axial.probe(executable, p, rate, speed, "aligned")
    taps, _ = axial.probe(executable, p, rate, speed, "substeps")
    fine, _ = axial.probe(executable, p, 4*rate, speed, "aligned")
    exact = base.tobytes() == taps[3::4].tobytes()
    failures = [] if exact else ["frame-end-bits"]
    case = dict(note=p["note"], rate=rate, speedMps=speed, baseSha256=sha256(base).hexdigest(),
                exactFrameEnds=exact, failures=failures)
    for label, samples in (("substeps", taps), ("fine", fine)):
        case[label] = analyze(samples, rate, p["targetsHz"])
        for window, data in case[label]["windows"].items():
            if data["identityRelativeL2"] > TOLERANCE:
                failures.append(label + "/" + window + "/fold-identity")
    return case


def measure(executable):
    executable = executable.resolve(strict=True)
    scale = runpy.run_path(str(axial.GENERATOR))
    controls_by_rate, cases, failures = [], [], []
    for rate in axial.RATES:
        try:
            checks = positive_controls(executable, scale, rate)
            controls_by_rate.append(checks)
            for label in ("analytic", "stress"):
                failures.extend(f"{rate}/{label}/{item}" for item in checks[label]["failures"])
        except (ValueError, ArithmeticError) as error:
            failures.append(f"{rate}/controls/{error}")
        for note in range(21, 52):
            p = axial.parameters(scale, note)
            for speed in axial.SPEEDS:
                try:
                    row = measure_case(executable, p, rate, speed)
                except (ValueError, ArithmeticError) as error:
                    row = dict(note=note, rate=rate, speedMps=speed, failures=[str(error)])
                cases.append(row)
                failures.extend(f"{rate}/{note}/{speed}/{item}" for item in row["failures"])
    return dict(schemaVersion=1, probeSha256=sha256(executable.read_bytes()).hexdigest(),
                analysisSha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                axialSha256=sha256(Path(axial.__file__).read_bytes()).hexdigest(),
                generatorSha256=sha256(axial.GENERATOR.read_bytes()).hexdigest(),
                limits=dict(identityRelativeL2=TOLERANCE, foldBinErrorHz=1, passRelativeError=1e-5,
                            minimumSuppressionDb=100),
                method="One-second periodic windows at frame ends. 4R substeps and 4R samples from 16R integration. "
                       "Window-energy corrected power in (m/s)^2. Pass |f| < .49R, guard up to .5R, outside ≥ .5R. "
                       "Coherent fold ratios omit DC and Nyquist. Targets ±8 Hz, complex projections [real, imag] in m/s. "
                       "2049-tap Kaiser beta 12 FIR at .49R trims 256 base frames at each end. "
                       "Physical measurements are diagnostics, without an audibility or alias-clearance threshold.",
                controls=controls_by_rate, cases=cases, failures=failures, passed=not failures)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--probe", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    report = measure(args.probe)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes((json.dumps(report, indent=2, allow_nan=False) + "\n").encode())
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
