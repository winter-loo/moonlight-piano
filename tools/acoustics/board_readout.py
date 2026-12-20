"""Compare endpoint and midpoint board observations using identical mechanics."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import tempfile

import numpy as np

from .radiation_trial import BASE, render


WINDOWS = {"attack": (.1, .15), "held": (.2, .35), "release": (.8, 1.),
           "tail": (1.5, 2.), "residual": (3.1, 3.5)}
RATES = (44100, 48000)


def band_levels(samples, rate):
    if samples.ndim != 2 or samples.shape[1] != 2 or not np.isfinite(samples).all():
        raise ValueError("expected finite stereo samples")
    window = np.hanning(len(samples))
    if len(window) < rate // 25:
        raise ValueError("analysis window too short")
    n = len(window)
    p = np.sum(abs(np.fft.rfft(samples * window[:, None], axis=0))**2, axis=1)
    # Convert the one-sided spectrum to mean square over channels and time.
    p[1:(n+1)//2] *= 2
    p /= 2 * n * np.dot(window, window)
    hz = np.fft.rfftfreq(n, 1 / rate)

    def level(power):
        return float(10*np.log10(max(float(power), 1e-30)))

    return dict(rmsDbfs=level(np.mean(samples**2)), below20HzDbfs=level(p[hz < 20].sum()),
                from20HzDbfs=level(p[hz >= 20].sum()))


def measure(renderer):
    build = runpy.run_path(str(BASE.with_name("touch_trial.py")))["build"]
    rows = []
    with tempfile.TemporaryDirectory() as folder:
        models = {}
        for name, midpoint in (("endpoint", False), ("midpoint", True)):
            path = Path(folder) / (name + ".mlpiano")
            path.write_bytes(build(midpoint=midpoint))
            models[name] = path
        for rate in RATES:
            score = (f"0,sustain,0,0\n{rate//10},note_on,60,{80/127:.17g}\n"
                     f"{rate*3//5},note_off,60,{64/127:.17g}\n")
            for name, path in models.items():
                audio, digest = render(renderer, path, score, rate, 3.5, 128)
                levels = {key: band_levels(audio[round(rate*a):round(rate*b)], rate)
                          for key, (a, b) in WINDOWS.items()}
                rows.append(dict(rateHz=rate, pickup=name, events=score, floatWavSha256=digest,
                                 modelSha256=sha256(path.read_bytes()).hexdigest(), windows=levels))
                print(rate, name, levels["residual"], flush=True)
    return dict(rendererSha256=sha256(renderer.read_bytes()).hexdigest(),
                windowSeconds=WINDOWS, blockSize=128, durationSeconds=3.5,
                levelReference="unscaled digital full scale, power floor 1e-30",
                spectrum="stereo mean square, Hann, separate bins below and from 20 Hz", rows=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--renderer", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    report = measure(args.renderer)
    with args.output.open("x", encoding="utf8", newline="\n") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write("\n")
