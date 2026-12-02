"""Render #10's A4 comparisons and measure the radiated fundamental on the native path."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import numpy as np
import scipy
from scipy import signal
from scipy.io import wavfile


ROOT = Path(__file__).resolve().parents[1]
PACK = ROOT / "fixtures/physical-octave/unison-octave.mlpiano"
WIDTHS = {"zero": 0.0, "narrow": 0.5, "normal": 1.0, "wide": 2.0}
HIT = 0.1
RELEASE = 8.1
DURATION = 9


def integrate_loudness(wav, gain=1.0):
    command = ["ffmpeg", "-nostdin", "-hide_banner", "-i", str(wav), "-af",
               f"volume={gain:.12g},loudnorm=print_format=json", "-f", "null", "-"]
    output = subprocess.run(command, capture_output=True, text=True, check=True).stderr
    measurement = json.loads(re.search(r'\{\s*"input_i".*?\}', output, re.S)[0])
    return float(measurement["input_i"])


def bounce(renderer, out, rate, width, gesture):
    out.mkdir(parents=True, exist_ok=True)
    events = [(0, "unison_width", 0, width)]
    if gesture != "isolated":
        events.append((HIT, "note_on", 69, 0.72))
    if gesture in ("damped", "repeated"):
        events.append((2.05, "note_off", 69, 0.5))
    if gesture in ("isolated", "repeated"):
        events.append((2.1, "note_on", 69, 0.72))
    if gesture != "damped":
        events.append((RELEASE, "note_off", 69, 0.5))
    csv = out / "a4.events.csv"
    csv.write_text("".join(f"{round(t * rate)},{kind},{note},{v}\n" for t, kind, note, v in events))
    subprocess.run([str(renderer), "--model", str(PACK), "--events", str(csv), "--sample-rate", str(rate),
                    "--seed", "17", "--block-size", "128", "--duration", str(DURATION), "--output-dir", str(out)],
                   check=True, stdout=subprocess.DEVNULL)
    wav = out / "octave-reference.wav"
    actual_rate, samples = wavfile.read(wav)
    if actual_rate != rate or samples.dtype != np.int16:
        raise ValueError("unexpected render format")
    return wav, samples.astype(float) / 32768


def analyze(samples, rate):
    # Complex demodulation isolates the radiated A4 group from upper partials.
    time = np.arange(len(samples)) / rate
    mixed = samples * np.exp(-2j * np.pi * 440 * time)
    base = signal.resample_poly(mixed, 100, rate)
    base = signal.sosfiltfilt(signal.butter(4, 12, fs=100, output="sos"), base)
    envelope = 2 * np.abs(base)
    phase = np.unwrap(np.angle(base))
    # Accept dips bracketed by audible-band peaks. Deep minimum amplitudes can be censored by PCM16.
    db = 20 * np.log10(np.maximum(envelope, 1e-12))
    begin, end = 25, 800
    troughs, _ = signal.find_peaks(-db[begin:end], prominence=3, distance=15)
    peaks, _ = signal.find_peaks(db[:end])
    observed = []
    for i in troughs + begin:
        left, right = peaks[peaks < i], peaks[peaks > i]
        if len(left) and len(right) and min(db[left[-1]], db[right[0]]) > -78:
            observed.append(int(i))
    troughs = observed
    intervals = np.diff(troughs) / 100
    windows = {}
    for label, lo, hi in [("early", 0.25, 1.75), ("late", 4, 7.5)]:
        i, j = round(lo * 100), round(hi * 100)
        t = np.arange(i, j) / 100
        valid = db[i:j] > -78
        if valid.sum() < 3:
            windows[label] = None
            continue
        windows[label] = dict(
            windowSeconds=[lo, hi],
            envelopeSlopeDbPerSecond=float(np.polyfit(t[valid], db[i:j][valid], 1)[0]),
            phaseSlopeHzRelativeTo440=float(np.polyfit(t[valid], phase[i:j][valid], 1)[0] / (2*np.pi)))
    return dict(troughTimesSeconds=[i / 100 for i in troughs],
                adjacentTroughRatesHz=[float(1/d) for d in intervals], windows=windows)


def register_transitions(renderer, root, rate):
    result = {}
    for velocity in [32, 80, 120]:
        rows = []
        for note in range(60, 73):
            out = root / str(velocity) / str(note)
            out.mkdir(parents=True, exist_ok=True)
            csv = out / "isolated.events.csv"
            csv.write_text(f"0,note_on,{note},{velocity / 127:.12f}\n")
            subprocess.run([str(renderer), "--model", str(PACK), "--events", str(csv), "--sample-rate", str(rate),
                            "--duration", "0.5", "--block-size", "128", "--output-dir", str(out)],
                           check=True, stdout=subprocess.DEVNULL)
            _, samples = wavfile.read(out / "octave-reference.wav")
            x = samples.astype(float) / 32768
            attack = x[round(.02 * rate):round(.10 * rate)]
            spectrum = np.abs(np.fft.rfft(np.hanning(len(attack)) * attack)) ** 2
            hz = np.fft.rfftfreq(len(attack), 1/rate)
            # Normalize the centroid by nominal key pitch before comparing across notes.
            centroid = float(np.dot(hz, spectrum) / spectrum.sum())
            rows.append(dict(note=note, rmsDbfs=float(10 * np.log10(np.mean(x*x))),
                             attackCentroidInFundamentals=centroid / (440 * 2**((note-69)/12))))
        result[str(velocity)] = dict(keys=rows, adjacent=[dict(
            fromNote=a["note"], toNote=b["note"], levelStepDb=b["rmsDbfs"]-a["rmsDbfs"],
            normalizedCentroidChange=b["attackCentroidInFundamentals"]/a["attackCentroidInFundamentals"]-1)
            for a, b in zip(rows, rows[1:])])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "work/unison-review")
    parser.add_argument("--check-lab", action="store_true", help="verify the fixed gains used for the live audition")
    args = parser.parse_args()
    output = args.output.resolve()
    subprocess.run(["cargo", "build", "--release", "-p", "moonlight-offline"], cwd=ROOT, check=True)
    target = Path(os.environ.get("CARGO_TARGET_DIR", ROOT / "target")).resolve()
    renderer = target / "release" / ("moonlight-render.exe" if sys.platform == "win32" else "moonlight-render")
    report = dict(modelSha256=hashlib.sha256(PACK.read_text(encoding="utf8").encode("utf8")).hexdigest(), python=sys.version,
                  numpy=np.__version__, scipy=scipy.__version__, ffmpeg=subprocess.check_output(
                      ["ffmpeg", "-version"], text=True).splitlines()[0], rates={})
    calibration = json.loads((ROOT / "lib/audio/unison-comparison.json").read_text())
    if args.check_lab and (calibration["modelSha256"] != report["modelSha256"]
                           or [calibration[k] for k in ["note","velocity","attackSeconds","releaseSeconds","durationSeconds"]]
                           != [69, 0.72, HIT, RELEASE, DURATION]):
        raise ValueError("lab comparison calibration belongs to another pack or gesture")
    report["registerTransitions"] = {}
    for rate in [44100, 48000]:
        cases = {}
        for name, width in WIDTHS.items():
            root = output / str(rate) / name
            wav, held = bounce(renderer, root / "held", rate, width, "held")
            _, repeated = bounce(renderer, root / "repeated", rate, width, "repeated")
            _, damped = bounce(renderer, root / "damped", rate, width, "damped")
            _, isolated = bounce(renderer, root / "isolated", rate, width, "isolated")
            sl = slice(round(2.1 * rate), round(2.18 * rate))
            cases[name] = dict(width=width, integratedLufs=integrate_loudness(wav),
                               held=analyze(held, rate), repeated=analyze(repeated, rate),
                               restrikeResidualAgainstAdditiveControlRms=float(np.sqrt(np.mean(
                                   (repeated[sl] - damped[sl] - isolated[sl])**2))),
                               dampedTailRms=float(np.sqrt(np.mean(damped[round(2.1*rate):round(2.4*rate)]**2))),
                               heldTailRms=float(np.sqrt(np.mean(held[round(2.1*rate):round(2.4*rate)]**2))),
                               retriggerDifferenceRms=float(np.sqrt(np.mean((repeated[sl] - held[sl])**2))),
                               wavSha256=hashlib.sha256(wav.read_bytes()).hexdigest())
        for name, case in cases.items():
            wav = output / str(rate) / name / "held/octave-reference.wav"
            target_lufs = -32.0
            gain = 1.0
            measured = case["integratedLufs"]
            for _ in range(8):
                if abs(measured - target_lufs) <= 0.08:
                    break
                gain *= 10 ** ((target_lufs - measured) / 20)
                measured = integrate_loudness(wav, gain)
            _, pcm = wavfile.read(wav)
            peak = gain * float(np.max(np.abs(pcm.astype(float)))) / 32768
            if abs(measured - target_lufs) > 0.1 or peak > 0.89:
                raise ValueError(f"unqualified A4 comparison: {name} {rate} {measured:.2f} LUFS peak {peak:.3f}")
            if args.check_lab:
                live_gain = calibration["gains"][str(rate)][str(case["width"]).removesuffix(".0")]
                live_level = integrate_loudness(wav, live_gain)
                if abs(live_level - calibration["targetLufs"]) > 0.1 or peak * live_gain / gain > 0.89:
                    raise ValueError(f"live audition gain fails for {name} at {rate} Hz")
                case["labMatchedLufs"] = live_level
            case.update(fixedGain=gain, matchedLufs=measured, matchedPeak=peak)
        counts = [len(cases[name]["held"]["troughTimesSeconds"]) for name in WIDTHS]
        if counts[0] != 0 or not (0 < counts[1] < counts[2] < counts[3]):
            raise ValueError(f"A4 beat-width ordering changed at {rate} Hz: {counts}")
        report["rates"][str(rate)] = cases
        report["registerTransitions"][str(rate)] = register_transitions(renderer, output / str(rate) / "register", rate)
    (output / "unison-review.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf8")


if __name__ == "__main__":
    main()
