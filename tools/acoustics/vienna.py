"""Measure the two clocks, final key release and subsequent pedal lift in one Vienna 4x22 take."""

import argparse
import hashlib
import json
import platform
import re
from pathlib import Path

import numpy as np
import scipy
import soundfile as sf
from numpy.lib.stride_tricks import sliding_window_view
from scipy.stats import theilslopes


ROOT = Path(__file__).resolve().parents[2]
SOURCE = "vienna-4x22-chopin-op38-p01"
WINDOW, HOP = 1024, 110
SECTION_SECONDS = 8
OFFSETS = np.arange(-100, 101) * 0.0025
NOTE = re.compile(r"(?:^|-)note\(n\d+,(\d+),(\d+),(\d+),(\d+),\d+,\d+\)\.", re.M)


def novelty(audio, rate):
    windows = sliding_window_view(audio.mean(axis=1), WINDOW)[::HOP]
    spectra = []
    for start in range(0, len(windows), 2048):
        spectrum = np.abs(np.fft.rfft(windows[start:start + 2048] * np.hanning(WINDOW)))
        spectra.append(np.log1p(20 * spectrum[:, 2:170]).astype(np.float32))
    flux = np.maximum(0, np.diff(np.vstack(spectra), axis=0)).mean(axis=1)
    times = (np.arange(len(flux)) * HOP + WINDOW / 2 + HOP) / rate
    return times, flux


