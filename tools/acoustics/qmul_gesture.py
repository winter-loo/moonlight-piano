"""Measure a synchronized continuous pedal trajectory and stereo passage on a Yamaha baby grand."""
import argparse
import hashlib
import io
import json
import platform
from pathlib import Path
from importlib.metadata import version

import numpy as np
import soundfile as sf

from .disklavier import ROOT, verified_source
from .zip_member import read_member

SOURCE = "qmul-chopin-continuous-pedal"
PASSAGE = "ChopinOp28No7"
HOP = 441


def measure(raw):
    source, assets, paths = verified_source(raw, SOURCE)
    audio_raw = read_member(paths["audio"], f"audio-data/{PASSAGE}.wav", 12_000_000)
    audio, rate = sf.read(io.BytesIO(audio_raw), always_2d=True)
    sensor = np.load(io.BytesIO(read_member(paths["sensor"], f"pedal-data/{PASSAGE}.npy", 6_000_000)),
                     allow_pickle=False)
    labels = np.load(io.BytesIO(read_member(paths["labels"], f"pedal-label/{PASSAGE}-label.npy", 16_000)),
                     allow_pickle=False)
    if (rate != 44100 or sensor.ndim != 1 or audio.shape != (2*len(sensor), 2)
            or not np.isfinite(audio).all() or not np.isfinite(sensor).all()):
        raise ValueError("inconsistent audio and sensor sample clocks")
    blocks, remaining = divmod(len(sensor), HOP)
    if (labels.shape != (blocks + int(remaining > 0),) or labels.dtype.kind not in "iu"
            or set(np.unique(labels)) != set(range(5))):
        raise ValueError("invalid publisher labels or label time base")
    sensor_means = sensor[:blocks*HOP].reshape(blocks, HOP).mean(axis=1)
    audio_blocks = audio[:blocks*2*HOP].reshape(blocks, 2*HOP, 2)
    rms = np.sqrt(np.mean(audio_blocks**2, axis=1))
    rows = []
    for label in range(5):
        selected = labels[:blocks] == label
        rows.append(dict(label=label, completeWindows=int(selected.sum()),
                         sensorQuantiles=np.percentile(sensor_means[selected], [10, 50, 90]).tolist(),
                         medianStereoRmsDbfs=(20*np.log10(np.median(rms[selected], axis=0))).tolist()))
    transitions = np.flatnonzero(labels[1:] != labels[:-1]) + 1
    events = [dict(frame20ms=int(i), fromLabel=int(labels[i-1]), toLabel=int(labels[i]),
                   sensorMeans=sensor_means[max(0,i-2):min(blocks,i+3)].tolist()) for i in transitions]
    return dict(source=SOURCE, role="calibration", attribution=source["license"]["attribution"],
                deposit=source["origin"]["canonicalUrl"], passage=PASSAGE, sensorRateHz=22050,
                audioRateHz=rate, audioFrames=len(audio), sensorSamples=len(sensor), labelFrames=len(labels),
                windowSeconds=.020, remainingSensorSamples=remaining, percentiles=[10, 50, 90],
                sensorUnit="published sensor values", rows=rows, labelTransitions=events,
                sensorWindowMeans=sensor_means.tolist(), audioWindowRmsDbfs=(20*np.log10(rms)).tolist(),
                uncertainty="One performance. Percentiles cover complete windows; neighboring labels can overlap. Music varies through the trajectory.",
                inputSha256={k:a["integrity"]["sha256"] for k,a in assets.items()},
                python=platform.python_version(), tools={k:version(k) for k in ("numpy", "soundfile")},
                scriptSha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, default=ROOT/"work/acoustic-data/raw"/SOURCE)
    parser.add_argument("--output", type=Path, default=ROOT/"work/acoustic-analysis/reference-qmul-gesture.json")
    args = parser.parse_args()
    result = measure(args.raw)
    result["command"] = ["python", "-m", "tools.acoustics.qmul_gesture", "--raw", str(args.raw), "--output", str(args.output)]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf8")


if __name__ == "__main__":
    main()