def align(onsets, velocities, times, flux):
    """Fit on alternate sections and check the interleaved sections independently."""
    landmarks = []
    for section in range(int(onsets[-1] // SECTION_SECONDS) + 1):
        start = section * SECTION_SECONDS
        use = (onsets >= start) & (onsets < start + SECTION_SECONDS)
        if use.sum() < 3:
            continue
        t, weights = onsets[use], velocities[use] ** 2
        score = np.array([np.average(np.interp(t + shift, times, flux, left=0, right=0),
                                     weights=weights) for shift in OFFSETS])
        best = int(score.argmax())
        if best in (0, len(OFFSETS) - 1) or score[best] <= 1.5 * np.median(score):
            continue
        landmarks.append(dict(section=section, performanceSeconds=float(np.average(t, weights=weights)),
                              shiftSeconds=float(OFFSETS[best]), notes=int(use.sum())))
    train = [p for p in landmarks if p["section"] % 2 == 0]
    check = [p for p in landmarks if p["section"] % 2]
    if min(len(train), len(check)) < 3:
        raise ValueError("insufficient independent clock landmarks")
    x = np.array([p["performanceSeconds"] for p in train])
    y = np.array([p["shiftSeconds"] for p in train])
    slope = float(theilslopes(y, x).slope)
    intercept = float(np.median(y - slope * x))
    residual = max(abs(p["shiftSeconds"] - intercept - slope * p["performanceSeconds"]) for p in check)
    return dict(offsetSeconds=intercept, driftSecondsPerSecond=slope,
                maxHeldOutResidualSeconds=residual, landmarks=landmarks)


def verified_paths(raw, registry):
    paths = {}
    for asset in registry["assets"]:
        path = raw / asset["fileName"]
        data = path.read_bytes()
        if len(data) != asset["expectedBytes"] or hashlib.sha256(data).hexdigest() != asset["integrity"]["sha256"]:
            raise ValueError(f"unverified {asset['id']}")
        paths[asset["id"]] = path
    return paths


def stereo_level(audio, rate, start, end):
    lo, hi = round(start * rate), round(end * rate)
    if lo < 0 or hi > len(audio) or lo >= hi:
        raise ValueError("measurement window outside WAV")
    power = np.mean(audio[lo:hi] ** 2)
    return float(10 * np.log10(power)) if power > 0 else None


def measure_pedal_tail(pedal, last_off, tick_seconds, clock, radius, audio, rate):
    half_window = 0.025
    wave_tick = tick_seconds * (1 + clock["driftSecondsPerSecond"])
    offset = clock["offsetSeconds"]
    off_time = offset + last_off * wave_tick
    events = []
    for tick, value in pedal[pedal[:, 0] > last_off]:
        center = float(offset + tick * wave_tick)
        event = dict(tick=int(tick), cc64=int(value), estimatedWavSeconds=center)
        if center - half_window - radius < off_time or center + half_window + radius > len(audio) / rate:
            event["windowStatus"] = "outside recorded all-keys-up interval"
        else:
            event["windowStatus"] = "measured"
            event["stereoRmsDbfs"] = [
                stereo_level(audio, rate, center + shift - half_window, center + shift + half_window)
                for shift in (-radius, 0.0, radius)]
        events.append(event)
    return dict(lastKeyOffTick=int(last_off), cc64AtLastKeyOff=int(pedal[pedal[:, 0] <= last_off][-1, 1]),
                windowSeconds=2 * half_window, shiftsSeconds=[-radius, 0.0, radius], events=events)


def measure(raw):
    sources = json.loads((ROOT / "data/acoustic/registry.json").read_text(encoding="utf8"))["sources"]
    source = next(s for s in sources if s["id"] == SOURCE)
    paths = verified_paths(raw, source)
    events = paths["events"].read_text(encoding="utf8")
    notes = sorted((tuple(map(int, n)) for n in NOTE.findall(events)), key=lambda n: n[1])
    pedal = np.array(re.findall(r"^sustain\((\d+),(\d+)\)\.", events, re.M), dtype=int)
    ticks = int(re.search(r"info\(midiClockUnits,(\d+)\)", events)[1])
    tempo = int(re.search(r"info\(midiClockRate,(\d+)\)", events)[1])
    tick_seconds = tempo / (ticks * 1e6)
    pitches, ons, offs, velocities = np.array(notes).T
    audio, rate = sf.read(paths["recording"], always_2d=True)
    if rate != 44100 or audio.shape[1] != 2:
        raise ValueError("expected original 44.1 kHz stereo DAT transfer")
    times, flux = novelty(audio, rate)
    clock = align(ons * tick_seconds, velocities, times, flux)
    radius = clock["maxHeldOutResidualSeconds"] + WINDOW / rate / 2 + 0.0025
    if radius >= 0.05:
        raise ValueError("clock uncertainty exceeds half the 100 ms separation from key-off")
    score_seconds = offs[-1] * tick_seconds
    off_time = score_seconds * (1 + clock["driftSecondsPerSecond"]) + clock["offsetSeconds"]
    def pedal_at(tick):
        return int(pedal[np.flatnonzero(pedal[:, 0] <= tick)[-1], 1])
    release = dict(midiNote=int(pitches[-1]), velocity=int(velocities[-1]),
                   keyOnTick=int(ons[-1]), keyOffTick=int(offs[-1]),
                   keyHoldSeconds=float((offs[-1] - ons[-1]) * tick_seconds),
                   sustainAtKeyOn=pedal_at(ons[-1]), sustainAtKeyOff=pedal_at(offs[-1]),
                   estimatedWavKeyOffSeconds=off_time, windowSensitivitySeconds=radius)
    for label, lo, hi in [("before", -0.2, -0.1), ("after", 0.1, 0.2)]:
        release[label] = dict(windowRelativeSeconds=[lo, hi],
                              stereoRmsDbfs=stereo_level(audio, rate, off_time + lo, off_time + hi),
                              shiftedWindowDbfs=[stereo_level(audio, rate, off_time + lo + shift, off_time + hi + shift)
                                                 for shift in [-radius, radius]])
    first_onset = next(float(line.split()[1]) for line in paths["onset-anchors"].read_text().splitlines()
                       if line.split()[:1] == ["1"])
    method = dict(sectionSeconds=SECTION_SECONDS, fftFrames=WINDOW, hopFrames=HOP,
                  fftBinRangeInclusive=[2, 169], spectralCompression="log1p(20 * magnitude)",
                  lagSearchSeconds=[-0.25, 0.25], lagStepSeconds=0.0025, minimumPeakToMedian=1.5,
                  clockFit="Theil-Sen slope, median paired intercept on even sections; odd sections for residuals",
                  uncertainty="Window-shift sensitivity = max held-out residual + half FFT width + one lag step. No hardware timestamp or statistical confidence interval.")
    return dict(source=SOURCE, method=method, attribution=source["license"]["attribution"], sourceUrls={
                    a["id"]: dict(url=a["url"], sha256=a["integrity"]["sha256"]) for a in source["assets"]},
                analysisScriptSha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                tools=dict(python=platform.python_version(), numpy=np.__version__, scipy=scipy.__version__,
                           soundfile=sf.__version__), rateHz=rate, channels=audio.shape[1], frames=len(audio),
                registeredFirstOnsetTableSeconds=first_onset, clock=clock, noteCount=len(notes),
                velocityRange=[int(velocities.min()), int(velocities.max())], secondsPerTick=tick_seconds,
                sustainEvents=len(pedal), distinctSustainValues=len(np.unique(pedal[:, 1])),
                sustainRange=[int(pedal[:, 1].min()), int(pedal[:, 1].max())], finalRelease=release,
                pedalAfterLastKeyOff=measure_pedal_tail(pedal, offs.max(), tick_seconds, clock, radius, audio, rate))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--raw", type=Path, default=ROOT / "work/acoustic-data/raw" / SOURCE)
    p.add_argument("--output", type=Path, default=ROOT / "work/acoustic-analysis/reference-vienna-performance.json")
    args = p.parse_args()
    report = measure(args.raw)
    report["reproduceCommand"] = ["python", "-m", "tools.acoustics.vienna",
                                  "--raw", str(args.raw), "--output", str(args.output)]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf8")


if __name__ == "__main__":
    main()
